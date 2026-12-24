// Package provider is the omnikrux Terraform/OpenTofu provider: a client of the Cloud API v1.
package provider

import (
	"context"
	"net"
	"net/url"
	"os"

	"github.com/hashicorp/terraform-plugin-framework/datasource"
	"github.com/hashicorp/terraform-plugin-framework/provider"
	"github.com/hashicorp/terraform-plugin-framework/provider/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/types"
	"github.com/omnikrux/terraform-provider-omnikrux/internal/client"
)

type omnikrux struct{}

func New() provider.Provider { return &omnikrux{} }

type config struct {
	Endpoint types.String `tfsdk:"endpoint"`
	Token    types.String `tfsdk:"token"`
}

func (*omnikrux) Metadata(_ context.Context, _ provider.MetadataRequest, r *provider.MetadataResponse) {
	r.TypeName = "omnikrux"
}

func (*omnikrux) Schema(_ context.Context, _ provider.SchemaRequest, r *provider.SchemaResponse) {
	r.Schema = schema.Schema{Attributes: map[string]schema.Attribute{
		"endpoint": schema.StringAttribute{Optional: true, Description: "The OmniKrux URL. Defaults to OMNIKRUX_ENDPOINT."},
		"token":    schema.StringAttribute{Optional: true, Sensitive: true, Description: "A hub service token (okx_...). Defaults to OMNIKRUX_TOKEN."},
	}}
}

func (*omnikrux) Configure(ctx context.Context, req provider.ConfigureRequest, r *provider.ConfigureResponse) {
	var c config
	if r.Diagnostics.Append(req.Config.Get(ctx, &c)...); r.Diagnostics.HasError() {
		return
	}
	endpoint, token := c.Endpoint.ValueString(), c.Token.ValueString()
	if c.Endpoint.IsNull() {
		endpoint = os.Getenv("OMNIKRUX_ENDPOINT")
	}
	if c.Token.IsNull() {
		token = os.Getenv("OMNIKRUX_TOKEN")
	}
	if endpoint == "" || token == "" {
		r.Diagnostics.AddError("The provider is not configured",
			"Set endpoint and token, or the OMNIKRUX_ENDPOINT and OMNIKRUX_TOKEN environment variables.")
		return
	}
	if u, err := url.Parse(endpoint); err == nil && u.Scheme == "http" &&
		u.Hostname() != "localhost" && !net.ParseIP(u.Hostname()).IsLoopback() {
		r.Diagnostics.AddWarning("The token is sent without encryption", "Use https for an OmniKrux on another machine.")
	}
	api := client.New(endpoint, token)
	r.DataSourceData, r.ResourceData = api, api
}

func (*omnikrux) Resources(context.Context) []func() resource.Resource {
	return []func() resource.Resource{func() resource.Resource { return &environment{} }}
}

// shortcut: no omnikrux_template data source, there is no templates API on main (L36 not merged); add it when L36 lands.
func (*omnikrux) DataSources(context.Context) []func() datasource.DataSource {
	return []func() datasource.DataSource{
		func() datasource.DataSource { return &accountSource{} },
		func() datasource.DataSource { return &environmentSource{} },
	}
}
