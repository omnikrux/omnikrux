package client

import (
	"net/http"
	"net/http/httptest"
	"strings"
	"testing"
)

func TestAnAnswerOverTheLimitIsAnError(t *testing.T) {
	srv := httptest.NewServer(http.HandlerFunc(func(w http.ResponseWriter, _ *http.Request) {
		w.Write([]byte("[" + strings.Repeat(" ", 32<<20) + "]"))
	}))
	defer srv.Close()
	_, err := New(srv.URL, "okx_t").Accounts()
	if err == nil || !strings.Contains(err.Error(), "too large") {
		t.Fatalf("want too large, got %v", err)
	}
}
