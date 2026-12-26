"""The drift watcher (L26) without OpenTofu or a cloud: the activity logs are fakes that return
write events, the check's plan is a fake that records which environment it checked."""

import json
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import quote

import pytest
from sqlalchemy import select

from omnikrux.cloud.http import CloudError
from omnikrux.infra import watch
from omnikrux.infra.decisions import LATE
from omnikrux.infra.models import (
    Account,
    Drift,
    Environment,
    History,
    Resource,
    SplitMember,
    SplitState,
)
from omnikrux.infra.providers import aws_debug, azure_debug, gcp_debug, oci_debug
from tests.infra.conftest import NOW
from tests.infra.test_providers_fakes import FakeHttp, make_ctx

ARN = "arn:aws:ec2:eu-west-1:123456789012:instance/i-web"
VM = "/subscriptions/s1/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/web"
BUCKET = "arn:aws:s3:::shop-logs"
SIZE = {"key": "web", "type": "vm", "action": "update", "note": None,
        "fields": [{"name": "size", "before": "m", "after": "s"}]}  # fmt: skip
GRANT = "Grant cloudtrail:LookupEvents to this AWS login."


class Log:
    """A fake activity log: the write events it returns, and every read asked of it."""

    def __init__(self) -> None:
        self.events: list[tuple[datetime, list[str]]] = []
        self.error: Exception | None = None
        self.cut = False
        self.asked: list[tuple] = []

    async def writes(self, ctx, scopes, since, until):
        self.asked.append((ctx.account["id"], scopes, since, until))
        if self.error:
            raise self.error
        return list(self.events), self.cut


def held(*ids: str) -> dict:
    return {"resources": [{"mode": "managed", "type": "x", "name": i.rsplit("/", 1)[-1],
                           "instances": [{"attributes": {"id": i}}]} for i in ids]}  # fmt: skip


async def setup(infra):
    """Environments `a` (the AWS instance), `b` (another AWS one), `m` (an S3 bucket through the
    split, no state) and `z` (the Azure VM)."""
    state = infra.app.state
    infra.hub.accounts.append({"id": "aws1", "provider": "aws", "name": "Shop", "scope": "1"})
    t = SimpleNamespace(infra=infra, state=state, logs={"aws": Log(), "azure": Log()},
                        checked=[], changes=[SIZE])  # fmt: skip
    state.debuggers = t.logs

    async def check(session, environment, code, lines):
        t.checked.append(environment.id)
        return [dict(c) for c in t.changes]

    state.runs.check = check
    box = state.box

    def env(id_, account, *ids):
        return Environment(id=id_, service="shop", name=id_, account_ids=[account], definitions=[],
                           code={"main.tf": "#"}, created_at=NOW,
                           state=box.encrypt(json.dumps(held(*ids)).encode()) if ids else None)  # fmt: skip

    async with state.sessionmaker() as session:
        session.add_all([
            Account(id="aws1", provider="aws", name="Shop",
                    regions=[{"region": "eu-west-1", "enabled": True},
                             {"region": "us-west-2", "enabled": False}]),
            env("a", "aws1", "i-web", ARN), env("b", "aws1", "i-db"), env("m", "aws1"),
            env("z", "az1", VM),
            Resource(id="r1", account_id="aws1", provider="aws", native_id=BUCKET, name="logs",
                     type="s3:bucket", scope="1", first_seen=NOW, last_seen=NOW),
            SplitState(id="s1", account_id="aws1", name="logs", kind="service",
                       environment_id="m", created_at=NOW),
            SplitMember(resource_id="r1", account_id="aws1", state_id="s1", type="s3:bucket",
                        why="tag"),
        ])  # fmt: skip
        await session.commit()
    return t


async def decisions(t, environment_id: str) -> list:
    async with t.state.sessionmaker() as session:
        return list(await session.scalars(
            select(Drift.field).where(Drift.environment_id == environment_id)))  # fmt: skip


async def settings(t) -> dict:
    answer = await t.infra.client.get("/api/infra/drift/settings")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def test_a_cloudtrail_write_checks_only_the_environment_holding_it(infra):
    t = await setup(infra)
    watcher = t.state.watcher
    t.logs["aws"].events = [(NOW - timedelta(minutes=2), ["i-web"])]
    await watcher.tick()
    assert t.checked == ["a"]
    assert await decisions(t, "a") == ["size"] and await decisions(t, "b") == []
    account, scopes, since, until = t.logs["aws"].asked[0]
    assert (account, scopes) == ("aws1", ["eu-west-1"])  # only the regions it scans
    assert (since, until) == (NOW - watch.INTERVAL - LATE, NOW)  # one interval and a margin
    assert t.logs["azure"].asked[0][1] == ["s1"]  # the subscriptions environments hold

    await watcher.tick()  # the same event read again: the check after it already covers it
    assert t.checked == ["a"] and t.logs["aws"].asked[1][2] == NOW - LATE

    t.logs["aws"].events = [(NOW + timedelta(minutes=1), [BUCKET])]  # an ARN, through the split
    await watcher.tick()
    assert t.checked == ["a", "m"]
    body = await settings(t)
    assert body["watch"] is True and body["watched_at"] == NOW.isoformat()
    assert body["watch_problems"] == [] and body["watch_accounts"] == 2


async def test_an_azure_activity_log_write_on_a_child_checks_its_environment(infra):
    t = await setup(infra)
    t.logs["azure"].events = [(NOW - timedelta(minutes=1), [f"{VM.upper()}/extensions/agent"])]
    await t.state.watcher.tick()
    assert t.checked == ["z"] and await decisions(t, "z") == ["size"]


GKE = "//container.googleapis.com/projects/p1/locations/europe-west1/clusters/k"


async def test_a_gcp_admin_activity_write_checks_the_environment_holding_it(infra):
    """`g` holds a bucket and a VM in its state, `k` a GKE cluster through the split."""
    t = await setup(infra)
    infra.hub.accounts.append({"id": "gcp1", "provider": "gcp", "name": "Shop", "scope": "p1"})
    t.logs["gcp"] = Log()
    box = t.state.box
    async with t.state.sessionmaker() as session:
        session.add_all([
            Environment(id="g", service="shop", name="g", account_ids=["gcp1"], definitions=[],
                        code={"main.tf": "#"}, created_at=NOW,
                        state=box.encrypt(json.dumps(held(
                            "shop-assets", "projects/p1/zones/z1/instances/web")).encode())),
            Environment(id="k", service="shop", name="k", account_ids=["gcp1"], definitions=[],
                        code={"main.tf": "#"}, created_at=NOW),
            Resource(id="r2", account_id="gcp1", provider="gcp", native_id=GKE, name="k",
                     type="container.googleapis.com/Cluster", scope="p1", first_seen=NOW,
                     last_seen=NOW),
            SplitState(id="s2", account_id="gcp1", name="k", kind="service",
                       environment_id="k", created_at=NOW),
            SplitMember(resource_id="r2", account_id="gcp1", state_id="s2", type="cluster",
                        why="tag"),
        ])  # fmt: skip
        await session.commit()
    t.logs["gcp"].events = [(NOW - timedelta(minutes=1), ["projects/_/buckets/shop-assets"])]
    await t.state.watcher.tick()
    assert t.checked == ["g"] and t.logs["gcp"].asked[0][1] == ["p1"]  # the projects scanned
    t.logs["gcp"].events = [(NOW, ["projects/p1/zones/europe-west1/clusters/k/nodePools/np"])]
    await t.state.watcher.tick()
    assert t.checked == ["g", "k"]


async def test_an_oci_audit_write_checks_the_environment_holding_it(infra):
    """`o` holds an instance and a bucket (by namespace and name) in its state."""
    t = await setup(infra)
    infra.hub.accounts.append({"id": "oci1", "provider": "oci", "name": "Shop", "scope": "ten"})
    t.logs["oci"] = Log()
    comp, vm = "ocid1.compartment.oc1..app", "ocid1.instance.oc1..web"
    async with t.state.sessionmaker() as session:
        session.add_all([
            Environment(id="o", service="shop", name="o", account_ids=["oci1"], definitions=[],
                        code={"main.tf": "#"}, created_at=NOW,
                        state=t.state.box.encrypt(json.dumps(held(vm, "n/ns1/b/shop-logs")).encode())),
            Resource(id="r3", account_id="oci1", provider="oci", native_id=vm, name="web",
                     type="Instance", scope=comp, region="eu-frankfurt-1", first_seen=NOW,
                     last_seen=NOW),
            Resource(id="r4", account_id="oci1", provider="oci", native_id=comp, name="app",
                     type="Compartment", scope="ten", region=None, first_seen=NOW, last_seen=NOW),
        ])  # fmt: skip
        await session.commit()
    t.logs["oci"].events = [(NOW - timedelta(minutes=1), ["ocid1.bucket.oc1..b", "shop-logs"])]
    await t.state.watcher.tick()
    assert t.checked == ["o"] and t.logs["oci"].asked[0][1] == [("eu-frankfurt-1", comp)]


async def test_a_gcp_account_with_no_project_scanned_is_a_watch_problem_not_quiet(infra):
    t = await setup(infra)
    infra.hub.accounts.append({"id": "gcp1", "provider": "gcp", "name": "Shop", "scope": "p1"})
    t.logs["gcp"] = Log()
    async with t.state.sessionmaker() as session:
        session.add(Environment(id="g", service="shop", name="g", account_ids=["gcp1"],
                                definitions=[], code={"main.tf": "#"}, created_at=NOW,
                                state=t.state.box.encrypt(json.dumps(held("shop-assets")).encode())))  # fmt: skip
        await session.commit()
    await t.state.watcher.tick()
    assert t.logs["gcp"].asked == [] and t.state.watcher.problems["gcp1"] == watch.NO_PLACE


async def test_writes_during_its_own_apply_are_not_drift(infra):
    t = await setup(infra)
    async with t.state.sessionmaker() as session:
        session.add(History(id="h1", environment_id="a", kind="apply", actor="local",
                            started_at=NOW - timedelta(minutes=10),
                            finished_at=NOW - timedelta(minutes=5), result="done", added=0,
                            changed=1, removed=0, changes=[], output=[]))  # fmt: skip
        await session.commit()
    t.logs["aws"].events = [(NOW - timedelta(minutes=7), ["i-web"])]
    await t.state.watcher.tick()
    assert t.checked == [] and await decisions(t, "a") == []
    t.logs["aws"].events.append((NOW - timedelta(minutes=3), [ARN]))  # someone, after it
    await t.state.watcher.tick()
    assert t.checked == ["a"]


async def test_a_run_wins_and_its_environment_is_checked_after(infra):
    t = await setup(infra)
    runs = t.state.runs
    runs.busy.add("a")
    t.logs["aws"].events = [(NOW - timedelta(minutes=2), ["i-web"])]
    await t.state.watcher.tick()
    assert t.checked == [] and "a" in t.state.watcher.pending
    runs.busy.discard("a")
    t.logs["aws"].events = []
    await t.state.watcher.tick()
    assert t.checked == ["a"] and t.state.watcher.pending == {}


async def test_more_events_than_read_checks_every_environment_of_the_account(infra):
    t = await setup(infra)
    t.logs["aws"].cut = True
    await t.state.watcher.tick()
    assert sorted(t.checked) == ["a", "b", "m"]
    t.state.clock = lambda: NOW + watch.INTERVAL  # still too many: the checks just made cover it
    await t.state.watcher.tick()
    assert sorted(t.checked) == ["a", "b", "m"]


async def test_an_unreadable_state_or_an_account_scanning_no_region_never_stops_the_watch(infra):
    t = await setup(infra)
    async with t.state.sessionmaker() as session:
        (await session.get(Environment, "b")).state = b"not a state"
        (await session.get(Account, "aws1")).regions = []
        await session.commit()
    t.logs["azure"].events = [(NOW, [VM])]
    await t.state.watcher.tick()
    assert t.checked == ["z"] and t.logs["aws"].asked == []
    assert (await settings(t))["watch_problems"] == [
        {"account_id": "aws1", "message": watch.NO_REGION}
    ]
    assert (await settings(t))["watch_accounts"] == 2  # the one not read counts as tried


async def test_a_refused_read_is_a_watch_problem_and_the_switch_turns_watching_off(infra):
    t = await setup(infra)
    t.logs["aws"].error = CloudError(GRANT, status=403, code="no_permission")
    t.logs["aws"].events = [(NOW, ["i-web"])]
    await t.state.watcher.tick()
    body = await settings(t)
    assert body["watch_problems"] == [{"account_id": "aws1", "message": GRANT}]
    assert t.checked == []

    off = await t.infra.client.put("/api/infra/drift/settings", json={"watch": False})
    assert off.status_code == 200, off.text
    assert off.json()["watch"] is False and off.json()["watch_problems"] == []
    assert off.json()["watch_accounts"] == 0
    assert off.json()["watched_at"] is None and off.json()["hours"] == 6
    asked = len(t.logs["aws"].asked)
    await t.state.watcher.tick()
    assert len(t.logs["aws"].asked) == asked and (await settings(t))["watch"] is False
    assert (await t.infra.client.put("/api/infra/drift/settings", json={"hours": 5})).status_code == 422  # fmt: skip
    on = await t.infra.client.put("/api/infra/drift/settings", json={"watch": True, "hours": 12})
    assert on.json()["watch"] is True and on.json()["hours"] == 12


# ---------------------------------------------------------------- the two readers


async def test_cloudtrail_writes_read_only_writes_in_each_region_and_page():
    asked = []

    def lookup(region, **params):
        asked.append((region, dict(params)))
        if params.get("NextToken"):
            return {"Events": [{"EventTime": NOW, "Resources": [{"ResourceName": "i-2"}]}]}
        failed = json.dumps({"errorCode": "AccessDenied"})
        return {"NextToken": "n2", "Events": [
            {"EventTime": NOW, "Resources": [{"ResourceName": "i-1"}, {"ResourceName": ARN}]},
            {"EventTime": NOW, "Resources": [{"ResourceName": "i-9"}], "CloudTrailEvent": failed},
            {"EventTime": NOW, "Resources": []},
        ]}  # fmt: skip

    ctx = make_ctx({"access_key_id": "k", "secret_access_key": "s", "regions": ["eu-west-1"]},
                   aws={("cloudtrail", "lookup_events"): lookup})  # fmt: skip
    since = NOW - timedelta(minutes=20)
    got, cut = await aws_debug.writes(ctx, ["eu-west-1", "us-east-1"], since, NOW)
    assert got == [(NOW, ["i-1", ARN]), (NOW, ["i-2"])] * 2 and not cut
    region, params = asked[0]
    assert region == "eu-west-1" and params["StartTime"] == since and params["EndTime"] == NOW
    assert params["LookupAttributes"] == [{"AttributeKey": "ReadOnly", "AttributeValue": "false"}]
    assert asked[1][1]["NextToken"] == "n2" and asked[2][0] == "us-east-1"

    endless = make_ctx({"access_key_id": "k", "secret_access_key": "s"},
                       aws={("cloudtrail", "lookup_events"): {"NextToken": "n", "Events": []}})  # fmt: skip
    assert (await aws_debug.writes(endless, ["eu-west-1"], since, NOW)) == ([], True)
    denied = make_ctx({"access_key_id": "k", "secret_access_key": "s"}, aws={
        ("cloudtrail", "lookup_events"): CloudError("no", status=400, code="AccessDeniedException")})  # fmt: skip
    with pytest.raises(CloudError) as caught:
        await aws_debug.writes(denied, ["eu-west-1"], since, NOW)
    assert caught.value.message == GRANT


async def test_activity_log_writes_skip_reads_failures_and_other_categories():
    arm = "https://management.azure.com"
    since = datetime(2026, 12, 7, 9, 45, tzinfo=UTC)
    query = "eventTimestamp ge '2026-12-07T09:45:00Z' and eventTimestamp le '2026-12-07T10:00:00Z'"
    url = (f"{arm}/subscriptions/s1/providers/Microsoft.Insights/eventtypes/management/values"
           f"?api-version=2015-04-01&$filter={quote(query)}")  # fmt: skip
    nxt = f"{arm}/subscriptions/s1/providers/microsoft.insights/eventtypes/management/values?skiptoken=2"

    def event(op, status="Succeeded", category="Administrative", rid=VM):
        return {"eventTimestamp": "2026-12-07T09:50:00.1234567Z", "resourceId": rid,
                "operationName": {"value": op}, "status": {"value": status},
                "category": {"value": category}}  # fmt: skip

    http = FakeHttp({
        url: {"value": [event("Microsoft.Compute/virtualMachines/write"),
                        event("Microsoft.Compute/virtualMachines/read"),
                        event("Microsoft.Compute/virtualMachines/write", status="Failed"),
                        event("Microsoft.Authorization/policies/audit/action", category="Policy"),
                        event("Microsoft.Storage/storageAccounts/listKeys/action")],
              "nextLink": nxt},
        nxt: {"value": [event("Microsoft.Compute/virtualMachines/delete", rid=VM + "/x")],
              "nextLink": "https://evil.test/next"},
    })  # fmt: skip
    ctx = make_ctx({"kind": "bearer", "token": "tok", "tenant_id": "t"}, http)
    got, cut = await azure_debug.writes(ctx, ["s1"], since, NOW)
    assert [names for _, names in got] == [[VM], [VM + "/x"]] and not cut
    assert got[0][0].year == 2026 and got[0][0].tzinfo is not None


async def test_admin_activity_writes_skip_reads_failures_and_say_when_cut():
    since = datetime(2026, 12, 7, 9, 45, tzinfo=UTC)
    bodies = []

    def entry(method, name="projects/p1/zones/z1/instances/web", status=None):
        pp = {"methodName": method, "resourceName": name} | ({"status": status} if status else {})
        return {"timestamp": "2026-12-07T09:50:00.123456Z", "protoPayload": pp}

    def page(body):
        bodies.append(dict(body))
        if body.get("pageToken"):
            return {"entries": [entry("v1.compute.instances.delete", "projects/p1/global/x")]}
        return {"entries": [entry("v1.compute.instances.setMachineType"),
                            entry("v1.compute.instances.get"),
                            entry("storage.buckets.update", "projects/_/buckets/b",
                                  {"code": 7, "message": "denied"}),
                            entry("SetIamPolicy", "")],
                "nextPageToken": "n2"}  # fmt: skip

    ctx = make_ctx({"kind": "bearer", "token": "tok", "project": "p1"},
                   FakeHttp({"https://logging.googleapis.com/v2/entries:list": page}))  # fmt: skip
    got, cut = await gcp_debug.writes(ctx, ["p1"], since, NOW)
    assert [n for _, n in got] == [["projects/p1/zones/z1/instances/web"], ["projects/p1/global/x"]]
    assert not cut and got[0][0].tzinfo is not None
    assert bodies[0]["resourceNames"] == ["projects/p1"] and "pageToken" not in bodies[0]
    assert bodies[0]["filter"] == (
        'logName="projects/p1/logs/cloudaudit.googleapis.com%2Factivity" '
        'AND timestamp>="2026-12-07T09:45:00Z" AND timestamp<="2026-12-07T10:00:00Z"'
    )
    endless = FakeHttp({"https://logging.googleapis.com/v2/entries:list":
                        {"entries": [], "nextPageToken": "more"}})  # fmt: skip
    got, cut = await gcp_debug.writes(make_ctx({"kind": "bearer", "token": "tok"}, endless),
                                      ["p1"], since, NOW)  # fmt: skip
    assert cut and len(endless.calls) == gcp_debug.WRITE_PAGES
    denied = FakeHttp(
        {"https://logging.googleapis.com/v2/entries:list": CloudError("no", status=403)}
    )
    with pytest.raises(CloudError) as caught:
        await gcp_debug.writes(
            make_ctx({"kind": "bearer", "token": "tok"}, denied), ["p1"], since, NOW
        )
    assert caught.value.message == "Grant Logs Viewer (roles/logging.viewer) on project p1."


async def test_audit_writes_skip_reads_failures_name_buckets_and_say_when_cut(monkeypatch):
    since, comp = datetime(2026, 12, 7, 9, 45, tzinfo=UTC), "ocid1.compartment.oc1..app"
    url = f"https://audit.eu-frankfurt-1.oraclecloud.com/20190901/auditEvents?compartmentId={comp}"
    span = "&startTime=2026-12-07T09:45:00Z&endTime=2026-12-07T10:00:00Z"

    def event(rid, action="POST", status="200", name=None):
        return {"eventTime": "2026-12-07T09:50:00.123Z",
                "data": {"resourceId": rid, "resourceName": name, "request": {"action": action},
                         "response": {"status": status}}}  # fmt: skip

    class Http(FakeHttp):  # OCI lists come back whole, with the next page token
        async def array_page(self, method, url, *, cloud, action, headers=None):
            answer = await self._answer(method, url, headers, None)
            return answer if isinstance(answer, tuple) else (answer, None)

    creds = {"kind": "oci", "tenancy": "ocid1.tenancy.oc1..ten", "regions": ["eu-frankfurt-1"]}
    http = Http({
        url + span: ([event("ocid1.instance.oc1..web"), event("ocid1.instance.oc1..web", "GET"),
                      event("ocid1.instance.oc1..db", status="409"),
                      event("ocid1.bucket.oc1..b", "PUT", name="shop-logs")], "p2"),
        f"{url}{span}&page=p2": ([event("ocid1.vcn.oc1..v", "DELETE")], None),
    })  # fmt: skip
    got, cut = await oci_debug.writes(make_ctx(creds, http), [("eu-frankfurt-1", comp)], since, NOW)
    assert [n for _, n in got] == [["ocid1.instance.oc1..web"],
                                   ["ocid1.bucket.oc1..b", "shop-logs"], ["ocid1.vcn.oc1..v"]]  # fmt: skip
    assert not cut and got[0][0].tzinfo is not None
    monkeypatch.setattr(oci_debug, "AUDIT_PAGES", 1)
    got, cut = await oci_debug.writes(make_ctx(creds, http), [("eu-frankfurt-1", comp)], since, NOW)
    assert cut and len(got) == 2
    denied = Http({url + span: CloudError("no", status=403)})
    with pytest.raises(CloudError) as caught:
        await oci_debug.writes(make_ctx(creds, denied), [("eu-frankfurt-1", comp)], since, NOW)
    assert caught.value.message == f"Grant 'read audit-events' in compartment {comp}."


def test_an_event_names_what_holds_it():
    assert watch.names_of(ARN) == [ARN, "i-web"]
    child = f"{VM}/extensions/agent".upper()
    assert watch.names_of(child) == [child.lower(), VM.lower()]
    assert watch.names_of(VM) == [VM.lower()]  # never up to its resource group
    assert "shop-assets" in watch.names_of("projects/_/buckets/shop-assets")
    assert "db" in watch.names_of("projects/p1/instances/db")  # Cloud SQL: a bare name
    pool = watch.names_of("projects/p1/zones/z1/clusters/k/nodePools/np")
    assert "projects/p1/locations/z1/clusters/k" in pool


def reports(t, environment_id: str) -> list[dict]:
    return [r for r in t.infra.hub.changes if r["place"]["id"] == environment_id]


def arrived(t, environment_id: str) -> list[tuple]:
    return [(c["kind"], c["name"]) for r in reports(t, environment_id) for c in r["changes"]]


def later(t, minutes: int) -> None:
    t.state.clock = lambda: NOW + timedelta(minutes=minutes)


async def test_an_outside_change_reaches_the_timeline_once_though_reads_overlap(infra):
    t = await setup(infra)
    t.logs["aws"].events = [(NOW - timedelta(minutes=2), [ARN, "i-web"]),
                            (NOW - timedelta(minutes=1), [BUCKET])]  # fmt: skip
    await t.state.watcher.tick()
    later(t, 5)
    await t.state.watcher.tick()
    assert arrived(t, "a") == [("Resource", "i-web")]  # one event, two names: one change
    assert arrived(t, "m") == [("s3:bucket", "logs")]  # the scan's name and type
    assert arrived(t, "b") == []
    first, second = reports(t, "b")  # watched and quiet: still told, in one stretch
    assert first["place"] == {"kind": "environment", "id": "b", "name": "shop/b"}
    assert first["watch"]["state"] == "watching"
    assert first["watch"]["since"] == second["watch"]["since"] == NOW.isoformat()
    assert second["watch"]["at"] == (NOW + timedelta(minutes=5)).isoformat()


async def test_an_apply_of_omnikrux_is_not_on_the_timeline_even_while_it_runs(infra):
    t = await setup(infra)
    t.logs["aws"].events = [(NOW - timedelta(minutes=2), ["i-web"])]
    t.state.runs.busy.add("a")  # the apply has no history yet
    await t.state.watcher.tick()
    assert arrived(t, "a") == []
    t.state.runs.busy.discard("a")
    async with t.state.sessionmaker() as session:
        session.add(History(id="h1", environment_id="a", kind="apply", actor="admin",
                            started_at=NOW - timedelta(minutes=3), finished_at=NOW,
                            result="done"))  # fmt: skip
        await session.commit()
    later(t, 5)
    t.logs["aws"].events = []
    await t.state.watcher.tick()
    assert arrived(t, "a") == []


async def test_switch_off_account_problem_and_cut_each_end_the_stretch(infra):
    t = await setup(infra)
    watcher, log = t.state.watcher, t.logs["aws"]
    await watcher.tick()
    for minutes, cut, error in ((5, True, None), (10, False, CloudError(GRANT))):
        later(t, minutes)
        log.cut, log.error = cut, error
        await watcher.tick()
    later(t, 15)
    log.error = None
    await watcher.tick()
    off = {"watch": False}
    assert (await t.infra.client.put("/api/infra/drift/settings", json=off)).status_code == 200
    later(t, 20)
    await watcher.tick()
    watches = [r["watch"] for r in reports(t, "a")]
    assert [(w["state"], w["why"]) for w in watches] == [
        ("watching", None),
        ("watching", None),
        ("not_watching", GRANT),
        ("watching", None),
        ("not_watching", "The drift watch is off in Cloud's settings."),
    ]
    assert [w["since"] for w in watches] == [w["at"] for w in watches]  # each starts anew


async def test_a_hub_without_the_route_never_stops_the_check_and_the_change_waits(infra):
    t = await setup(infra)
    t.infra.hub.changes_down = True
    t.logs["aws"].events = [(NOW - timedelta(minutes=2), ["i-web"])]
    await t.state.watcher.tick()
    assert t.checked == ["a"] and t.infra.hub.changes == []
    t.infra.hub.changes_down = False
    t.logs["aws"].events = []
    later(t, 5)
    await t.state.watcher.tick()
    assert arrived(t, "a") == [("Resource", "i-web")]
    async with t.state.sessionmaker() as session:
        await session.delete(await session.get(Environment, "b"))
        await session.commit()
    later(t, 10)
    await t.state.watcher.tick()
    assert reports(t, "b")[-1]["watch"]["why"] == "It was removed from OmniKrux."


async def test_an_environment_that_held_nothing_for_a_while_starts_a_new_stretch(infra):
    t = await setup(infra)
    await t.state.watcher.tick()

    async def hold(state):
        async with t.state.sessionmaker() as session:
            (await session.get(Environment, "b")).state = state
            await session.commit()

    async with t.state.sessionmaker() as session:
        before = (await session.get(Environment, "b")).state
    await hold(None)
    later(t, 5)
    await t.state.watcher.tick()
    await hold(before)
    later(t, 60)
    await t.state.watcher.tick()
    assert reports(t, "b")[-1]["watch"]["since"] == (NOW + timedelta(minutes=60)).isoformat()


async def test_an_environment_removed_before_a_restart_is_still_told(infra):
    t = await setup(infra)
    await t.state.watcher.tick()
    async with t.state.sessionmaker() as session:
        await session.delete(await session.get(Environment, "b"))
        await session.commit()
    t.state.watcher = watch.Watcher(t.state)  # the app starts again
    later(t, 5)
    await t.state.watcher.tick()
    removed = reports(t, "b")[-1]
    assert removed["place"]["name"] == "shop/b"
    assert (removed["watch"]["state"], removed["watch"]["why"]) == (
        "not_watching",
        "It was removed from OmniKrux.",
    )
    count = len(reports(t, "b"))
    t.state.watcher = watch.Watcher(t.state)
    await t.state.watcher.tick()
    assert len(reports(t, "b")) == count  # told once, then forgotten


async def test_one_environment_the_hub_fails_on_does_not_hold_up_the_others(infra):
    t = await setup(infra)
    t.infra.hub.changes_fail = {"a"}
    t.logs["aws"].events = [(NOW - timedelta(minutes=2), ["i-web"])]
    await t.state.watcher.tick()
    assert reports(t, "a") == [] and reports(t, "b") and reports(t, "m") and reports(t, "z")
    t.infra.hub.changes_fail = set()
    t.logs["aws"].events = []
    later(t, 5)
    await t.state.watcher.tick()
    assert arrived(t, "a") == [("Resource", "i-web")]
