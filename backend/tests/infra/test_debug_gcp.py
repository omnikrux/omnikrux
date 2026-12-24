"""Google Cloud debug reads against fake Google answers: firewall and routes, audit logs, health,
IAM policies and the network canvas."""

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra import net
from omnikrux.infra.providers import gcp_debug
from omnikrux.infra.providers.base import Stored, Unsupported, scrub
from tests.infra.test_providers_fakes import FakeHttp, make_ctx

CREDS = {"kind": "bearer", "token": "tok", "project": "p1"}
API = "https://compute.googleapis.com/compute/v1/projects/p1"
LINK = "https://www.googleapis.com/compute/v1/projects/p1"  # how selfLinks come back
WEB = "//compute.googleapis.com/projects/p1/zones/z1/instances/web"
LB = "//compute.googleapis.com/projects/p1/global/forwardingRules/front"
DB = "//cloudsql.googleapis.com/projects/p1/instances/db"
BUCKET = "//storage.googleapis.com/logs"
NET = "//compute.googleapis.com/projects/p1/global/networks/main"
LOGGING = "https://logging.googleapis.com/v2/entries:list"
SQL = "https://sqladmin.googleapis.com/v1/projects/p1/instances"
CRM = "https://cloudresourcemanager.googleapis.com/v1/projects/p1:getIamPolicy"


def stored(native_id, kind, name="x"):
    return Stored(native_id, name, "t", kind, "p1", None)


def world(firewalls=(), policies=()):
    """One network: an external HTTPS load balancer in front of VM web (tag web), a Cloud SQL
    database on a private services range, a default internet route and a peering."""
    allow = {
        "name": "allow-lb",
        "network": f"{LINK}/global/networks/main",
        "priority": 1000,
        "direction": "INGRESS",
        "sourceRanges": ["35.191.0.0/16", "130.211.0.0/22"],
        "targetTags": ["web"],
        "allowed": [{"IPProtocol": "tcp", "ports": ["443"]}],
    }
    ssh = {
        "name": "ssh-from-bastion",
        "network": f"{LINK}/global/networks/main",
        "priority": 1000,
        "sourceTags": ["bastion"],
        "allowed": [{"IPProtocol": "tcp", "ports": ["22"]}],
    }
    vm = {
        "name": "web",
        "status": "RUNNING",
        "tags": {"items": ["web"]},
        "serviceAccounts": [{"email": "app@p1.iam.gserviceaccount.com"}],
        "networkInterfaces": [
            {
                "network": f"{LINK}/global/networks/main",
                "subnetwork": f"{LINK}/regions/r1/subnetworks/front",
                "networkIP": "10.0.1.5",
            }
        ],
    }
    bastion = {
        "name": "bastion",
        "tags": {"items": ["bastion"]},
        "networkInterfaces": [
            {
                "network": f"{LINK}/global/networks/main",
                "subnetwork": f"{LINK}/regions/r1/subnetworks/front",
                "networkIP": "10.0.1.9",
                "accessConfigs": [{"natIP": "34.0.0.9"}],
            }
        ],
    }
    backend = {
        "name": "web-bs",
        "selfLink": f"{LINK}/global/backendServices/web-bs",
        "backends": [{"group": f"{LINK}/zones/z1/instanceGroups/web-ig"}],
    }
    fr = {
        "name": "front",
        "IPAddress": "34.1.1.1",
        "loadBalancingScheme": "EXTERNAL_MANAGED",
        "portRange": "443-443",
        "target": f"{LINK}/global/targetHttpsProxies/px",
    }
    return {
        f"{API}/zones/z1/instances/web": vm,
        f"{API}/global/networks/main": {
            "name": "main", "subnetworks": [f"{LINK}/regions/r1/subnetworks/front"],
            "peerings": [{"name": "servicenetworking-googleapis-com", "state": "ACTIVE",
                          "network": "https://www.googleapis.com/compute/v1/projects/sn-1/global/networks/servicenetworking"}]},
        f"{API}/global/networks/main/getEffectiveFirewalls": {
            "firewalls": [allow, ssh, *firewalls], "firewallPolicys": list(policies)},
        f"{API}/global/routes": {"items": [
            {"destRange": "10.0.1.0/24", "network": f"{LINK}/global/networks/main",
             "nextHopNetwork": f"{LINK}/global/networks/main", "priority": 0},
            {"destRange": "0.0.0.0/0", "network": f"{LINK}/global/networks/main", "priority": 1000,
             "nextHopGateway": f"{LINK}/global/gateways/default-internet-gateway"}]},
        f"{API}/global/addresses": {"items": [
            {"name": "psa", "purpose": "VPC_PEERING", "address": "10.9.0.0", "prefixLength": 16,
             "network": f"{LINK}/global/networks/main"}]},
        f"{API}/global/forwardingRules/front": fr,
        f"{API}/global/targetHttpsProxies/px": {"urlMap": f"{LINK}/global/urlMaps/um"},
        f"{API}/global/urlMaps/um": {"defaultService": f"{LINK}/global/backendServices/web-bs"},
        f"{API}/global/backendServices/web-bs": backend,
        f"{API}/zones/z1/instanceGroups/web-ig": {"network": f"{LINK}/global/networks/main"},
        f"{API}/zones/z1/instanceGroups/web-ig/listInstances": {"items": [
            {"instance": f"{LINK}/zones/z1/instances/web"}]},
        f"{API}/global/backendServices/web-bs/getHealth": {"healthStatus": [
            {"healthState": "HEALTHY"}, {"healthState": "UNHEALTHY"}]},
        f"{SQL}/db": {"name": "db", "state": "RUNNABLE", "ipAddresses": [{"type": "PRIVATE", "ipAddress": "10.9.0.3"}],
                      "settings": {"activationPolicy": "ALWAYS", "ipConfiguration": {
                          "privateNetwork": "projects/p1/global/networks/main"}},
                      "scheduledMaintenance": {"startTime": "2026-12-09T02:00:00Z"}},
        SQL: {"items": [{"name": "db", "settings": {"ipConfiguration": {
            "privateNetwork": "projects/p1/global/networks/main"}}}]},
        f"{API}/aggregated/instances": {"items": {"zones/z1": {"instances": [vm, bastion]}}},
        f"{API}/aggregated/forwardingRules": {"items": {"global": {"forwardingRules": [fr]}}},
    }  # fmt: skip


async def ends(routes, native_id, kind):
    return await gcp_debug.endpoint(make_ctx(CREDS, FakeHttp(routes)), stored(native_id, kind))


async def test_firewall_from_the_lb_reaches_then_a_deny_at_equal_priority_blocks():
    lb = await ends(world(), LB, "lb")
    web = await ends(world(), WEB, "vm")
    assert lb[0].addrs == gcp_debug.GOOGLE_RANGES and lb[0].internet == net.ALLOW
    assert web[0].groups == {"tag:web", "sa:app@p1.iam.gserviceaccount.com"}
    got = net.check(lb, web, "tcp", 443)
    assert got.verdict == "reachable", got
    assert got.hops[-1].text == (
        "Allowed by allow-lb: Allow TCP 443 from 35.191.0.0/16, 130.211.0.0/22"
    )
    assert got.hops[-1].native_id == NET and web[0].cloud == "p1"
    # the other network's rule is not read
    assert {r.name for r in web[0].ingress[0].ingress} == {
        "allow-lb", "ssh-from-bastion", "the implied deny ingress rule"}  # fmt: skip

    deny = {"name": "deny-lb", "network": f"{LINK}/global/networks/main", "priority": 1000,
            "sourceRanges": ["0.0.0.0/0"], "denied": [{"IPProtocol": "tcp", "ports": ["400-500"]}]}  # fmt: skip
    web = await ends(world([deny]), WEB, "vm")
    got = net.check(lb, web, "tcp", 443)
    assert got.verdict == "blocked" and "Blocked by deny-lb" in got.sentence

    got = net.check(lb, web, "tcp", 8080)
    assert got.verdict == "blocked" and "the implied deny ingress rule" in got.sentence
    got = net.check([net.THE_INTERNET], web, "tcp", 443)
    assert got.verdict == "blocked" and "has no external IP address" in got.sentence


async def test_vm_reaches_the_private_database_through_the_peering():
    web = await ends(world(), WEB, "vm")
    db = await ends(world(), DB, "database")
    assert db[0].addrs == ["10.9.0.3/32"] and db[0].internet == net.DENY
    got = net.check(web, db, "tcp", 5432)
    assert got.verdict == "reachable", got
    assert got.hops[1].text == "Through the peering servicenetworking-googleapis-com."
    with pytest.raises(Unsupported):
        await ends(world(), BUCKET, "bucket")


async def test_a_firewall_policy_makes_the_answer_unsure():
    web = await ends(world(policies=[{"name": "org-policy"}]), WEB, "vm")
    db = await ends(world(), DB, "database")
    got = net.check(web, db, "tcp", 5432)
    assert got.verdict == "unsure"
    assert any("firewall policy" in r for r in got.reasons)


def test_scrub_drops_more_secret_keys_and_script_values():
    raw = {
        "apiKey": "a",
        "Signature": "b",
        "connection_string": "c",
        "DB_PASSWD": "d",
        "ok": 1,
        "metadata": {
            "items": [
                {"key": "startup-script", "value": "curl -u me:pw"},
                {"name": "DB_PASSWORD", "value": "x"},
                {"key": "zone", "value": "z1"},
            ]
        },
    }
    assert scrub(raw) == {
        "ok": 1,
        "metadata": {
            "items": [
                {"key": "startup-script"},
                {"name": "DB_PASSWORD"},
                {"key": "zone", "value": "z1"},
            ]
        },
    }


async def test_a_refusal_names_the_grant():
    routes = {
        **world(),
        f"{API}/global/networks/main/getEffectiveFirewalls": CloudError("no", status=403),
    }
    with pytest.raises(CloudError) as caught:
        await ends(routes, WEB, "vm")
    assert caught.value.message == "Grant Compute Viewer (roles/compute.viewer) on project p1."
    assert caught.value.status == 403 and caught.value.code == "no_permission"


async def test_admin_activity_newest_first_scrubbed_with_cursor():
    asked = {}

    def entries(body):
        asked.update(body)
        return {"nextPageToken": "n2", "entries": [
            {"timestamp": "2026-12-06T09:00:00.123456789Z", "protoPayload": {
                "methodName": "v1.compute.instances.stop",
                "authenticationInfo": {"principalEmail": "ana@example.com"},
                "requestMetadata": {"callerIp": "203.0.113.9"}, "status": {"code": 7},
                "request": {"password": "x", "ok": 1, "env": [{"name": "A", "value": "hunter3"}],
                            "environmentVariables": {"A": "hunter2"}}}},
            {"timestamp": "2026-12-06T10:00:00Z", "protoPayload": {
                "methodName": "v1.compute.instances.start",
                "authenticationInfo": {"principalEmail": "bob@example.com"}}},
        ]}  # fmt: skip

    ctx = make_ctx(CREDS, FakeHttp({LOGGING: entries}))
    got = await gcp_debug.history(ctx, stored(WEB, "vm"), "n1")
    assert asked["resourceNames"] == ["projects/p1"] and asked["pageToken"] == "n1"
    assert 'logName="projects/p1/logs/cloudaudit.googleapis.com%2Factivity"' in asked["filter"]
    name = "projects/p1/zones/z1/instances/web"
    assert (
        f'(protoPayload.resourceName="{name}" OR protoPayload.resourceName:"{name}/")'
        in (asked["filter"])
    )
    assert asked["orderBy"] == "timestamp desc" and asked["pageSize"] == 50
    assert [e.action for e in got.events] == ["Start (instances)", "Stop (instances)"]
    stop = got.events[1]
    assert stop.who == "ana@example.com" and stop.source_ip == "203.0.113.9" and stop.failed
    assert stop.raw["protoPayload"]["request"] == {
        "ok": 1,
        "environmentVariables": {"A": "(hidden)"},
        "env": [{"name": "A", "value": "(hidden)"}],
    }
    assert got.next == "n2" and got.window == "400 days"


async def test_logging_off_or_refused_names_the_fix():
    off = CloudError("off", status=403, code="SERVICE_DISABLED")
    with pytest.raises(CloudError) as caught:
        await gcp_debug.history(
            make_ctx(CREDS, FakeHttp({LOGGING: off})), stored(DB, "database"), None
        )
    assert caught.value.message == "Enable the Cloud Logging API in project p1."
    denied = CloudError("no", status=403)
    with pytest.raises(CloudError) as caught:
        await gcp_debug.history(
            make_ctx(CREDS, FakeHttp({LOGGING: denied})), stored(DB, "database"), None
        )
    assert caught.value.message == "Grant Logs Viewer (roles/logging.viewer) on project p1."


async def test_health_of_a_vm_a_database_and_a_load_balancer():
    ctx = make_ctx(CREDS, FakeHttp(world()))
    vm = await gcp_debug.health(ctx, stored(WEB, "vm"))
    assert vm.state == "running" and [(c.name, c.status, c.text) for c in vm.checks] == [
        ("Instance status", "ok", "Running")]  # fmt: skip
    db = await gcp_debug.health(ctx, stored(DB, "database"))
    assert db.state == "runnable"
    assert [(c.name, c.status, c.text) for c in db.checks] == [
        ("Database state", "ok", "Runnable"), ("Activation policy", "ok", "Always on"),
        ("Scheduled maintenance", "wait", "From 2026-12-09T02:00:00Z")]  # fmt: skip
    lb = await gcp_debug.health(ctx, stored(LB, "lb"))
    assert [(c.name, c.status, c.text) for c in lb.checks] == [
        ("Backends of web-bs in web-ig", "bad", "1 healthy, 1 unhealthy")]  # fmt: skip
    with pytest.raises(Unsupported):
        await gcp_debug.health(ctx, stored(BUCKET, "bucket"))


async def test_access_reads_bucket_and_project_policies():
    bucket = {
        "bindings": [
            {"role": "roles/storage.objectViewer", "members": ["allUsers"]},
            {
                "role": "roles/storage.objectAdmin",
                "members": ["group:ops@example.com"],
                "condition": {"title": "office hours", "expression": "request.time < x"},
            },
        ]
    }
    project = {"bindings": [
        {"role": "roles/owner", "members": ["user:ana@example.com"]},
        {"role": "roles/compute.admin", "members": ["user:bob@example.com"]},
        {"role": "projects/p1/roles/custom", "members": ["serviceAccount:ci@p1.iam.gserviceaccount.com"]},
    ]}  # fmt: skip
    asked = {}
    routes = {"https://storage.googleapis.com/storage/v1/b/logs/iam?optionsRequestedPolicyVersion=3": bucket,
              CRM: lambda body: asked.update(body) or project}  # fmt: skip
    got = await gcp_debug.access(make_ctx(CREDS, FakeHttp(routes)), stored(BUCKET, "bucket"))
    assert asked == {"options": {"requestedPolicyVersion": 3}}
    rows = [(g.who, g.can, g.unsure) for g in got.grants]
    assert rows == [
        ("Anyone", "can read it", None),
        ("Group ops@example.com", "can delete and change and read it", "a condition applies (office hours)"),
        ("User ana@example.com", "can do anything with it", None),
        ("Service account ci@p1.iam.gserviceaccount.com", "has the role projects/p1/roles/custom",
         "OmniKrux doesn't read custom role permissions"),
    ]  # fmt: skip
    assert got.grants[0].via == "roles/storage.objectViewer in the bucket's IAM policy"
    assert "deny policies" in got.notes[0]


async def test_canvas_draws_the_network():
    got = await gcp_debug.canvas(make_ctx(CREDS, FakeHttp(world())), stored(NET, "network", "main"))
    sub = "//compute.googleapis.com/projects/p1/regions/r1/subnetworks/front"
    parents = {b.id: b.parent for b in got.blocks}
    assert parents[WEB] == sub and parents[sub] == NET and parents[NET] is None
    by_id = {b.id: b.kind for b in got.blocks}
    assert by_id[LB] == "lb" and by_id[DB] == "database" and by_id[WEB] == "vm"
    assert (
        by_id["//compute.googleapis.com/projects/p1/global/gateways/default-internet-gateway"]
        == "gateway"
    )
    assert (
        by_id["//compute.googleapis.com/projects/sn-1/global/networks/servicenetworking"] == "peer"
    )
    lines = {(x.a.rsplit("/", 1)[-1], x.b.rsplit("/", 1)[-1], x.kind, x.label) for x in got.lines}
    assert ("front", "web", "target", "443-443") in lines
    assert ("bastion", "web", "rule", "TCP 22") in lines and (
        "web",
        "bastion",
        "rule",
        "TCP 22",
    ) not in lines
    assert ("main", "default-internet-gateway", "route", "0.0.0.0/0") in lines
    assert ("main", "servicenetworking", "peering", "servicenetworking-googleapis-com") in lines
    assert got.notes == []


async def test_a_machine_with_only_a_public_ipv6_address_is_not_sure():
    answers = world()
    nic = answers[f"{API}/zones/z1/instances/web"]["networkInterfaces"][0]
    nic["ipv6AccessConfigs"] = [{"externalIpv6": "2600:1900::5"}]
    web = await ends(answers, WEB, "vm")
    got = net.check([net.THE_INTERNET], web, "tcp", 22)
    assert got.verdict == "unsure" and "public IPv6 address" in got.reasons[0], got
