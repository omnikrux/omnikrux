package provider

import (
	"context"
	"errors"
	"fmt"

	"github.com/hashicorp/terraform-plugin-framework/datasource"
	"github.com/hashicorp/terraform-plugin-framework/datasource/schema"
	"github.com/hashicorp/terraform-plugin-framework/types"
	"github.com/omnikrux/terraform-provider-omnikrux/internal/client"
)

func asError(err error, target **client.Error) bool { return errors.As(err, target) }

type accountSource struct{ api *client.Client }

type accountModel struct {
	ID      types.String   `tfsdk:"id"`
	Name    types.String   `tfsdk:"name"`
	Cloud   types.String   `tfsdk:"cloud"`
	State   types.String   `tfsdk:"state"`
	Regions []types.String `tfsdk:"regions"`
}

func (*accountSource) Metadata(_ context.Context, req datasource.MetadataRequest, r *datasource.MetadataResponse) {
	r.TypeName = req.ProviderTypeName + "_account"
}

func (s *accountSource) Configure(_ context.Context, req datasource.ConfigureRequest, _ *datasource.ConfigureResponse) {
	s.api, _ = req.ProviderData.(*client.Client)
}

func (*accountSource) Schema(_ context.Context, _ datasource.SchemaRequest, r *datasource.SchemaResponse) {
	r.Schema = schema.Schema{Description: "A cloud account known to OmniKrux, found by name.", Attributes: map[string]schema.Attribute{
		"name":    schema.StringAttribute{Required: true},
		"id":      schema.StringAttribute{Computed: true},
		"cloud":   schema.StringAttribute{Computed: true, Description: "aws, azure, gcp, hetzner, oci or digitalocean."},
		"state":   schema.StringAttribute{Computed: true},
		"regions": schema.ListAttribute{Computed: true, ElementType: types.StringType},
	}}
}

func (s *accountSource) Read(ctx context.Context, req datasource.ReadRequest, res *datasource.ReadResponse) {
	var m accountModel
	if res.Diagnostics.Append(req.Config.Get(ctx, &m)...); res.Diagnostics.HasError() {
		return
	}
	list, err := s.api.Accounts()
	if err != nil {
		fail(&res.Diagnostics, "Could not read accounts", err)
		return
	}
	for _, a := range list {
		if a.Name == m.Name.ValueString() {
			m.ID, m.Cloud, m.State, m.Regions = types.StringValue(a.ID), types.StringValue(a.Provider), types.StringValue(a.State), nil
			for _, r := range a.Regions {
				m.Regions = append(m.Regions, types.StringValue(r))
			}
			res.Diagnostics.Append(res.State.Set(ctx, m)...)
			return
		}
	}
	res.Diagnostics.AddError("No such account", fmt.Sprintf("OmniKrux has no account named %q that this token may see.", m.Name.ValueString()))
}

type environmentSource struct{ api *client.Client }

type envSourceModel struct {
	ID        types.String `tfsdk:"id"`
	Service   types.String `tfsdk:"service"`
	Name      types.String `tfsdk:"name"`
	AccountID types.String `tfsdk:"account_id"`
	Region    types.String `tfsdk:"region"`
	Protected types.Bool   `tfsdk:"protected"`
	Status    types.String `tfsdk:"status"`
}

func (*environmentSource) Metadata(_ context.Context, req datasource.MetadataRequest, r *datasource.MetadataResponse) {
	r.TypeName = req.ProviderTypeName + "_environment"
}

func (s *environmentSource) Configure(_ context.Context, req datasource.ConfigureRequest, _ *datasource.ConfigureResponse) {
	s.api, _ = req.ProviderData.(*client.Client)
}

func (*environmentSource) Schema(_ context.Context, _ datasource.SchemaRequest, r *datasource.SchemaResponse) {
	r.Schema = schema.Schema{Description: "An existing environment, found by service and name.", Attributes: map[string]schema.Attribute{
		"service":    schema.StringAttribute{Required: true},
		"name":       schema.StringAttribute{Required: true},
		"id":         schema.StringAttribute{Computed: true},
		"account_id": schema.StringAttribute{Computed: true},
		"region":     schema.StringAttribute{Computed: true},
		"protected":  schema.BoolAttribute{Computed: true},
		"status":     schema.StringAttribute{Computed: true},
	}}
}

func (s *environmentSource) Read(ctx context.Context, req datasource.ReadRequest, res *datasource.ReadResponse) {
	var m envSourceModel
	if res.Diagnostics.Append(req.Config.Get(ctx, &m)...); res.Diagnostics.HasError() {
		return
	}
	list, err := s.api.Environments()
	if err != nil {
		fail(&res.Diagnostics, "Could not read environments", err)
		return
	}
	for _, e := range list {
		if e.Service == m.Service.ValueString() && e.Name == m.Name.ValueString() {
			m.ID, m.Region, m.Protected, m.Status = types.StringValue(e.ID), types.StringPointerValue(e.Region), types.BoolValue(e.Protected), types.StringValue(e.Status)
			m.AccountID = types.StringNull()
			if len(e.AccountIDs) > 0 {
				m.AccountID = types.StringValue(e.AccountIDs[0])
			}
			res.Diagnostics.Append(res.State.Set(ctx, m)...)
			return
		}
	}
	res.Diagnostics.AddError("No such environment", fmt.Sprintf("OmniKrux has no environment %s/%s that this token may see.", m.Service.ValueString(), m.Name.ValueString()))
}
