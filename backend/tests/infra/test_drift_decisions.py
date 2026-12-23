"""Drift as decisions (L21) without OpenTofu: the check's plan is a fake that returns the changes
a real one would list, the translator is the stand-in, and the activity log is a fake reader."""

from datetime import timedelta
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from omnikrux.cloud.http import CloudError
from omnikrux.infra import codegen, drift
from omnikrux.infra.decisions import NO_EVENT, main_of
from omnikrux.infra.engine.changes import SENSITIVE
from omnikrux.infra.environments import render_input
from omnikrux.infra.models import Drift, Environment, Plan
from omnikrux.infra.providers.base import Event, History
from tests.infra.conftest import NOW, found
from tests.infra.test_codegen import everything
from tests.infra.test_debug_routes import FakeDebugger, rid
from tests.infra.test_environments import StandIn, new_env, vm

PORTAL = "c44b4083-3bb0-49c1-b47d-974e53cbdf3c"
SIZE = {"key": "web", "type": "vm", "action": "update", "note": None,
        "fields": [{"name": "size", "before": "m", "after": "s"}]}  # fmt: skip


async def setup(infra, live_size="s"):
    """One applied environment whose `web` was adopted from the synced `/vm/web`."""
    infra.readers["azure"].resources = [found("/vm/web", facts={"core": {"size": live_size}})]
    await infra.synced()
    state = infra.app.state
    state.codegen = StandIn()
    reader = FakeDebugger()
    state.debuggers = {p: reader for p in ("aws", "azure", "gcp", "oci")}
    made = await new_env(infra.client)
    async with state.sessionmaker() as session:
        environment = await session.get(Environment, made["id"])
        environment.definitions = environment.applied = [
            vm("web", size="s") | {"adopted_from": rid("/vm/web")}
        ]
        environment.last_apply_at = NOW - timedelta(days=1)
        session.add(Plan(id="applied", environment_id=environment.id, status="applied",
                         code={"main.tf": "#"}, created_at=NOW - timedelta(days=1)))  # fmt: skip
        await session.commit()
    t = SimpleNamespace(infra=infra, state=state, id=made["id"], reader=reader, changes=[])

    async def check(session, environment, code, lines):
        return [dict(c) for c in t.changes]

    state.runs.check = check
    return t


async def checked(t, changes) -> dict:
    t.changes = changes
    await drift.check_soon(t.state, t.id)
    return (await t.infra.client.get(f"/api/infra/environments/{t.id}")).json()


async def listed(t, query="") -> dict:
    answer = await t.infra.client.get(f"/api/infra/drift/decisions{query}")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def decide(t, decision_id: str, choice: str, **more):
    return await t.infra.client.post(f"/api/infra/drift/decisions/{decision_id}",
                                     json={"choice": choice, **more})  # fmt: skip


async def source(t, row: dict, provider: str | None = None) -> dict:
    async with t.state.sessionmaker() as session:  # read again each time
        stored = await session.get(Drift, row["id"])
        stored.source = None
        stored.provider = provider or stored.provider
        await session.commit()
    answer = await t.infra.client.get(f"/api/infra/drift/decisions/{row['id']}/source")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def test_a_check_makes_one_decision_per_field_and_resource(infra):
    t = await setup(infra)
    changes = [
        SIZE | {"fields": SIZE["fields"] + [
            {"name": "admin_password", "before": SENSITIVE, "after": SENSITIVE}]},
        {"key": "db", "type": "vm", "action": "create", "fields": [], "note": None},
        {"key": "old", "type": "vm", "action": "delete", "fields": [], "note": None},
        {"key": "imp", "type": "vm", "action": "import", "fields": [], "note": None},
    ]  # fmt: skip
    got = await checked(t, changes)
    assert got["status"] == "drift" and got["drift"]["counts"] == {
        "added": 1, "changed": 1, "removed": 1}  # fmt: skip
    body = await listed(t, f"?environment={t.id}")
    rows = {(r["key"], r["field"]): r for r in body["items"]}
    assert set(rows) == {("web", "size"), ("web", "admin_password"), ("db", None), ("old", None)}
    assert body["total"] == 4 and body["expected"] == 0
    assert body["environments"] == [{"id": t.id, "name": "shop/dev", "count": 4}]
    size = rows[("web", "size")]
    assert (size["code"], size["cloud"], size["suggestion"]) == ("s", "m", "accept")
    assert size["provider"] == "azure" and size["can_accept"] and size["outcome"] == "pending"
    secret = rows[("web", "admin_password")]
    assert secret["sensitive"] and secret["code"] is None and secret["cloud"] is None
    assert secret["suggestion"] == "put_back"
    assert rows[("db", None)]["missing"] and rows[("db", None)]["suggestion"] == "put_back"
    assert rows[("old", None)]["extra"] and rows[("old", None)]["suggestion"] is None

    again = await checked(t, [SIZE | {"fields": [{"name": "size", "before": "l", "after": "s"}]}])
    body = await listed(t)
    assert [(r["key"], r["field"], r["cloud"]) for r in body["items"]] == [("web", "size", "l")]
    assert body["items"][0]["id"] == size["id"] and again["status"] == "drift"
    await checked(t, [])
    assert (await listed(t))["items"] == []
    async with t.state.sessionmaker() as session:
        outcomes = set(await session.scalars(select(Drift.outcome)))
    assert outcomes == {"resolved"}


async def test_the_source_reads_the_change_from_the_activity_log(infra):
    t = await setup(infra)
    await checked(t, [SIZE])
    row = (await listed(t))["items"][0]
    write = Event(NOW - timedelta(hours=1), "ana@contoso.com", "Update VM", "203.0.113.9",
                  {"claims": {"appid": PORTAL}})  # fmt: skip
    newer_read = Event(NOW - timedelta(minutes=30), "bot", "Read VM", None,
                       {"operationName": {"value": "Microsoft.Compute/virtualMachines/read"}})  # fmt: skip
    failed = Event(NOW - timedelta(minutes=20), "eve", "Update VM", None, {}, failed=True)
    after = Event(NOW + timedelta(hours=1), "bob", "Update VM", None, {})  # after it was found
    t.reader.history_answer = History([after, failed, newer_read, write], None, "90 days")
    got = await source(t, row)
    assert got == {"status": "found", "who": "ana@contoso.com", "how": "the Azure portal",
                   "at": write.at.isoformat(), "action": "Update VM", "message": None,
                   "reason": "ana@contoso.com made this change from the Azure portal, "
                             "on 07 Dec 2026 at 09:00 UTC."}  # fmt: skip
    t.reader.history_answer = History([], None, "90 days")  # kept: not read again
    again = await t.infra.client.get(f"/api/infra/drift/decisions/{row['id']}/source")
    assert again.json()["who"] == "ana@contoso.com"
    assert (await listed(t))["items"][0]["source"]["status"] == "found"

    console = {"userAgent": "AWS Internal", "eventName": "ModifyInstanceAttribute"}
    cli = {"userAgent": "aws-cli/2.15.0 Python/3.11.6", "eventName": "ModifyInstanceAttribute"}
    for raw, how in ((console | {"userAgent": "console.amazonaws.com"}, "the AWS Console"),
                     (cli, "the AWS CLI")):  # fmt: skip
        t.reader.history_answer = History(
            [Event(NOW - timedelta(minutes=5), "arn:aws:iam::1:user/bo", "ModifyInstanceAttribute",
                   None, raw),
             Event(NOW - timedelta(minutes=1), "bo", "DescribeInstances", None,
                   {"eventName": "DescribeInstances", "readOnly": True})], None, "90 days")  # fmt: skip
        got = await source(t, row, provider="aws")
        assert got["status"] == "found" and got["how"] == how
        assert got["reason"].startswith(f"arn:aws:iam::1:user/bo made this change from {how}, ")


async def test_gcp_and_oci_audit_events_explain_who_and_how(infra):
    t = await setup(infra)
    await checked(t, [SIZE])
    row = (await listed(t))["items"][0]

    def gcp(agent, method="v1.compute.instances.setMachineType"):
        return {"protoPayload": {"methodName": method,
                                 "requestMetadata": {"callerSuppliedUserAgent": agent}}}  # fmt: skip

    def oci(identity, action="PUT", name="UpdateInstance"):
        return {"data": {"eventName": name, "identity": identity, "request": {"action": action}}}

    cases = (
        (
            "gcp",
            gcp("Mozilla/5.0 (Windows NT 10.0)"),
            gcp("x", "v1.compute.instances.get"),
            "the Google Cloud console",
        ),
        (
            "gcp",
            gcp("google-cloud-sdk gcloud/502.0.0"),
            gcp("x", "beta.compute.instances.list"),
            "the gcloud CLI",
        ),
        (
            "gcp",
            gcp("Terraform/1.9 terraform-provider-google/8.12.0"),
            gcp("x", "x.get"),
            "Terraform",
        ),
        (
            "oci",
            oci({"consoleSessionId": "csid1"}),
            oci({}, "GET", "GetInstance"),
            "the OCI Console",
        ),
        (
            "oci",
            oci({"userAgent": "Oracle-PythonCLI/3.50.0"}),
            oci({}, "HEAD", "HeadObject"),
            "the OCI CLI",
        ),
        (
            "oci",
            oci({"userAgent": "Oracle-JavaSDK/3.40"}),
            oci({}, "GET", "ListVnics"),
            "an OCI SDK",
        ),
    )
    for provider, write, read, how in cases:
        t.reader.history_answer = History(
            [Event(NOW - timedelta(minutes=1), "bot", "Read", None, read),
             Event(NOW - timedelta(minutes=5), "ana@example.com", "Update", None, write)],
            None, "90 days")  # fmt: skip
        got = await source(t, row, provider=provider)
        assert (got["status"], got["who"], got["how"]) == ("found", "ana@example.com", how)


async def test_no_event_and_a_failed_read_say_so_and_a_failure_is_not_kept(infra):
    t = await setup(infra)
    await checked(t, [SIZE])
    row = (await listed(t))["items"][0]
    before_apply = Event(NOW - timedelta(days=2), "ana", "Update VM", None, {})
    t.reader.history_answer = History([before_apply], "more", "90 days")
    got = await source(t, row)
    assert got["status"] == "none" and got["message"] == NO_EVENT and got["who"] is None
    assert t.reader.cursors == [None], "older than the last apply: no further page is read"

    t.reader.history_answer = CloudError("Grant Reader on subscription s.", status=403)
    got = await source(t, row)
    assert got["status"] == "unavailable" and got["message"].startswith("Grant Reader")
    assert (await listed(t))["items"][0]["source"] is None


async def test_put_back_plans_and_a_check_during_the_plan_keeps_it(infra):
    t = await setup(infra)
    t.state.runs.start_plan = lambda plan, actor: None  # no OpenTofu: the plan stays planning
    tags = {"name": "tags.team", "before": "ops", "after": "web"}
    await checked(t, [SIZE | {"fields": SIZE["fields"] + [tags]}])
    row = next(r for r in (await listed(t))["items"] if r["field"] == "size")
    answer = await decide(t, row["id"], "put_back")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["decision"]["outcome"] == "put_back" and body["plan"]["status"] == "planning"
    assert body["rule"] is None and body["hidden"] == 0
    assert ("infra_plan", "started") in {(a["action"], a["outcome"]) for a in infra.hub.audit}
    again = await decide(t, row["id"], "accept")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "decided"

    t.state.runs.release(t.id)
    await checked(t, [SIZE])
    assert (await listed(t))["items"] == [], "the plan puts back both, and it is still open"
    async with t.state.sessionmaker() as session:
        (await session.get(Plan, body["plan"]["id"])).status = "failed"
        await session.commit()
    await checked(t, [SIZE])
    assert [r["outcome"] for r in (await listed(t))["items"]] == ["pending"]


async def test_accept_writes_the_live_value_and_ends_the_drift(infra):
    t = await setup(infra)
    await checked(t, [SIZE])
    row = (await listed(t))["items"][0]
    answer = await decide(t, row["id"], "accept")
    assert answer.status_code == 200, answer.text
    assert answer.json()["decision"]["outcome"] == "accepted" and answer.json()["plan"] is None
    got = (await t.infra.client.get(f"/api/infra/environments/{t.id}")).json()
    assert got["status"] == "in_sync" and got["drift"]["status"] == "in_sync"
    async with t.state.sessionmaker() as session:
        environment = await session.get(Environment, t.id)
        assert environment.definitions[0]["extras"] == {"size": "m"}
        assert environment.applied[0]["extras"] == {"size": "m"}
    assert any(a["action"] == "infra_environment_change" and a["outcome"] == "succeeded"
               for a in infra.hub.audit)  # fmt: skip
    history = (await t.infra.client.get(f"/api/infra/environments/{t.id}/history")).json()
    assert history["items"][0]["message"] == "Kept the live value of web."


async def test_the_check_after_an_accept_compares_with_the_accepted_value(infra):
    t = await setup(infra)
    handed = []

    async def check(session, environment, code, lines):
        handed.append(code)
        return [dict(c) for c in t.changes]

    t.state.runs.check = check
    await checked(t, [SIZE])
    row = (await listed(t))["items"][0]
    assert (await decide(t, row["id"], "accept")).status_code == 200
    await checked(t, [])
    async with t.state.sessionmaker() as session:
        environment = await session.get(Environment, t.id)
        want = drift.applied_code(t.state, environment)
    assert handed[0] == {"main.tf": "#"} and handed[1] == want != handed[0]


async def test_accept_is_refused_for_code_it_cant_write_and_a_missing_resource(infra):
    t = await setup(infra)
    await checked(t, [SIZE, {"key": "db", "type": "vm", "action": "create", "fields": []}])
    rows = {r["key"]: r for r in (await listed(t))["items"]}
    missing = await decide(t, rows["db"]["id"], "accept")
    assert missing.status_code == 409 and missing.json()["detail"]["code"] == "missing"
    expect = await decide(t, rows["db"]["id"], "expect")
    assert expect.status_code == 422 and expect.json()["detail"]["code"] == "cant_expect"
    async with t.state.sessionmaker() as session:
        (await session.get(Environment, t.id)).code = {"main.tf": "#"}
        await session.commit()
    flags = {r["key"]: r["can_accept"] for r in (await listed(t))["items"]}
    assert flags == {"db": False, "web": True}
    in_code = await decide(t, rows["web"]["id"], "accept")  # no block of web in this code
    assert in_code.status_code == 422 and in_code.json()["detail"]["code"] == "cant_keep"
    async with t.state.sessionmaker() as session:
        (await session.get(Environment, t.id)).drift = None  # applied since: the rows are stale
        await session.commit()
    stale = await decide(t, rows["web"]["id"], "put_back")
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "decided"
    gone = await decide(t, "nope", "accept")
    assert gone.status_code == 404 and gone.json()["detail"]["code"] == "not_found"


@pytest.mark.parametrize("live_size", ["s", "m"])  # the last sync saw nothing, or only the size
async def test_accept_takes_every_change_of_a_resource_once_confirmed(infra, live_size):
    t = await setup(infra, live_size)
    disk = {"name": "os_disk[0].caching", "before": "None", "after": "ReadWrite"}
    await checked(t, [SIZE | {"fields": SIZE["fields"] + [disk]}])
    rows = {r["field"]: r for r in (await listed(t))["items"]}
    first, other = rows["os_disk[0].caching"]["id"], rows["size"]["id"]
    unconfirmed = await decide(t, first, "accept")
    assert unconfirmed.status_code == 409 and unconfirmed.json()["detail"]["code"] == "confirm_all"
    # nothing knows where the disk's cache goes: all or nothing, so nothing is written
    refused = await decide(t, first, "accept", together=[other])
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "cant_keep"
    assert (await listed(t))["total"] == 2
    async with t.state.sessionmaker() as session:
        assert not (await session.get(Environment, t.id)).definitions[0].get("extras")


@pytest.mark.parametrize(
    ("cloud", "key", "kind"),
    [
        ("azure", "web", "azurerm_linux_virtual_machine"),  # its network card is written first
        ("aws", "db", "aws_db_instance"),  # its subnet group is written first
        ("aws", "cluster", "aws_eks_cluster"),  # its role is written first
    ],
)
async def test_extras_go_to_the_resource_that_takes_them(infra, cloud, key, kind):
    t = await setup(infra)
    t.state.codegen = codegen
    async with t.state.sessionmaker() as session:
        environment = await session.get(Environment, t.id)
        environment.definitions = environment.applied = everything(cloud)["definitions"]
        assert main_of(SimpleNamespace(app=infra.app), environment, key).startswith(f"{kind}.")


async def test_accept_writes_a_tag_and_versioning_of_one_bucket_into_the_code(infra):
    t = await setup(infra)
    fields = [
        {"name": "aws_s3_bucket.assets.tags.owner", "before": "ann", "after": None},
        {"name": "aws_s3_bucket.assets.tags_all.owner", "before": "ann", "after": None},
        {"name": "aws_s3_bucket_versioning.assets.versioning_configuration[0].status",
         "before": "Enabled", "after": "Suspended"},
    ]  # fmt: skip
    async with t.state.sessionmaker() as session:
        environment = await session.get(Environment, t.id)
        bucket = vm("assets") | {"type": "bucket", "provider": "aws", "region": "eu-west-1",
                                 "core": {"versioning": False, "public": False}, "extras": {}}  # fmt: skip
        environment.definitions = environment.applied = [bucket]
        await session.commit()
    await checked(t, [{"key": "assets", "type": "bucket", "action": "update", "fields": fields}])
    rows = (await listed(t))["items"]
    assert len(rows) == 2  # tags_all says the same as tags
    t.state.codegen = codegen
    answer = await decide(t, rows[0]["id"], "accept", together=[rows[1]["id"]])
    assert answer.status_code == 200, answer.text
    async with t.state.sessionmaker() as session:
        environment = await session.get(Environment, t.id)
        kept = environment.definitions[0]
        assert kept["core"]["versioning"] is True
        assert kept["extras"]["tags"]["owner"] == "ann"
        assert kept["extras"]["tags"]["managed-by"] == "omnikrux"  # the other tags stay
        written = "".join(codegen.render(render_input(environment, {}, t.state.endpoints)).values())
    assert '"Enabled"' in written and '"ann"' in written
    assert (await listed(t))["total"] == 0


async def test_a_rule_is_saved_on_the_plain_field_and_can_be_removed_and_restored(infra):
    t = await setup(infra)
    tag = {"name": "aws_s3_bucket.assets.tags.owner", "before": "ann", "after": None}
    await checked(t, [{"key": "web", "type": "vm", "action": "update", "fields": [tag]}])
    row = (await listed(t))["items"][0]
    rule = (await decide(t, row["id"], "expect")).json()["rule"]
    assert rule["field"] == "tags.owner"
    api = t.infra.client
    assert (await api.delete(f"/api/infra/drift/expected/{rule['id']}")).status_code == 204
    assert (await listed(t))["total"] == 1  # shown again at once
    drift = (await api.get(f"/api/infra/environments/{t.id}")).json()["drift"]
    assert drift["status"] == "drifted" and len(t.infra.hub.notices) == 1
    body = {k: rule[k] for k in ("provider", "resource_type", "field")}
    assert (await api.post("/api/infra/drift/expected", json=body)).status_code == 200
    assert (await listed(t))["total"] == 0

    await api.delete("/api/infra/drift/expected/builtin1")
    restored = (await api.post("/api/infra/drift/expected/builtin")).json()["items"]
    assert [r["id"] for r in restored] == ["builtin1", "builtin2", "builtin3", "builtin4"]
    rules = (await api.get("/api/infra/drift/expected")).json()["items"]
    assert sorted(r["source"] for r in rules) == ["builtin"] * 4 + ["user"]


async def test_expect_hides_the_change_and_the_environment_is_in_sync(infra):
    t = await setup(infra)
    got = await checked(t, [SIZE])
    assert got["status"] == "drift" and len(infra.hub.notices) == 1
    row = (await listed(t))["items"][0]
    answer = await decide(t, row["id"], "expect")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["hidden"] == 1 and body["decision"]["outcome"] == "expected"
    assert body["rule"]["source"] == "user" and body["rule"]["field"] == "size"
    got = (await t.infra.client.get(f"/api/infra/environments/{t.id}")).json()
    assert got["status"] == "in_sync" and got["drift"]["status"] == "in_sync"
    assert (await listed(t))["total"] == 0
    hidden = await listed(t, "?expected=1")
    assert [r["field"] for r in hidden["items"]] == ["size"] and hidden["expected"] == 1
    history = (await t.infra.client.get(f"/api/infra/environments/{t.id}/history")).json()
    assert history["items"][0]["message"] == "Expected: vm.size, 1 hidden."

    got = await checked(t, [SIZE])  # found again: still expected, no bell, History keeps it
    assert got["status"] == "in_sync" and len(infra.hub.notices) == 1
    history = (await t.infra.client.get(f"/api/infra/environments/{t.id}/history")).json()
    assert history["items"][0]["kind"] == "drift"
    opened = await t.infra.client.get(f"/api/infra/history/{history['items'][0]['id']}")
    assert opened.json()["changes"][0]["key"] == "web"

    rules = (await t.infra.client.get("/api/infra/drift/expected")).json()["items"]
    assert {r["source"] for r in rules} == {"builtin", "user"} and len(rules) == 5
    gone = await t.infra.client.delete(f"/api/infra/drift/expected/{body['rule']['id']}")
    assert gone.status_code == 204
    again = await t.infra.client.delete(f"/api/infra/drift/expected/{body['rule']['id']}")
    assert again.status_code == 404
    got = await checked(t, [SIZE])
    assert got["status"] == "drift" and (await listed(t))["total"] == 1


async def test_a_builtin_rule_keeps_an_autoscaled_count_in_sync(infra):
    t = await setup(infra)
    scaled = {"key": "asg", "type": "aws_autoscaling_group", "action": "update", "note": None,
              "fields": [{"name": "desired_capacity", "before": 4, "after": 2}]}  # fmt: skip
    got = await checked(t, [scaled])
    assert got["status"] == "in_sync" and infra.hub.notices == []
    hidden = (await listed(t, "?expected=1"))["items"]
    assert [(r["provider"], r["field"]) for r in hidden] == [("aws", "desired_capacity")]
    assert hidden[0]["rule"]["source"] == "builtin"


async def test_keep_through_the_old_route_marks_the_rows(infra):
    t = await setup(infra, live_size="m")  # the sync also sees the change
    await checked(t, [SIZE])
    answer = await t.infra.client.post(f"/api/infra/environments/{t.id}/drift/web",
                                       json={"choice": "keep"})  # fmt: skip
    assert answer.status_code == 200, answer.text
    async with t.state.sessionmaker() as session:
        assert list(await session.scalars(select(Drift.outcome))) == ["accepted"]
    assert answer.json()["environment"]["status"] == "in_sync"


@pytest.mark.parametrize("field", ["public_network_access_enabled", "ingress", "min_tls_version"])
def test_security_fields_are_put_back(field):
    from omnikrux.infra.decisions import suggestion_of

    assert suggestion_of(field, False, False) == "put_back"
    assert suggestion_of("tags.team", False, False) == "accept"
    assert suggestion_of("tags.managed-by", False, False) == "put_back"


TAGS = {"name": "tags.team", "before": "ops", "after": "web"}
DB = {"key": "db", "type": "vm", "action": "create", "fields": [], "note": None}


async def decided_while_drifted(t) -> dict:
    """The environment is still drifted, and History's newest line is the decision, not a check
    that found nothing."""
    got = (await t.infra.client.get(f"/api/infra/environments/{t.id}")).json()
    assert got["status"] == "drift" and got["drift"]["status"] == "drifted"
    rows = (await t.infra.client.get(f"/api/infra/environments/{t.id}/history")).json()["items"]
    assert [r["kind"] for r in rows[:2]] == ["decision", "drift"]
    assert rows[1]["changed"] + rows[1]["added"] > 0, "the check's own line is unchanged"
    return rows[0]


@pytest.mark.parametrize("choice", ["accept", "expect"])
async def test_a_decision_with_drift_left_is_its_own_history_line(infra, choice):
    t = await setup(infra)
    await checked(t, [SIZE, DB])
    row = next(r for r in (await listed(t))["items"] if r["field"] == "size")
    answer = await decide(t, row["id"], choice)
    assert answer.status_code == 200, answer.text
    line = await decided_while_drifted(t)
    said = {"accept": "Kept the live value of web.", "expect": "Expected: vm.size, 1 hidden."}
    assert line["message"] == said[choice] and line["changed"] == 0


async def test_keep_through_the_old_route_with_drift_left_is_its_own_history_line(infra):
    t = await setup(infra, live_size="m")
    await checked(t, [SIZE | {"fields": SIZE["fields"] + [TAGS]}, DB])
    answer = await t.infra.client.post(f"/api/infra/environments/{t.id}/drift/web",
                                       json={"choice": "keep"})  # fmt: skip
    assert answer.status_code == 200, answer.text
    line = await decided_while_drifted(t)
    assert line["message"] == "Kept the live value of web."


def test_a_map_whose_keys_are_listed_is_not_a_decision_of_its_own():
    from omnikrux.infra.decisions import found_in

    fields = [{"name": "tags", "before": {}, "after": None},
              {"name": "tags.env", "before": None, "after": "dev"}]  # fmt: skip
    out = found_in([{"key": "b", "type": "bucket", "action": "update", "fields": fields}])
    assert [d["field"] for d in out] == ["tags.env"]


def test_a_half_done_apply_names_what_landed():
    from omnikrux.infra.engine.runs import _done

    lines = [
        "aws_s3_bucket.bad: Creating...",
        "aws_s3_bucket.good: Creation complete after 1s [id=lab-good]",
        "aws_s3_bucket.bad: Creation errored after 0s",
        "aws_db_instance.orders_db: Modifications complete after 2s",
    ]
    assert _done(lines) == ["good", "orders-db"]
