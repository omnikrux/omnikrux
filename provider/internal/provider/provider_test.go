package provider

import (
	"context"
	"testing"

	"github.com/hashicorp/terraform-plugin-framework/provider"
	"github.com/hashicorp/terraform-plugin-framework/tfsdk"
	"github.com/hashicorp/terraform-plugin-go/tftypes"
)

func TestOnlyPlainHTTPToAnotherMachineWarns(t *testing.T) {
	ctx := context.Background()
	var s provider.SchemaResponse
	New().Schema(ctx, provider.SchemaRequest{}, &s)
	unset := tftypes.NewValue(tftypes.String, nil)
	config := tfsdk.Config{Schema: s.Schema, Raw: tftypes.NewValue(s.Schema.Type().TerraformType(ctx),
		map[string]tftypes.Value{"endpoint": unset, "token": unset})}
	t.Setenv("OMNIKRUX_TOKEN", "okx_t")
	for endpoint, want := range map[string]int{
		"http://10.0.0.5": 1, "http://omnikrux.lan:8080": 1,
		"http://127.0.0.1:8090": 0, "http://localhost": 0, "http://[::1]:80": 0, "https://10.0.0.5": 0,
	} {
		t.Setenv("OMNIKRUX_ENDPOINT", endpoint)
		var r provider.ConfigureResponse
		New().Configure(ctx, provider.ConfigureRequest{Config: config}, &r)
		if r.Diagnostics.HasError() || r.Diagnostics.WarningsCount() != want {
			t.Errorf("%s: want %d warnings, got %v", endpoint, want, r.Diagnostics)
		}
	}
}
