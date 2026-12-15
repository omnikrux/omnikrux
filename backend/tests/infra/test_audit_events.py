"""Management events for Security: each provider's reader on fake logs, and `/internal/audit-events`
(cursors, the cap, one account failing, write logins left out, no secret leaving)."""

import json
from datetime import timedelta
from types import SimpleNamespace

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra import audit_events
from omnikrux.infra.models import Account
from omnikrux.infra.providers import aws_debug, azure_debug, gcp_debug, oci_debug
from tests.infra.conftest import NOW
from tests.infra.test_providers_fakes import FakeHttp, make_ctx

SINCE = NOW - timedelta(minutes=20)


@pytest.fixture(autouse=True)
def fresh_pace():
    yield
    aws_debug._trail_slot.clear()  # the pace is kept per account id; leave none for other tests


async def test_aws_reads_signins_and_iam_with_who_and_keeps_no_secret():
    asked = []

    def lookup(region, **params):
        asked.append((region, dict(params)))
        root = {"eventSource": "signin.amazonaws.com", "awsRegion": region,
                "sourceIPAddress": "1.2.3.4", "userIdentity": {"type": "Root", "arn": "arn:root"},
                "additionalEventData": {"MFAUsed": "No"}}  # fmt: skip
        key = {"eventSource": "iam.amazonaws.com", "errorCode": "AccessDenied",
               "userIdentity": {"type": "IAMUser", "arn": "arn:alice"},
               "requestParameters": {"userName": "bob", "secretAccessKey": "SHH"}}  # fmt: skip
        return {"Events": [
            {"EventId": "e1", "EventName": "ConsoleLogin", "EventTime": NOW,
             "CloudTrailEvent": json.dumps(root)},
            {"EventId": "e2", "EventName": "CreateAccessKey", "EventTime": NOW,
             "Username": "alice", "Resources": [{"ResourceName": "bob"}],
             "CloudTrailEvent": json.dumps(key)},
            {"EventId": "e2", "EventName": "CreateAccessKey", "EventTime": NOW},
        ]}  # fmt: skip

    ctx = make_ctx({"access_key_id": "k", "secret_access_key": "s"},
                   aws={("cloudtrail", "lookup_events"): lookup})  # fmt: skip
    got, capped = await aws_debug.audit(ctx, ["us-east-1"], SINCE, NOW, 100)
    assert not capped and [r["id"] for r in got] == ["e1", "e2"]
    assert (got[0]["actor_type"], got[0]["actor"], got[0]["action"]) == ("root", "arn:root", "ConsoleLogin")  # fmt: skip
    assert got[0]["detail"]["request"]["extra"] == {"MFAUsed": "No"}
    assert (got[1]["outcome"], got[1]["resource"], got[1]["actor_type"]) == ("failure", "bob", "user")  # fmt: skip
    assert "SHH" not in json.dumps(got, default=str) and asked[0][1]["LookupAttributes"][0]["AttributeValue"] == "false"  # fmt: skip


async def test_aws_says_when_more_is_left_and_a_refusal_names_the_grant():
    endless = make_ctx({"access_key_id": "k", "secret_access_key": "s"}, aws={
        ("cloudtrail", "lookup_events"): lambda r, **p: {"NextToken": "n", "Events": [
            {"EventId": f"e{len(str(p))}", "EventName": "X", "EventTime": NOW}]}})  # fmt: skip
    got, capped = await aws_debug.audit(endless, ["us-east-1"], SINCE, NOW, 1)
    assert capped and len(got) == 1
    denied = make_ctx({"access_key_id": "k", "secret_access_key": "s"}, aws={
        ("cloudtrail", "lookup_events"): CloudError("no", status=400, code="AccessDeniedException")})  # fmt: skip
    with pytest.raises(CloudError) as caught:
        await aws_debug.audit(denied, ["us-east-1"], SINCE, NOW, 5)
    assert caught.value.message == "Grant cloudtrail:LookupEvents to this AWS login."


async def test_azure_keeps_ended_administrative_writes_only():
    arm = "https://management.azure.com"
    query = "eventTimestamp ge '2026-12-07T09:40:00Z' and eventTimestamp le '2026-12-07T10:00:00Z'"
    from urllib.parse import quote

    url = (f"{arm}/subscriptions/s1/providers/Microsoft.Insights/eventtypes/management/values"
           f"?api-version=2015-04-01&$filter={quote(query)}")  # fmt: skip

    def event(i, op, status="Succeeded", caller="ana@x.com", category="Administrative"):
        return {"eventDataId": i, "eventTimestamp": "2026-12-07T09:50:00Z", "caller": caller,
                "operationName": {"value": op}, "status": {"value": status},
                "category": {"value": category}, "resourceId": "/subscriptions/s1/x",
                "properties": {"password": "no", "role": "Owner"}}  # fmt: skip

    http = FakeHttp({url: {"value": [
        event("1", "Microsoft.Authorization/roleAssignments/write"),
        event("2", "Microsoft.Authorization/roleAssignments/write", status="Started"),
        event("3", "Microsoft.Compute/virtualMachines/read"),
        event("4", "Microsoft.Storage/storageAccounts/listKeys/action"),
        event("5", "Microsoft.Network/networkSecurityGroups/write", "Failed",
              "11111111-2222-3333-4444-555555555555"),
        event("6", "Microsoft.Insights/diagnosticSettings/delete", category="Policy"),
    ]}})  # fmt: skip
    ctx = make_ctx({"kind": "bearer", "token": "t", "tenant_id": "t"}, http)
    got, capped = await azure_debug.audit(ctx, ["s1"], SINCE, NOW, 10)
    assert [(r["id"], r["actor_type"], r["outcome"]) for r in got] == [
        ("1", "user", "success"), ("5", "service", "failure")]  # fmt: skip
    assert got[0]["detail"]["request"] == {"role": "Owner"} and not capped


async def test_gcp_reads_admin_activity_newest_first_and_says_when_cut():
    def entry(i, method, who):
        return {"insertId": i, "timestamp": "2026-12-07T09:50:00Z", "protoPayload": {
            "methodName": method, "resourceName": "projects/p1", "serviceName": "iam.googleapis.com",
            "authenticationInfo": {"principalEmail": who}, "requestMetadata": {"callerIp": "9.9.9.9"},
            "request": {"policy": {"bindings": 1}, "privateKeyData": "SHH"}}}  # fmt: skip

    bodies = []

    def page(body):
        bodies.append(dict(body))
        return {"entries": [entry("a", "SetIamPolicy", "ana@x.com"),
                            entry("b", "google.iam.admin.v1.CreateServiceAccountKey",
                                  "sa@p1.iam.gserviceaccount.com"),
                            entry("c", "v1.compute.instances.get", "ana@x.com")],
                "nextPageToken": "more"}  # fmt: skip

    ctx = make_ctx({"kind": "bearer", "token": "t"},
                   FakeHttp({"https://logging.googleapis.com/v2/entries:list": page}))  # fmt: skip
    got, capped = await gcp_debug.audit(ctx, ["p1"], SINCE, NOW, 2)
    assert capped and [(r["id"], r["actor_type"]) for r in got] == [("a", "user"), ("b", "service")]
    assert bodies[0]["orderBy"] == "timestamp desc" and "SHH" not in json.dumps(got, default=str)
    assert got[0]["source_ip"] == "9.9.9.9" and got[0]["detail"]["service"] == "iam.googleapis.com"


async def test_oci_reads_writes_with_who_and_region():
    comp = "ocid1.tenancy.oc1..ten"
    url = f"https://audit.eu-frankfurt-1.oraclecloud.com/20190901/auditEvents?compartmentId={comp}"
    span = "&startTime=2026-12-07T09:40:00Z&endTime=2026-12-07T10:00:00Z"

    def event(i, action, name="CreateUser", status="200"):
        return {"eventID": i, "eventTime": "2026-12-07T09:50:00Z", "source": "Identity",
                "data": {"eventName": name, "resourceName": "bob", "request": {"action": action},
                         "response": {"status": status},
                         "identity": {"principalName": "ana", "principalId": "ocid1.user.oc1..a",
                                      "ipAddress": "5.5.5.5"}}}  # fmt: skip

    class Http(FakeHttp):
        async def array_page(self, method, url, *, cloud, action, headers=None):
            answer = await self._answer(method, url, headers, None)
            return answer if isinstance(answer, tuple) else (answer, None)

    http = Http(
        {
            url + span: (
                [event("1", "POST"), event("2", "GET"), event("3", "POST", status="401")],
                None,
            )
        }
    )
    creds = {"kind": "oci", "tenancy": comp, "regions": ["eu-frankfurt-1"]}
    got, capped = await oci_debug.audit(make_ctx(creds, http), [("eu-frankfurt-1", comp)], SINCE, NOW, 10)  # fmt: skip
    assert [(r["id"], r["outcome"], r["actor_type"], r["region"]) for r in got] == [
        ("1", "success", "user", "eu-frankfurt-1"), ("3", "failure", "user", "eu-frankfurt-1")]  # fmt: skip
    assert not capped and got[0]["actor"] == "ana" and got[0]["source_ip"] == "5.5.5.5"


# the route


def row(i, at, **over):
    return {"id": i, "at": at, "actor": "ana", "actor_type": "user", "action": "X",
            "resource": None, "source_ip": None, "outcome": "success", "region": None,
            "detail": {}} | over  # fmt: skip


@pytest.fixture
async def cloud(infra):
    state, calls = infra.app.state, []

    async def reader(ctx, scopes, since, until, cap):
        calls.append((ctx.account["id"], scopes, since, until, cap))
        if ctx.account["id"] == "bad":
            raise CloudError(
                "Grant cloudtrail:LookupEvents to this AWS login.", code="no_permission"
            )
        if ctx.account["id"] == "many":
            return [
                row("m2", NOW - timedelta(minutes=2)),
                row("m1", NOW - timedelta(minutes=3)),
            ], True
        return [row("n2", NOW - timedelta(minutes=1)), row("n1", NOW - timedelta(minutes=4))], False

    state.debuggers = {p: SimpleNamespace(audit=reader) for p in ("aws", "azure", "gcp", "oci")}
    infra.hub.accounts = [{"id": i, "provider": "aws", "name": i, "scope": "1"}
                          for i in ("ok", "okw", "bad", "many")] + [
        {"id": "g", "provider": "gcp", "name": "g", "scope": "p"}]  # fmt: skip
    async with state.sessionmaker() as session:
        session.add_all([
            Account(id="ok", provider="aws", name="Shop", write_login_id="okw",
                    regions=[{"region": "eu-west-1", "enabled": True},
                             {"region": "ap-south-1", "enabled": False}]),
            Account(id="bad", provider="aws", name="Bad"),
            Account(id="many", provider="aws", name="Many"),
            Account(id="g", provider="gcp", name="Empty GCP"),
            Account(id="gone", provider="aws", name="Gone"),
            Account(id="cf", provider="cloudflare", name="No reader"),
        ])  # fmt: skip
        await session.commit()
    infra.calls = calls
    return infra


async def ask(cloud, after=None):
    answer = await cloud.client.post("/internal/audit-events", json={"after": after or {}})
    assert answer.status_code == 200, answer.text
    return answer.json()


async def test_each_account_is_read_once_with_its_own_cursor_and_errors_stay_apart(cloud):
    cursor = (NOW - timedelta(hours=1)).isoformat()
    body = await ask(cloud, {"ok": cursor})
    by = {c[0]: c for c in cloud.calls}
    assert set(by) == {"ok", "bad", "many"}  # not the write login, not Cloudflare
    assert by["ok"][1] == ["us-east-1", "eu-west-1"] and by["ok"][2] == NOW - timedelta(hours=1)
    assert by["bad"][2] == NOW - timedelta(hours=24) and by["ok"][4] == audit_events.CAP
    assert [e["id"] for e in body["events"]] == ["n1", "m1", "m2", "n2"]  # oldest first
    times = [e["time"] for e in body["events"]]
    assert times == sorted(times)
    first = next(e for e in body["events"] if e["id"] == "n2")
    assert (first["account_name"], first["provider"], first["outcome"]) == ("Shop", "aws", "success")  # fmt: skip
    # a quiet read keeps a little overlap; a capped one goes on from its newest event
    assert body["cursors"]["ok"] == (NOW - audit_events.LATE).isoformat()
    assert body["cursors"]["many"] == (NOW - timedelta(minutes=2)).isoformat()
    assert "bad" not in body["cursors"]
    errors = {e["account_id"]: e for e in body["errors"]}
    assert errors["bad"]["code"] == "no_permission" and "LookupEvents" in errors["bad"]["message"]
    assert errors["many"]["code"] == "too_many"
    assert errors["g"]["code"] == "no_place" and errors["gone"]["code"] == "not_listed"


async def test_a_cursor_never_moves_back_and_a_bad_one_is_refused(cloud):
    recent = (NOW - timedelta(minutes=1)).isoformat()
    body = await ask(cloud, {"ok": recent})
    assert body["cursors"]["ok"] == recent
    broken = await ask(cloud, {"ok": "not a time", "many": recent})  # only its own account fails
    assert {e["account_id"]: e["code"] for e in broken["errors"]}["ok"] == "cursor"
    assert broken["cursors"]["ok"] == "not a time" and "many" in broken["cursors"]
    future = await ask(cloud, {"ok": (NOW + timedelta(days=1)).isoformat()})
    assert future["cursors"]["ok"] == NOW.isoformat()  # never past now
    old = await ask(cloud, {"ok": "2000-01-01T00:00:00+00:00"})
    assert any(c[0] == "ok" and c[2] == NOW - audit_events.BACK for c in cloud.calls) and old


async def test_a_read_over_the_cap_is_halved_and_one_that_kept_nothing_is_not_a_crash(cloud):
    windows = []

    async def reader(ctx, scopes, since, until, cap):
        windows.append((since, until))
        if ctx.account["id"] == "many" and until - since > timedelta(hours=7):
            return [row("x", since)], True  # the whole day is too much; half of it is not
        if ctx.account["id"] == "bad":
            return [], True  # nothing kept, still over the pages
        return [], False

    cloud.app.state.debuggers = {"aws": SimpleNamespace(audit=reader)}
    body = await ask(cloud)
    many = [w for w in windows if w[0] == NOW - timedelta(hours=24)]
    assert any(u - s == timedelta(hours=12) for s, u in many)
    assert body["cursors"]["many"] == (NOW - timedelta(hours=18)).isoformat()  # goes on from there
    errors = {e["account_id"]: e["code"] for e in body["errors"]}
    assert errors["bad"] == "too_many" and "many" not in errors and "ok" not in errors


async def test_azure_drops_the_request_and_reply_bodies():
    from omnikrux.infra.providers.base import audit_row

    got = azure_debug._audit({"eventDataId": "1", "eventTimestamp": "2026-12-07T09:50:00Z",
                              "operationName": {"value": "Microsoft.Web/sites/config/write"},
                              "status": {"value": "Succeeded"}, "category": {"value": "Administrative"},
                              "properties": {"requestbody": "{conn}", "responseBody": "{key}",
                                             "statusCode": "OK"}})  # fmt: skip
    assert got["detail"]["request"] == {"statusCode": "OK"}
    row = audit_row("1", NOW, None, "unknown", "A", None, None, False, None, "s",
                    {"connection": "Server=x;Password=hunter2;"})  # fmt: skip
    assert "hunter2" not in json.dumps(row, default=str)
