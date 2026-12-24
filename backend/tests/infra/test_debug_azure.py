"""Azure debug reads against fake ARM answers: NSGs and routes, Activity Log, Resource Health,
role assignments and the VNet canvas."""

from datetime import UTC, datetime
from urllib.parse import quote

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra import net
from omnikrux.infra.providers import azure_debug
from omnikrux.infra.providers.base import Stored, Unsupported
from tests.infra.test_providers_fakes import FakeHttp, make_ctx

ARM = "https://management.azure.com"
CREDS = {"kind": "bearer", "token": "tok", "tenant_id": "t", "subscription_id": "s1"}
P = "/subscriptions/s1/resourceGroups/rg/providers"
VNET = f"{P}/Microsoft.Network/virtualNetworks/vnet"
HUB = "/subscriptions/s1/resourceGroups/hub/providers/Microsoft.Network/virtualNetworks/hub"
FRONT, APP = f"{VNET}/subnets/front", f"{VNET}/subnets/app"
WEB, API_VM = (
    f"{P}/Microsoft.Compute/virtualMachines/web",
    f"{P}/Microsoft.Compute/virtualMachines/api",
)
WEB_NIC = f"{P}/Microsoft.Network/networkInterfaces/web-nic"
API_NIC = f"{P}/Microsoft.Network/networkInterfaces/api-nic"
NSG = f"{P}/Microsoft.Network/networkSecurityGroups/web-nsg"
RT = f"{P}/Microsoft.Network/routeTables/rt"
GW = f"{P}/Microsoft.Network/applicationGateways/gw"
LB = f"{P}/Microsoft.Network/loadBalancers/ilb"
ASG = f"{P}/Microsoft.Network/applicationSecurityGroups"
SQL = f"{P}/Microsoft.Sql/servers/srv"
DB = f"{SQL}/databases/main"
PE = f"{P}/Microsoft.Network/privateEndpoints/srv-pe"
WHEN = datetime(2026, 12, 6, 9, 0, tzinfo=UTC)
DENIED = CloudError("no", status=403)


def u(rid, api="2023-09-01"):
    return f"{ARM}{rid}?api-version={api}"


def stored(rid, type_, name="x"):
    return Stored(rid, name, type_, None, "s1", "westeurope")


def rule(name, prio, access, proto, port, src=None, src_asg=None, dst_asg=None):
    p = {
        "priority": prio,
        "direction": "Inbound",
        "access": access,
        "protocol": proto,
        "destinationPortRange": port,
        "sourceAddressPrefix": src,
        "destinationAddressPrefix": "*",
    }
    if src_asg:
        p["sourceApplicationSecurityGroups"] = [{"id": f"{ASG}/{src_asg}"}]
    if dst_asg:
        p["destinationApplicationSecurityGroups"] = [{"id": f"{ASG}/{dst_asg}"}]
        p.pop("destinationAddressPrefix")
    return {"name": name, "properties": p}


def nic(rid, vm, ip, asg):
    return {"id": rid, "properties": {
        "virtualMachine": {"id": vm}, "networkSecurityGroup": {"id": NSG},
        "ipConfigurations": [{"id": f"{rid}/ipConfigurations/ipconfig1", "properties": {
            "privateIPAddress": ip, "subnet": {"id": APP},
            "applicationSecurityGroups": [{"id": f"{ASG}/{asg}"}]}}]}}  # fmt: skip


def world(port="443"):
    """One VNet: a public app gateway in subnet front; VMs web and api in subnet app behind the
    NIC NSG web-nsg, a route table sending the internet through an appliance, a hub peering."""
    nsg = {"id": NSG, "name": "web-nsg", "properties": {"securityRules": [
        rule("allow-https", 100, "Allow", "Tcp", port, src="10.0.1.0/24", dst_asg="web"),
        rule("allow-api", 150, "Allow", "Tcp", "8080", src_asg="api", dst_asg="web"),
        rule("deny-vnet", 200, "Deny", "*", "*", src="VirtualNetwork")]}}  # fmt: skip
    vnet = {"id": VNET, "properties": {
        "addressSpace": {"addressPrefixes": ["10.0.0.0/16"]},
        "virtualNetworkPeerings": [{"name": "to-hub", "properties": {
            "peeringState": "Connected", "remoteVirtualNetwork": {"id": HUB},
            "remoteAddressSpace": {"addressPrefixes": ["10.9.0.0/16"]}}}],
        "subnets": [
            {"id": FRONT, "name": "front", "properties": {"addressPrefix": "10.0.1.0/24",
             "ipConfigurations": [{"id": f"{GW}/gatewayIPConfigurations/cfg"}]}},
            {"id": APP, "name": "app", "properties": {"addressPrefix": "10.0.2.0/24",
             "routeTable": {"id": RT}, "privateEndpointNetworkPolicies": "Disabled"}}]}}  # fmt: skip
    web_nic, api_nic = nic(WEB_NIC, WEB, "10.0.2.4", "web"), nic(API_NIC, API_VM, "10.0.2.5", "api")
    return {
        u(WEB, "2024-07-01"): {"properties": {"networkProfile": {"networkInterfaces": [{"id": WEB_NIC}]}}},
        u(WEB_NIC): web_nic,
        u(VNET): vnet,
        u(NSG): nsg,
        u(RT): {"id": RT, "properties": {"routes": [{"name": "out", "properties": {
            "addressPrefix": "0.0.0.0/0", "nextHopType": "VirtualAppliance",
            "nextHopIpAddress": "10.0.3.4"}}]}},
        u(GW): {"properties": {
            "gatewayIPConfigurations": [{"properties": {"subnet": {"id": FRONT}}}],
            "frontendIPConfigurations": [{"properties": {"publicIPAddress": {"id": "/pip"}}}]}},
        u(LB): {"properties": {"frontendIPConfigurations": [{"properties": {
            "subnet": {"id": FRONT}, "privateIPAddress": "10.0.1.10"}}]}},
        f"{ARM}/subscriptions/s1/providers/Microsoft.Network/networkInterfaces?api-version=2023-09-01":
            {"value": [web_nic, api_nic]},
        f"{ARM}/subscriptions/s1/providers/Microsoft.Network/loadBalancers?api-version=2023-09-01":
            {"value": [{"id": LB, "name": "ilb", "properties": {
                "frontendIPConfigurations": [{"properties": {"subnet": {"id": FRONT}}}],
                "loadBalancingRules": [{"properties": {"backendPort": 443}}],
                "backendAddressPools": [{"properties": {"backendIPConfigurations": [
                    {"id": f"{WEB_NIC}/ipConfigurations/ipconfig1"}]}}]}}]},
        u(SQL, "2021-11-01"): {"properties": {"publicNetworkAccess": "Disabled",
            "privateEndpointConnections": [{"properties": {"privateEndpoint": {"id": PE},
                "privateLinkServiceConnectionState": {"status": "Approved"}}}]}},
        u(PE): {"properties": {"subnet": {"id": APP},
                               "customDnsConfigs": [{"ipAddresses": ["10.0.2.9"]}]}},
    }  # fmt: skip


async def ends(routes, rid, type_, name="x"):
    return await azure_debug.endpoint(make_ctx(CREDS, FakeHttp(routes)), stored(rid, type_, name))


async def test_nsg_from_the_gateway_subnet_reaches_then_a_changed_rule_blocks():
    gw = await ends(world(), GW, "Microsoft.Network/applicationGateways", "gw")
    web = await ends(world(), WEB, "Microsoft.Compute/virtualMachines", "web")
    got = net.check(gw, web, "tcp", 443)
    assert got.verdict == "reachable", got
    assert [h.side for h in got.hops] == ["route", "to"]
    assert (
        got.hops[-1].text == "Allowed by web-nsg rule allow-https: Allow TCP 443 from 10.0.1.0/24"
    )
    assert (
        web[0].cloud == "s1" and web[0].addrs == ["10.0.2.4/32"] and "asg:rg/web" in web[0].groups
    )
    assert web[0].routes[0].kind == "appliance" and web[0].routes[-2].kind == "peering"

    web = await ends(world(port="8443"), WEB, "Microsoft.Compute/virtualMachines", "web")
    got = net.check(gw, web, "tcp", 443)
    assert got.verdict == "blocked"
    assert "web-nsg rule deny-vnet" in got.sentence
    assert got.hops[-1].name == "network security group web-nsg" and got.hops[-1].native_id == NSG


async def test_internet_needs_a_public_address_and_a_load_balancer_is_unsure():
    gw = await ends(world(), GW, "Microsoft.Network/applicationGateways", "gw")
    web = await ends(world(), WEB, "Microsoft.Compute/virtualMachines", "web")
    assert net.check([net.THE_INTERNET], gw, "tcp", 443).verdict == "reachable"
    got = net.check([net.THE_INTERNET], web, "tcp", 443)
    assert got.verdict == "blocked" and "web has no public address" in got.sentence
    lb = await ends(world(), LB, "Microsoft.Network/loadBalancers", "ilb")
    assert lb[0].addrs == ["10.0.1.10/32"] and lb[0].internet == net.DENY
    assert net.check(lb, web, "tcp", 443).verdict == "unsure"  # backends see the client


async def test_a_public_vm_with_no_nsg_is_closed_to_the_internet():
    routes = world()
    bare = nic(WEB_NIC, WEB, "10.0.2.4", "web")
    del bare["properties"]["networkSecurityGroup"]
    bare["properties"]["ipConfigurations"][0]["properties"]["publicIPAddress"] = {"id": "/pip"}
    web = await ends({**routes, u(WEB_NIC): bare}, WEB, "Microsoft.Compute/virtualMachines", "web")
    assert web[0].internet == net.DENY and "Azure closes a public address" in web[0].internet_why


def test_a_rule_limited_by_source_port_is_unsure():
    sp = rule("from-1000", 100, "Allow", "Tcp", "443", src="10.0.1.0/24")
    sp["properties"]["sourcePortRange"] = "1000"
    got = azure_debug._rules(
        {"id": NSG, "name": "n", "properties": {"securityRules": [sp]}},
        False,
        ["10.0.2.4/32"],
        set(),
        [],
    )
    assert got[0].peers == ["?n rule from-1000 limits source ports"]


async def test_database_private_endpoint_and_refusals():
    db = await ends(world(), DB, "Microsoft.Sql/servers/databases", "main")
    assert db[0].addrs == ["10.0.2.9/32"] and db[0].ingress == []  # policies off: no NSG
    assert db[0].internet == net.DENY
    with pytest.raises(Unsupported):
        await ends(world(), "/x/disk", "Microsoft.Compute/disks")
    with pytest.raises(CloudError) as caught:
        await ends({**world(), u(NSG): DENIED}, WEB, "Microsoft.Compute/virtualMachines")
    assert caught.value.message == (
        "Grant Reader on subscription s1 (it includes "
        "Microsoft.Network/networkSecurityGroups/read)."
    )
    assert caught.value.status == 403 and caught.value.code == "no_permission"


def log_url():
    query = f"eventTimestamp ge '2026-09-07T09:00:00Z' and resourceUri eq '{WEB}'"
    return (f"{ARM}/subscriptions/s1/providers/Microsoft.Insights/eventtypes/management/values"
            f"?api-version=2015-04-01&$filter={quote(query)}")  # fmt: skip


class Frozen(datetime):
    @classmethod
    def now(cls, tz=None):
        return WHEN


async def test_activity_log_newest_first_scrubbed_and_paged(monkeypatch):
    monkeypatch.setattr(azure_debug, "datetime", Frozen)
    stop = {"eventTimestamp": "2026-12-06T09:00:00.1234567Z", "caller": "ana@example.com",
            "operationName": {"value": "Microsoft.Compute/virtualMachines/deallocate/action"},
            "status": {"value": "Failed"}, "httpRequest": {"clientIpAddress": "203.0.113.9"},
            "properties": {"clientSecret": "x", "ok": 1, "requestbody": '{"adminPassword": "hunter2"}',
                           "responseBody": '{"adminPassword": "hunter2"}'},
            "claims": {"url": "https://a?sig=hunter4", "environmentVariables": [{"name": "A", "value": "hunter3"}]}}  # fmt: skip
    start = {"eventTimestamp": "2026-12-06T10:00:00Z", "caller": "bob",
             "operationName": {"value": "x", "localizedValue": "Start Virtual Machine"},
             "status": {"value": "Succeeded"}}  # fmt: skip
    old = [{"eventTimestamp": f"2026-11-{d:02d}T00:00:00Z", "operationName": {"value": "a/b/write"}}
           for d in range(1, 30)] * 2  # fmt: skip
    nxt = f"{ARM}/subscriptions/s1/providers/microsoft.insights/eventtypes/management/values?skiptoken=2"
    http = FakeHttp({log_url(): {"value": [stop, start, *old], "nextLink": nxt},
                     nxt: {"value": [start]}})  # fmt: skip
    ctx = make_ctx(CREDS, http)
    got = await azure_debug.history(ctx, stored(WEB, "Microsoft.Compute/virtualMachines"), None)
    assert [e.action for e in got.events[:2]] == [
        "Start Virtual Machine",
        "Deallocate (virtualMachines)",
    ]
    first = got.events[1]
    assert first.who == "ana@example.com" and first.source_ip == "203.0.113.9" and first.failed
    assert first.raw["properties"] == {"ok": 1} and first.at.year == 2026
    assert "hunter" not in str(first.raw)
    assert len(got.events) == 50 and got.window == "90 days" and got.next == f"50 {log_url()}"
    more = await azure_debug.history(ctx, stored(WEB, "x"), got.next)
    assert len(more.events) == 10 and more.next == f"0 {nxt}"
    last = await azure_debug.history(ctx, stored(WEB, "x"), more.next)
    assert len(last.events) == 1 and last.next is None
    with pytest.raises(CloudError):
        await azure_debug.history(ctx, stored(WEB, "x"), "0 https://evil.test/x")
    with pytest.raises(
        CloudError
    ):  # Azure's own host, but not the Activity Log of this subscription
        await azure_debug.history(
            ctx, stored(WEB, "x"), f"0 {ARM}/subscriptions/s1/resourceGroups/rg"
        )


async def test_activity_log_refusal_and_unregistered_provider(monkeypatch):
    monkeypatch.setattr(azure_debug, "datetime", Frozen)
    grant = (
        "Grant Reader on subscription s1 (it includes Microsoft.Insights/eventtypes/values/read)."
    )
    for answer, words in ((DENIED, grant),
                          (CloudError("no", status=409),
                           "Register the Microsoft.Insights provider on subscription s1.")):  # fmt: skip
        ctx = make_ctx(CREDS, FakeHttp({log_url(): answer}))
        with pytest.raises(CloudError) as caught:
            await azure_debug.history(ctx, stored(WEB, "Microsoft.Compute/virtualMachines"), None)
        assert caught.value.message == words


def health_url(rid):
    return (f"{ARM}{rid}/providers/Microsoft.ResourceHealth/availabilityStatuses/current"
            "?api-version=2022-10-01")  # fmt: skip


async def test_health_reads_resource_health_and_the_vm_instance_view():
    http = FakeHttp({
        health_url(WEB): {"properties": {"availabilityState": "Available",
                                         "summary": "There are no known problems."}},
        f"{ARM}{WEB}/instanceView?api-version=2024-07-01": {
            "statuses": [{"code": "ProvisioningState/succeeded"}, {"code": "PowerState/running"}],
            "vmAgent": {"statuses": [{"displayStatus": "Not Ready"}]}},
        health_url(DB): {"properties": {"availabilityState": "Degraded", "summary": "Slow."}},
    })  # fmt: skip
    ctx = make_ctx(CREDS, http)
    vm = await azure_debug.health(ctx, stored(WEB, "Microsoft.Compute/virtualMachines"))
    assert vm.state == "running"
    assert [(c.name, c.status, c.text) for c in vm.checks] == [
        ("Resource health", "ok", "There are no known problems."),
        ("VM agent", "bad", "Not Ready"),
    ]
    db = await azure_debug.health(ctx, stored(DB, "Microsoft.Sql/servers/databases"))
    assert db.state == "degraded" and db.checks[0].status == "bad"
    with pytest.raises(Unsupported):
        await azure_debug.health(ctx, stored(VNET, "Microsoft.Network/virtualNetworks"))
    http.routes[health_url(DB)] = CloudError("no", status=409)
    with pytest.raises(CloudError) as caught:
        await azure_debug.health(ctx, stored(DB, "Microsoft.Sql/servers/databases"))
    assert caught.value.message == (
        "Register the Microsoft.ResourceHealth provider on subscription s1."
    )


def role(name, actions, not_actions=()):
    return {"properties": {"roleName": name, "permissions": [
        {"actions": list(actions), "notActions": list(not_actions)}]}}  # fmt: skip


async def test_access_lists_role_and_deny_assignments():
    roles = "/subscriptions/s1/providers/Microsoft.Authorization/roleDefinitions"
    at = "?api-version=2022-04-01&$filter=atScope()"

    def assign(n, role_id, scope, kind="User", **more):
        return {"id": f"/a/{n}", "properties": {"roleDefinitionId": f"{roles}/{role_id}",
                "principalId": f"p{n}", "principalType": kind, "scope": scope, **more}}  # fmt: skip

    http = FakeHttp({
        f"{ARM}{WEB}/providers/Microsoft.Authorization/roleAssignments{at}": {"value": [
            assign(1, "reader", "/subscriptions/s1"),
            assign(2, "owner", "/subscriptions/s1/resourceGroups/rg", "ServicePrincipal",
                   condition="@Resource[x] == 'y'"),
            assign(3, "netc", "/subscriptions/s1"),
            assign(4, "ops", WEB, "Group")]},
        f"{ARM}{WEB}/providers/Microsoft.Authorization/denyAssignments{at}": {"value": [
            {"id": "/d/1", "properties": {"denyAssignmentName": "locked", "scope": "/subscriptions/s1",
             "permissions": [{"actions": ["*/delete"]}],
             "principals": [{"id": azure_debug.EVERYONE, "type": "SystemDefined"}]}}]},
        f"{ARM}{roles}/reader?api-version=2022-04-01": role("Reader", ["*/read"]),
        f"{ARM}{roles}/owner?api-version=2022-04-01": role("Owner", ["*"]),
        f"{ARM}{roles}/netc?api-version=2022-04-01": role("Network Contributor", ["Microsoft.Network/*"]),
        f"{ARM}{roles}/ops?api-version=2022-04-01": role(
            "VM ops", ["Microsoft.Compute/virtualMachines/start/action",
                       "Microsoft.Compute/virtualMachines/*"],
            ["Microsoft.Compute/virtualMachines/delete"]),
    })  # fmt: skip
    got = await azure_debug.access(
        make_ctx(CREDS, http), stored(WEB, "Microsoft.Compute/virtualMachines")
    )
    rows = [(g.who, g.can, g.via, g.unsure is not None, g.deny) for g in got.grants]
    assert rows == [
        ("User p1", "can read it", "role Reader at subscription s1", False, False),
        ("Service principal p2", "can do anything with it", "role Owner at resource group rg",
         True, False),
        ("Group p4", "can do anything with it", "role VM ops at this resource", True, False),
        ("Everyone", "can delete it", "deny assignment locked at subscription s1", False, True),
    ]  # fmt: skip
    assert "condition" in got.grants[1].unsure and "virtualMachines/delete" in got.grants[2].unsure
    assert "Microsoft Graph" in got.notes[0]


async def test_canvas_draws_the_vnet_with_routes_peering_targets_and_rules():
    got = await azure_debug.canvas(
        make_ctx(CREDS, FakeHttp(world())),
        stored(VNET, "Microsoft.Network/virtualNetworks", "vnet"),
    )
    kinds = {
        b.id.rsplit("/", 1)[-1]: (b.kind, (b.parent or "").rsplit("/", 1)[-1]) for b in got.blocks
    }
    assert kinds == {"vnet": ("network", ""), "front": ("subnet", "vnet"), "app": ("subnet", "vnet"),
                     "10.0.3.4": ("gateway", "vnet"), "gw": ("lb", "front"), "hub": ("peer", "vnet"),
                     "web": ("vm", "app"), "api": ("vm", "app"), "ilb": ("lb", "front")}  # fmt: skip
    lines = {(x.a.rsplit("/", 1)[-1], x.b.rsplit("/", 1)[-1], x.kind, x.label) for x in got.lines}
    assert lines == {("app", "10.0.3.4", "route", "0.0.0.0/0"), ("vnet", "hub", "peering", "Connected"),
                     ("ilb", "web", "target", "443"), ("api", "web", "rule", "TCP 8080")}  # fmt: skip
    assert got.notes
    with pytest.raises(Unsupported):
        await azure_debug.canvas(make_ctx(CREDS, FakeHttp({})), stored(WEB, "Microsoft.Compute/x"))


async def test_a_machine_with_only_a_public_ipv6_address_is_not_sure():
    routes = world()
    nic = next(v for v in routes.values() if isinstance(v, dict) and v.get("id") == WEB_NIC)
    nic["properties"]["ipConfigurations"].append(
        {"properties": {"privateIPAddressVersion": "IPv6", "publicIPAddress": {"id": "/pip6"}}}
    )
    web = await ends(routes, WEB, "Microsoft.Compute/virtualMachines", "web")
    got = net.check([net.THE_INTERNET], web, "tcp", 443)
    assert got.verdict == "unsure" and "public IPv6 address" in got.reasons[0], got
