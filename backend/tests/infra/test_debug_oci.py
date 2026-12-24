"""Oracle Cloud debug reads against fake OCI answers: path rules, Audit, health, policies, canvas."""

import re

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra import net
from omnikrux.infra.providers import oci_debug
from omnikrux.infra.providers.base import Stored, Unsupported
from tests.infra.test_providers_fakes import FakeHttp, make_ctx

TEN = "ocid1.tenancy.oc1..ten"
COMP = "ocid1.compartment.oc1..app"
CREDS = {"kind": "oci", "tenancy": TEN, "regions": ["eu-frankfurt-1"]}
IAAS = "https://iaas.eu-frankfurt-1.oraclecloud.com"
DB = "https://database.eu-frankfurt-1.oraclecloud.com"
AUDIT = f"https://audit.eu-frankfurt-1.oraclecloud.com/20190901/auditEvents?compartmentId={COMP}"
IDENT = "https://identity.eu-frankfurt-1.oci.oraclecloud.com/20160918"
VCN, SN_A, SN_B = "ocid1.vcn.oc1..v1", "ocid1.subnet.oc1..a", "ocid1.subnet.oc1..b"
IGW, LPG = "ocid1.internetgateway.oc1..igw", "ocid1.localpeeringgateway.oc1..lpg"
NSG_LB, NSG_WEB = "ocid1.networksecuritygroup.oc1..lb", "ocid1.networksecuritygroup.oc1..web"
WEB, LB = "ocid1.instance.oc1..web", "ocid1.loadbalancer.oc1..lb"
DBS = "ocid1.dbsystem.oc1..db"
ALL_OUT = {"direction": "EGRESS", "protocol": "all", "destination": "0.0.0.0/0"}


class Http(FakeHttp):
    """FakeHttp with OCI's array lists (a list here is one reply, not a reply per call); Audit's
    moving time window is left out of the URL."""

    def __init__(self, routes: dict):
        super().__init__({k: (v, None) if isinstance(v, list) else v for k, v in routes.items()})
        self.urls: list[str] = []

    async def _answer(self, method, url, headers, body):
        self.urls.append(url)
        return await super()._answer(method, re.sub(r"&startTime=[^&]*&endTime=[^&]*", "", url),
                                     headers, body)  # fmt: skip

    async def array_page(self, method, url, *, cloud, action, headers=None):
        answer = await self._answer(method, url, headers, None)
        return answer if isinstance(answer, tuple) else (answer, None)


def stored(rid, type_, name="x"):
    return Stored(rid, name, type_, None, COMP, "eu-frankfurt-1")


def web_in(port=443, stateless=False, source=NSG_LB, kind="NETWORK_SECURITY_GROUP"):
    return {"direction": "INGRESS", "protocol": "6", "source": source, "sourceType": kind,
            "isStateless": stateless,
            "tcpOptions": {"destinationPortRange": {"min": port, "max": port}}}  # fmt: skip


def world(web_rules=None, sl_in=(), sl_out=(ALL_OUT,)):
    """One VCN: a public LB in subnet a, a private VM in subnet b, a route to an internet gateway."""
    subnet = {"vcnId": VCN, "routeTableId": "ocid1.routetable.oc1..rt",
              "securityListIds": ["ocid1.securitylist.oc1..sl"]}  # fmt: skip
    return {
        f"{IAAS}/20160918/vnicAttachments?compartmentId={COMP}&instanceId={WEB}": [
            {"vnicId": "ocid1.vnic.oc1..n1", "lifecycleState": "ATTACHED"}],
        f"{IAAS}/20160918/vnics/ocid1.vnic.oc1..n1": {
            "subnetId": SN_B, "privateIp": "10.0.2.5", "nsgIds": [NSG_WEB]},
        f"{IAAS}/20170115/loadBalancers/{LB}": {
            "subnetIds": [SN_A], "isPrivate": False, "networkSecurityGroupIds": [NSG_LB]},
        f"{IAAS}/20160918/subnets/{SN_A}": {**subnet, "id": SN_A, "cidrBlock": "10.0.1.0/24"},
        f"{IAAS}/20160918/subnets/{SN_B}": {**subnet, "id": SN_B, "cidrBlock": "10.0.2.0/24",
                                           "prohibitPublicIpOnVnic": True},
        f"{IAAS}/20160918/vcns/{VCN}": {"id": VCN, "displayName": "main", "cidrBlocks": ["10.0.0.0/16"]},
        f"{IAAS}/20160918/routeTables/ocid1.routetable.oc1..rt": {"routeRules": [
            {"destination": "0.0.0.0/0", "destinationType": "CIDR_BLOCK", "networkEntityId": IGW}]},
        f"{IAAS}/20160918/securityLists/ocid1.securitylist.oc1..sl": {
            "id": "ocid1.securitylist.oc1..sl", "displayName": "default",
            "ingressSecurityRules": list(sl_in), "egressSecurityRules": list(sl_out)},
        f"{IAAS}/20160918/networkSecurityGroups/{NSG_LB}": {"id": NSG_LB, "displayName": "lb-nsg"},
        f"{IAAS}/20160918/networkSecurityGroups/{NSG_LB}/securityRules": [ALL_OUT],
        f"{IAAS}/20160918/networkSecurityGroups/{NSG_WEB}": {"id": NSG_WEB, "displayName": "web-nsg"},
        f"{IAAS}/20160918/networkSecurityGroups/{NSG_WEB}/securityRules":
            [web_in(), ALL_OUT] if web_rules is None else web_rules,
    }  # fmt: skip


async def ends(answers, rid, type_):
    return await oci_debug.endpoint(make_ctx(CREDS, Http(answers)), stored(rid, type_, "web"))


async def test_nsg_from_the_lb_reaches_then_a_changed_rule_or_a_stateless_rule_blocks():
    lb = await ends(world(), LB, "LoadBalancer")
    web = await ends(world(), WEB, "Instance")
    got = net.check(lb, web, "tcp", 443)
    assert got.verdict == "reachable", got
    assert got.hops[-1].text == f"Allowed by NSG web-nsg: Allow TCP 443 from {NSG_LB}"
    assert [h.side for h in got.hops] == ["from", "route", "to"]
    assert web[0].cloud == TEN and web[0].groups == {f"nsg:{NSG_WEB}"}
    assert [r.kind for r in web[0].routes] == ["local", "internet"]

    web = await ends(world([web_in(22), ALL_OUT]), WEB, "Instance")
    got = net.check(lb, web, "tcp", 443)
    assert got.verdict == "blocked" and "NSG web-nsg allows TCP 443" in got.sentence, got
    assert got.hops[-1].native_id == NSG_WEB

    # A stateless security list rule lets 443 in, but nothing lets the replies out again.
    stateless = web_in(stateless=True, source="10.0.1.0/24", kind="CIDR_BLOCK")
    web = await ends(world([], sl_in=[stateless], sl_out=[]), WEB, "Instance")
    got = net.check(lb, web, "tcp", 443)
    assert got.verdict == "blocked" and "the replies (ports 1024-65535) are blocked" in got.sentence


async def test_internet_needs_a_public_address_and_refusals_name_the_grant():
    web = await ends(world(), WEB, "Instance")
    got = net.check([net.THE_INTERNET], web, "tcp", 443)
    assert got.verdict == "blocked" and "has no public address" in got.sentence
    lb = await ends(world(), LB, "LoadBalancer")
    assert lb[0].internet == net.ALLOW
    with pytest.raises(Unsupported):
        await ends(world(), "ocid1.bucket.x", "Bucket")
    answers = {**world(), f"{IAAS}/20160918/subnets/{SN_B}": CloudError("no", status=404)}
    with pytest.raises(CloudError) as caught:
        await ends(answers, WEB, "Instance")
    assert caught.value.message == f"Grant 'read virtual-network-family' in compartment {COMP}."
    assert caught.value.status == 403 and caught.value.code == "no_permission"


def audit(rid, name, when, status="200"):
    return {"eventType": "com.oraclecloud.ComputeApi.InstanceAction", "eventTime": when,
            "data": {"resourceId": rid, "eventName": name,
                     "identity": {"principalName": "ana", "ipAddress": "203.0.113.9",
                                  "credentials": "secret-id"},
                     "request": {"headers": {"Authorization": ["Signature x"]}, "action": "POST",
                                 "url": "postgres://u:hunter2@db", "config": {"A": "hunter3"}},
                     "response": {"status": status}}}  # fmt: skip


async def test_audit_events_are_filtered_newest_first_scrubbed_with_a_cursor(monkeypatch):
    monkeypatch.setattr(oci_debug, "AUDIT_PAGES", 2)
    http = Http({
        AUDIT: ([audit(WEB, "InstanceAction", "2026-12-01T09:00:00Z", "409"),
                 audit("ocid1.instance.oc1..other", "TerminateInstance", "2026-12-02T09:00:00Z")], "p2"),
        f"{AUDIT}&page=p2": ([audit(WEB, "UpdateInstance", "2026-12-03T09:00:00Z")], "p3"),
    })  # fmt: skip
    got = await oci_debug.history(make_ctx(CREDS, http), stored(WEB, "Instance"), None)
    assert [e.action for e in got.events] == ["Update instance", "Instance action"]
    older = got.events[1]
    assert older.who == "ana" and older.source_ip == "203.0.113.9" and older.failed
    assert "credentials" not in older.raw["data"]["identity"]
    assert older.raw["data"]["request"] == {"action": "POST", "url": "postgres://u:(hidden)@db",
                                           "config": {"A": "(hidden)"}}  # fmt: skip
    assert got.window == "90 days" and got.next.endswith(":p3")

    http.routes[f"{AUDIT}&page=p3"] = ([], None)
    again = await oci_debug.history(make_ctx(CREDS, http), stored(WEB, "Instance"), got.next)
    assert again.events == [] and again.next is None
    start = re.search(r"startTime=[^&]+", http.urls[0])[0]  # the cursor keeps the first window
    assert start in http.urls[-1] and http.urls[-1].endswith("&page=p3")


async def test_audit_refusal_names_the_grant():
    http = Http({AUDIT: CloudError("no", status=404)})
    with pytest.raises(CloudError) as caught:
        await oci_debug.history(make_ctx(CREDS, http), stored(WEB, "Instance"), None)
    assert caught.value.message == f"Grant 'read audit-events' in compartment {COMP}."
    with pytest.raises(CloudError):
        await oci_debug.history(make_ctx(CREDS, http), stored(WEB, "Instance"), "nonsense")


async def test_health_of_an_instance_a_db_system_and_a_load_balancer():
    lb = f"{IAAS}/20170115/loadBalancers/{LB}"
    http = Http({
        f"{IAAS}/20160918/instances/{WEB}": {"lifecycleState": "RUNNING"},
        f"{DB}/20160918/dbSystems/{DBS}": {"lifecycleState": "UPDATING", "lifecycleDetails": "Patching"},
        lb: {"lifecycleState": "ACTIVE", "backendSets": {"web": {}}},
        f"{lb}/health": {"status": "WARNING"},
        f"{lb}/backendSets/web/health": {"status": "WARNING", "totalBackendCount": 3,
                                         "criticalStateBackendNames": ["10.0.2.6:443"]},
    })  # fmt: skip
    ctx = make_ctx(CREDS, http)
    vm = await oci_debug.health(ctx, stored(WEB, "Instance"))
    assert vm.state == "running" and (vm.checks[0].status, vm.checks[0].text) == ("ok", "Running")
    db = await oci_debug.health(ctx, stored(DBS, "DbSystem"))
    assert db.state == "updating" and db.checks[0].status == "wait"
    assert db.checks[0].text == "Updating: Patching"
    got = await oci_debug.health(ctx, stored(LB, "LoadBalancer"))
    assert [(c.name, c.status, c.text) for c in got.checks] == [
        ("Load balancer health", "bad", "Warning"),
        ("Backends in web", "bad", "2 healthy, 1 unhealthy"),
    ]
    with pytest.raises(Unsupported):
        await oci_debug.health(ctx, stored("ocid1.vcn.x", "Vcn"))


async def test_access_reads_policies_up_to_the_tenancy():
    http = Http({
        f"{IDENT}/compartments/{COMP}": {"name": "app", "compartmentId": TEN},
        f"{IDENT}/policies?compartmentId={TEN}": [{"id": "p1", "name": "root", "statements": [
            "Allow group Admins to manage all-resources in tenancy",
            "Allow group Ops, Devs to use instance-family in compartment app where "
            + "request.permission != 'INSTANCE_DELETE'",
            "Allow group Net to manage virtual-network-family in compartment app",
            "Allow group Other to manage instances in compartment other",
            "Endorse group Ops to read objects in tenancy Partner",
        ]}],
        f"{IDENT}/policies?compartmentId={COMP}": [{"id": "p2", "name": "local", "statements": [
            f"allow any-user to inspect instances in compartment id {COMP}",
            "Allow group Own to read instances in compartment app",
        ]}],
    })  # fmt: skip
    got = await oci_debug.access(make_ctx(CREDS, http), stored(WEB, "Instance"))
    rows = [(g.who, g.can, g.via, bool(g.unsure)) for g in got.grants]
    assert rows == [  # the resource's own compartment first, then up to the tenancy
        ("Any user or service in the tenancy", "has some rights on it", "the policy local", False),
        ("Group Own", "can read it", "the policy local", False),
        ("Group Admins", "can do anything with it", "the policy root", False),
        ("Group Ops", "can change and use and read it", "the policy root", True),
        ("Group Devs", "can change and use and read it", "the policy root", True),
        ("Someone OmniKrux can't name", "has some rights on it", "the policy root", True),
    ], rows
    assert "INSTANCE_DELETE" in got.grants[3].unsure
    assert "Endorse group Ops" in got.grants[5].unsure and got.grants[2].native_id == "p1"
    assert any("tag-based" in n for n in got.notes)


async def test_canvas_draws_the_vcn_with_routes_targets_and_peering():
    rt = {"id": "ocid1.routetable.oc1..rt", "routeRules": [
        {"destination": "0.0.0.0/0", "networkEntityId": IGW},
        {"destination": "10.9.0.0/16", "networkEntityId": LPG}]}  # fmt: skip
    in_vcn = f"compartmentId={COMP}&vcnId={VCN}"
    http = Http({
        f"{IAAS}/20160918/subnets?{in_vcn}": [
            {"id": SN_A, "displayName": "public", "routeTableId": rt["id"]},
            {"id": SN_B, "displayName": "private", "routeTableId": rt["id"]}],
        f"{IAAS}/20160918/routeTables?{in_vcn}": [rt],
        f"{IAAS}/20160918/localPeeringGateways?{in_vcn}": [
            {"id": LPG, "displayName": "to-shared", "peeringStatus": "PEERED",
             "peerAdvertisedCidr": "10.9.0.0/16"}],
        f"{IAAS}/20160918/vnicAttachments?compartmentId={COMP}": [
            {"instanceId": WEB, "vnicId": "n1", "subnetId": SN_B, "lifecycleState": "ATTACHED"}],
        f"{IAAS}/20160918/instances?compartmentId={COMP}": [{"id": WEB, "displayName": "web"}],
        f"{IAAS}/20170115/loadBalancers?compartmentId={COMP}": [
            {"id": LB, "displayName": "front", "subnetIds": [SN_A],
             "backendSets": {"web": {"backends": [{"ipAddress": "10.0.2.5", "port": 443}]}}}],
        f"{DB}/20160918/dbSystems?compartmentId={COMP}": [
            {"id": DBS, "displayName": "orders", "subnetId": SN_B}],
        f"{DB}/20160918/autonomousDatabases?compartmentId={COMP}": [],
        f"{IAAS}/20160918/privateIps?subnetId={SN_A}": [],
        f"{IAAS}/20160918/privateIps?subnetId={SN_B}": [{"ipAddress": "10.0.2.5", "vnicId": "n1"}],
    })  # fmt: skip
    got = await oci_debug.canvas(make_ctx(CREDS, http), stored(VCN, "Vcn", "main"))
    kinds = {b.id: (b.kind, b.parent) for b in got.blocks}
    assert kinds == {VCN: ("network", None), SN_A: ("subnet", VCN), SN_B: ("subnet", VCN),
                     IGW: ("gateway", VCN), LPG: ("peer", VCN), WEB: ("vm", SN_B),
                     LB: ("lb", VCN), DBS: ("database", SN_B)}  # fmt: skip
    lines = {(x.a, x.b, x.kind, x.label) for x in got.lines}
    assert (LB, WEB, "target", "443") in lines and (SN_A, IGW, "route", "0.0.0.0/0") in lines
    assert (VCN, LPG, "peering", "10.9.0.0/16") in lines
    with pytest.raises(Unsupported):
        await oci_debug.canvas(make_ctx(CREDS, http), stored(WEB, "Instance"))


async def test_a_machine_with_only_a_public_ipv6_address_is_not_sure():
    answers = world()
    answers[f"{IAAS}/20160918/subnets/{SN_B}"]["ipv6CidrBlocks"] = ["2603:c020::/64"]
    answers[f"{IAAS}/20160918/ipv6?vnicId=ocid1.vnic.oc1..n1"] = [{"ipAddress": "2603:c020::5"}]
    web = await ends(answers, WEB, "Instance")
    got = net.check([net.THE_INTERNET], web, "tcp", 22)
    assert got.verdict == "unsure" and "public IPv6 address" in got.reasons[0], got
