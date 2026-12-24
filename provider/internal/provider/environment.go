package provider

import (
	"context"
	"encoding/json"
	"errors"
	"fmt"
	"reflect"
	"slices"

	"github.com/hashicorp/terraform-plugin-framework/diag"
	"github.com/hashicorp/terraform-plugin-framework/path"
	"github.com/hashicorp/terraform-plugin-framework/resource"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/boolplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/planmodifier"
	"github.com/hashicorp/terraform-plugin-framework/resource/schema/stringplanmodifier"
	"github.com/hashicorp/terraform-plugin-framework/types"
	"github.com/omnikrux/terraform-provider-omnikrux/internal/client"
)

type linkModel struct {
	To   types.String `tfsdk:"to"`
	Kind types.String `tfsdk:"kind"`
}

type defModel struct {
	Key       types.String `tfsdk:"key"`
	Type      types.String `tfsdk:"type"`
	Provider  types.String `tfsdk:"provider"`
	AccountID types.String `tfsdk:"account_id"`
	Region    types.String `tfsdk:"region"`
	Core      types.String `tfsdk:"core"`
	Extras    types.String `tfsdk:"extras"`
	Links     []linkModel  `tfsdk:"link"`
}

type envModel struct {
	ID          types.String `tfsdk:"id"`
	Service     types.String `tfsdk:"service"`
	Name        types.String `tfsdk:"name"`
	AccountID   types.String `tfsdk:"account_id"`
	Region      types.String `tfsdk:"region"`
	Protected   types.Bool   `tfsdk:"protected"`
	Definitions []defModel   `tfsdk:"definition"`
}

type environment struct{ api *client.Client }

func (*environment) Metadata(_ context.Context, req resource.MetadataRequest, r *resource.MetadataResponse) {
	r.TypeName = req.ProviderTypeName + "_environment"
}

func (e *environment) Configure(_ context.Context, req resource.ConfigureRequest, _ *resource.ConfigureResponse) {
	e.api, _ = req.ProviderData.(*client.Client)
}

func (*environment) Schema(_ context.Context, _ resource.SchemaRequest, r *resource.SchemaResponse) {
	replace := []planmodifier.String{stringplanmodifier.RequiresReplace()}
	r.Schema = schema.Schema{
		Description: "A Cloud environment. A change is a plan on OmniKrux, then an apply of exactly that plan.",
		Attributes: map[string]schema.Attribute{
			"id":         schema.StringAttribute{Computed: true, PlanModifiers: []planmodifier.String{stringplanmodifier.UseStateForUnknown()}},
			"service":    schema.StringAttribute{Required: true, PlanModifiers: replace},
			"name":       schema.StringAttribute{Required: true, PlanModifiers: replace},
			"account_id": schema.StringAttribute{Required: true, PlanModifiers: replace, Description: "The OmniKrux account id (see the omnikrux_account data source)."},
			"region":     schema.StringAttribute{Optional: true, PlanModifiers: replace},
			"protected": schema.BoolAttribute{Optional: true, Computed: true,
				PlanModifiers: []planmodifier.Bool{boolplanmodifier.UseStateForUnknown()},
				Description:   "A protected environment is destroyed only with its name, which destroy passes on. Left out, OmniKrux decides: an environment with a production name is protected."},
		},
		Blocks: map[string]schema.Block{
			"definition": schema.SetNestedBlock{
				Description: "One resource, in OmniKrux's neutral definition. core and extras are JSON (use jsonencode).",
				NestedObject: schema.NestedBlockObject{
					Attributes: map[string]schema.Attribute{
						"key":        schema.StringAttribute{Required: true},
						"type":       schema.StringAttribute{Required: true, Description: "vm, disk, network, firewall, database, bucket, dns_zone, load_balancer, certificate or kubernetes."},
						"provider":   schema.StringAttribute{Required: true, Description: "aws, azure, gcp, hetzner, oci or digitalocean."},
						"account_id": schema.StringAttribute{Required: true},
						"region":     schema.StringAttribute{Optional: true},
						"core":       schema.StringAttribute{Optional: true, Description: "JSON of the core values, such as size and image. Shown in the plan: never put a secret here."},
						"extras":     schema.StringAttribute{Optional: true, Description: "JSON of the extra arguments. Shown in the plan: never put a secret here."},
					},
					Blocks: map[string]schema.Block{
						"link": schema.ListNestedBlock{NestedObject: schema.NestedBlockObject{Attributes: map[string]schema.Attribute{
							"to":   schema.StringAttribute{Required: true},
							"kind": schema.StringAttribute{Required: true, Description: "network, firewall, target, record or attach."},
						}}},
					},
				},
			},
		},
	}
}

func parse(s types.String) (map[string]any, error) {
	out := map[string]any{}
	if s.IsNull() || s.ValueString() == "" {
		return out, nil
	}
	return out, json.Unmarshal([]byte(s.ValueString()), &out)
}

func toAPI(defs []defModel) ([]client.Definition, diag.Diagnostics) {
	var d diag.Diagnostics
	out := []client.Definition{}
	for _, m := range defs {
		core, err1 := parse(m.Core)
		extras, err2 := parse(m.Extras)
		if err1 != nil || err2 != nil {
			d.AddError("core and extras must be JSON objects", "In definition "+m.Key.ValueString())
		}
		links := []client.Link{}
		for _, l := range m.Links {
			links = append(links, client.Link{To: l.To.ValueString(), Kind: l.Kind.ValueString()})
		}
		out = append(out, client.Definition{Key: m.Key.ValueString(), Type: m.Type.ValueString(),
			Provider: m.Provider.ValueString(), AccountID: m.AccountID.ValueString(),
			Region: m.Region.ValueString(), Core: core, Extras: extras, Links: links})
	}
	return out, d
}

// jsonOf keeps the configured text when it says the same as the server's value, so formatting
// never shows as a change; otherwise the server's value is the truth.
func jsonOf(was types.String, now map[string]any) types.String {
	if prior, err := parse(was); err == nil && reflect.DeepEqual(prior, nonNil(now)) {
		if len(now) == 0 {
			return types.StringNull()
		}
		return was
	}
	if len(now) == 0 {
		return types.StringNull()
	}
	raw, _ := json.Marshal(now)
	return types.StringValue(string(raw))
}

func nonNil(m map[string]any) map[string]any {
	if m == nil {
		return map[string]any{}
	}
	return m
}

func optional(s string) types.String {
	if s == "" {
		return types.StringNull()
	}
	return types.StringValue(s)
}

// fromAPI fills the model from the server, keeping prior text where it means the same.
func (m *envModel) fromAPI(e client.Environment) {
	prior := map[string]defModel{}
	for _, d := range m.Definitions {
		prior[d.Key.ValueString()] = d
	}
	m.ID, m.Service, m.Name = types.StringValue(e.ID), types.StringValue(e.Service), types.StringValue(e.Name)
	m.Region, m.Protected = types.StringPointerValue(e.Region), types.BoolValue(e.Protected)
	// account_ids also holds the accounts of definitions, so keep the configured one
	if len(e.AccountIDs) > 0 && !slices.Contains(e.AccountIDs, m.AccountID.ValueString()) {
		m.AccountID = types.StringValue(e.AccountIDs[0])
	}
	m.Definitions = nil
	for _, d := range e.Definitions {
		was := prior[d.Key]
		links := []linkModel(nil)
		for _, l := range d.Links {
			links = append(links, linkModel{types.StringValue(l.To), types.StringValue(l.Kind)})
		}
		m.Definitions = append(m.Definitions, defModel{
			Key: types.StringValue(d.Key), Type: types.StringValue(d.Type), Provider: types.StringValue(d.Provider),
			AccountID: types.StringValue(d.AccountID), Region: optional(d.Region),
			Core: jsonOf(was.Core, d.Core), Extras: jsonOf(was.Extras, d.Extras), Links: links,
		})
	}
}

func keys(defs []defModel) map[string]bool {
	out := map[string]bool{}
	for _, d := range defs {
		out[d.Key.ValueString()] = true
	}
	return out
}

func removed(was, now []defModel) map[string]bool {
	gone, kept := map[string]bool{}, keys(now)
	for k := range keys(was) {
		if !kept[k] {
			gone[k] = true
		}
	}
	return gone
}

// refresh reads the environment back so state holds what the server holds.
func (e *environment) refresh(m *envModel) error {
	env, err := e.api.Environment(m.ID.ValueString())
	if err == nil {
		m.fromAPI(env)
	}
	return err
}

func fail(d *diag.Diagnostics, what string, err error) {
	d.AddError(what, err.Error())
}

func (e *environment) Create(ctx context.Context, req resource.CreateRequest, res *resource.CreateResponse) {
	var plan envModel
	if res.Diagnostics.Append(req.Plan.Get(ctx, &plan)...); res.Diagnostics.HasError() {
		return
	}
	defs, d := toAPI(plan.Definitions)
	if res.Diagnostics.Append(d...); res.Diagnostics.HasError() {
		return
	}
	var region *string
	if !plan.Region.IsNull() {
		region = plan.Region.ValueStringPointer()
	}
	env, err := e.api.CreateEnvironment(plan.Service.ValueString(), plan.Name.ValueString(), plan.AccountID.ValueString(), region)
	if err != nil {
		fail(&res.Diagnostics, "Could not create the environment", err)
		return
	}
	plan.ID = types.StringValue(env.ID)
	res.Diagnostics.Append(res.State.SetAttribute(ctx, path.Root("id"), env.ID)...) // an apply that fails half way still has its id
	if err = converge(e.api, env.ID, env.Name, false, defs, nil); err == nil && !plan.Protected.IsUnknown() && plan.Protected.ValueBool() != env.Protected {
		err = e.api.SetProtected(env.ID, plan.Protected.ValueBool(), env.Name)
	}
	if err != nil {
		fail(&res.Diagnostics, "Could not apply the environment", err)
		return
	}
	if err = e.refresh(&plan); err != nil {
		fail(&res.Diagnostics, "Could not read the environment", err)
		return
	}
	res.Diagnostics.Append(res.State.Set(ctx, plan)...)
}

func (e *environment) Read(ctx context.Context, req resource.ReadRequest, res *resource.ReadResponse) {
	var state envModel
	if res.Diagnostics.Append(req.State.Get(ctx, &state)...); res.Diagnostics.HasError() {
		return
	}
	switch err := e.refresh(&state); {
	case err == nil:
		res.Diagnostics.Append(res.State.Set(ctx, state)...)
	case isStatus(err, 404):
		res.State.RemoveResource(ctx)
	default:
		fail(&res.Diagnostics, "Could not read the environment", err)
	}
}

func isStatus(err error, status int) bool {
	var e *client.Error
	return errors.As(err, &e) && e.Status == status
}

// notAdopted refuses to rewrite an environment that holds resources brought in from the cloud:
// the definitions here cannot carry their link to the live resource, and saving would drop it.
// shortcut: adopted resources are managed in OmniKrux, not here; upgrade by carrying adopted_from.
func (e *environment) notAdopted(id string) error {
	env, err := e.api.Environment(id)
	for _, d := range env.Definitions {
		if err == nil && d.AdoptedFrom != nil {
			return fmt.Errorf("%s was brought in from the cloud in OmniKrux; change it there, not through terraform", d.Key)
		}
	}
	return err
}

func (e *environment) Update(ctx context.Context, req resource.UpdateRequest, res *resource.UpdateResponse) {
	var plan, state envModel
	res.Diagnostics.Append(req.Plan.Get(ctx, &plan)...)
	res.Diagnostics.Append(req.State.Get(ctx, &state)...)
	if res.Diagnostics.HasError() {
		return
	}
	defs, d := toAPI(plan.Definitions)
	if res.Diagnostics.Append(d...); res.Diagnostics.HasError() {
		return
	}
	id, name := state.ID.ValueString(), state.Name.ValueString()
	if err := e.notAdopted(id); err != nil {
		fail(&res.Diagnostics, "Could not apply the environment", err)
		return
	}
	// the plan is checked while protection still holds; it only changes after a good apply
	err := converge(e.api, id, name, state.Protected.ValueBool(), defs, removed(state.Definitions, plan.Definitions))
	if err == nil && !plan.Protected.IsUnknown() && state.Protected.ValueBool() != plan.Protected.ValueBool() {
		err = e.api.SetProtected(id, plan.Protected.ValueBool(), name)
	}
	if err != nil {
		fail(&res.Diagnostics, "Could not apply the environment", err)
		return
	}
	plan.ID = state.ID
	if err = e.refresh(&plan); err != nil {
		fail(&res.Diagnostics, "Could not read the environment", err)
		return
	}
	res.Diagnostics.Append(res.State.Set(ctx, plan)...)
}

// Delete empties the environment through a plan and an apply, then removes it. Destroy is the
// user's explicit word, so a protected environment gets its own name as the confirmation.
func (e *environment) Delete(ctx context.Context, req resource.DeleteRequest, res *resource.DeleteResponse) {
	var state envModel
	if res.Diagnostics.Append(req.State.Get(ctx, &state)...); res.Diagnostics.HasError() {
		return
	}
	id, name := state.ID.ValueString(), state.Name.ValueString()
	confirm := ""
	if state.Protected.ValueBool() {
		confirm = name
	}
	err := e.notAdopted(id)
	if err == nil {
		err = converge(e.api, id, name, state.Protected.ValueBool(), []client.Definition{}, keys(state.Definitions))
	}
	if err == nil {
		err = e.api.DeleteEnvironment(id, confirm)
	}
	if err != nil && !isStatus(err, 404) {
		fail(&res.Diagnostics, "Could not delete the environment", err)
	}
}

func (e *environment) ImportState(ctx context.Context, req resource.ImportStateRequest, res *resource.ImportStateResponse) {
	res.Diagnostics.Append(res.State.SetAttribute(ctx, path.Root("id"), req.ID)...)
}
