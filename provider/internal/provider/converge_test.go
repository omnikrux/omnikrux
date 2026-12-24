package provider

import (
	"encoding/json"
	"net/http"
	"net/http/httptest"
	"strconv"
	"strings"
	"testing"
	"time"

	"github.com/omnikrux/terraform-provider-omnikrux/internal/client"
)

// fake answers the plan and apply routes with a plan holding `changes`, and records the calls.
func fake(t *testing.T, changes string) (*client.Client, *[]string) {
	t.Helper()
	pollEvery = time.Millisecond
	var calls []string
	applied := false
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) {
		calls = append(calls, r.Method+" "+strings.TrimPrefix(r.URL.Path, "/api/infra/v1"))
		if r.Header.Get("Authorization") != "Bearer okx_t" {
			w.WriteHeader(401)
			return
		}
		status := "ready"
		if applied {
			status = "applied"
		}
		switch {
		case strings.HasSuffix(r.URL.Path, "/definitions"):
			w.Write([]byte(`{"problems":[]}`))
			return
		case strings.HasSuffix(r.URL.Path, "/apply"):
			status, applied = "applied", true
		}
		w.Write([]byte(`{"id":"p1","status":"` + status + `","destructive":` + strconv.FormatBool(strings.Contains(changes, "delete")) + `,"changes":` + changes + `}`))
	}))
	t.Cleanup(srv.Close)
	return client.New(srv.URL, "okx_t"), &calls
}

func TestConvergeAppliesThePlanItAsked(t *testing.T) {
	c, calls := fake(t, `[{"key":"web","action":"update"}]`)
	if err := converge(c, "e1", "dev", false, nil, map[string]bool{}); err != nil {
		t.Fatal(err)
	}
	if got := strings.Join(*calls, ","); !strings.Contains(got, "POST /plans/p1/apply") {
		t.Fatalf("no apply: %s", got)
	}
}

func TestConvergeStopsOnADestroyTerraformDidNotShow(t *testing.T) {
	c, calls := fake(t, `[{"key":"db","action":"replace"},{"key":"old","action":"delete"}]`)
	err := converge(c, "e1", "dev", false, nil, map[string]bool{"old": true})
	if err == nil || !strings.Contains(err.Error(), "replace db") || strings.Contains(err.Error(), "delete old") {
		t.Fatalf("want a stop naming only db, got %v", err)
	}
	for _, call := range *calls {
		if strings.HasSuffix(call, "/apply") {
			t.Fatal("applied anyway")
		}
	}
}

func TestErrorsCarryOmniKruxWords(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.WriteHeader(403)
		json.NewEncoder(w).Encode(map[string]any{"detail": map[string]string{"code": "forbidden", "message": "Operator needed."}})
	}))
	defer srv.Close()
	_, err := client.New(srv.URL, "x").Environments()
	if err == nil || !strings.Contains(err.Error(), "Operator needed. (forbidden, HTTP 403)") {
		t.Fatal(err)
	}
}

func TestARefusedPlanSaysTheDraftStays(t *testing.T) {
	c, _ := fake(t, `[{"key":"db","action":"delete"}]`)
	err := converge(c, "e1", "dev", false, nil, map[string]bool{})
	if err == nil || !strings.Contains(err.Error(), "stay saved as a draft") {
		t.Fatalf("got %v", err)
	}
}
