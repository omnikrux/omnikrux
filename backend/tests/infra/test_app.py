"""The Cloud app end to end: sync, overview, search, detail, refresh and failures."""

import asyncio
import time
from dataclasses import replace
from datetime import timedelta

from sqlalchemy import insert
from sqlalchemy.exc import OperationalError

from omnikrux.cloud.http import CloudError
from omnikrux.infra import rules
from omnikrux.infra.models import Resource
from omnikrux.infra.providers.base import Notice
from tests.infra.conftest import NOW, found

TAGGED = [
    found("/vm/web-1", tags={"Service": "Checkout", "env": "prod", "owner": "ana"}),
    found("/vm/web-2", tags={"app": "checkout", "Environment": "dev", "team": "pay"}),
    found("/disk/d1", kind="disk", tags={"service": "search", "stage": "staging"}),
    found("/vm/old", state="stopped", tags={"service": "search", "env": "staging"}),
    found("/bucket/logs", kind="bucket", ips=["10.0.0.4"]),
    found("/misc/thing", kind=None),
]


async def test_no_logins_shows_the_empty_state(infra):
    infra.hub.accounts = []
    body = (await infra.client.get("/api/infra/overview")).json()
    assert body["has_logins"] is False and body["accounts"] == []


async def test_a_sync_fills_the_overview(infra):
    infra.readers["azure"].resources = TAGGED
    await infra.synced()
    body = (await infra.client.get("/api/infra/overview")).json()
    account = body["accounts"][0]
    assert account["state"] == "ok" and account["current"] and account["resources"] == 6
    assert body["totals"]["resources"] == 6 and body["totals"]["services"] == 2
    grid = body["grid"]
    assert grid["environments"] == ["dev", "staging", "prod"]
    assert grid["protected"] == ["prod"]
    checkout = next(s for s in grid["services"] if s["name"] == "checkout")
    assert checkout["cells"]["prod"] == {
        "resources": 1, "providers": ["azure"], "current": True, "regions": [["westeurope", 1]],
    }  # fmt: skip
    assert body["not_grouped"] == {"resources": 2, "providers": 1}
    looks = {n["code"]: n["count"] for n in body["needs_look"]}
    assert looks == {"waste": 1, "no_owner": 3}
    assert body["changes"] == []  # the first sync records no changes


async def test_search_by_field_tag_and_word(infra):
    infra.readers["azure"].resources = TAGGED
    await infra.synced()

    async def names(**params):
        body = (await infra.client.get("/api/infra/search", params=params)).json()
        return [r["name"] for g in body["groups"] for r in g["resources"]], body

    assert (await names(q="service:checkout env:prod"))[0] == ["web-1"]
    assert (await names(q="environment=dev"))[0] == ["web-2"]
    assert (await names(q="10.0.0"))[0] == ["logs"]
    assert (await names(q="cloud:azure type:disk"))[0] == ["d1"]
    assert (await names(q='service:"none" type:bucket'))[0] == ["logs"]
    assert (await names(q="service:none env:none"))[0] == ["logs", "thing"]
    assert (await names(q="service:checkout env:none"))[0] == []
    assert (await names(look="stopped_vms"))[0] == ["old"]
    _, body = await names()
    assert body["total"] == 6 and body["groups"][-1]["service"] is None
    assert [g["service"] for g in body["groups"]] == ["checkout", "search", None]
    assert (await names(q='"unclosed'))[1]["total"] == 0


async def test_unknown_look_and_resource_are_refused(infra):
    answer = await infra.client.get("/api/infra/search", params={"look": "nope"})
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "unknown_look"
    answer = await infra.client.get("/api/infra/resources/missing")
    assert answer.status_code == 404 and answer.json()["detail"]["code"] == "not_found"
    answer = await infra.client.post("/api/infra/refresh", json={"account_id": "gone"})
    assert answer.status_code == 404 and answer.json()["detail"]["code"] == "unknown_account"


async def test_refresh_never_starts_twice(infra):
    reader = infra.readers["azure"]
    reader.gate = asyncio.Event()
    first = (await infra.client.post("/api/infra/refresh", json={})).json()
    second = (await infra.client.post("/api/infra/refresh", json={})).json()
    assert first == {"started": ["az1"], "running": []}
    assert second == {"started": [], "running": ["az1"]}
    account = (await infra.client.get("/api/infra/overview")).json()["accounts"][0]
    assert account["state"] == "syncing" and account["phase"] == "Reading resources"
    reader.gate.set()
    await infra.settle()
    assert reader.collects == 1


async def test_a_failing_account_keeps_its_copy_marked_not_current(infra):
    reader = infra.readers["azure"]
    reader.resources = TAGGED
    await infra.synced()
    reader.fail = CloudError("Access denied.", status=403)
    await infra.synced("az1")
    body = (await infra.client.get("/api/infra/overview")).json()
    account = body["accounts"][0]
    assert account["state"] == "failed" and not account["current"]
    assert account["error"]["code"] == "no_permission" and "Reader" in account["error"]["fix"]
    assert account["updated_at"] is not None and account["resources"] == 6
    assert {"code": "accounts_failing", "count": 1} in [
        {k: n[k] for k in ("code", "count")} for n in body["needs_look"]
    ]
    found_ = (await infra.client.get("/api/infra/search")).json()
    assert found_["total"] == 6 and found_["stale_accounts"] == [{"id": "az1", "name": "Contoso"}]
    assert all(not r["current"] for g in found_["groups"] for r in g["resources"])
    failing = await infra.client.get("/api/infra/search", params={"look": "accounts_failing"})
    assert failing.json()["total"] == 6


async def test_an_expired_login_says_sign_in_again(infra):
    infra.hub.refused.add("az1")
    await infra.synced()
    account = (await infra.client.get("/api/infra/overview")).json()["accounts"][0]
    assert account["state"] == "failed" and account["error"]["code"] == "expired_login"
    assert "Settings" in account["error"]["fix"]


def test_a_cloud_that_does_not_answer_is_not_an_expired_login():
    from omnikrux.cloud import messages
    from omnikrux.cloud.http import CloudError
    from omnikrux.infra.sync import SIGN_IN, failure

    for said in (messages.unreachable("AWS", "start a short AWS session", "refused"),
                 messages.timeout("AWS", "start a short AWS session")):  # fmt: skip
        got = failure(CloudError(said, code="cloud_login"), "aws")
        assert got["code"] == "unreachable" and got["fix"] == "Check the network, then Refresh."
        assert not got["message"].endswith("Check the network, then try again.")
    assert failure(CloudError("The login expired.", status=401), "aws")["fix"] == SIGN_IN


async def test_an_old_copy_is_not_current(infra):
    infra.readers["azure"].resources = TAGGED[:1]
    await infra.synced()
    infra.app.state.clock = lambda: NOW + timedelta(hours=1)
    account = (await infra.client.get("/api/infra/overview")).json()["accounts"][0]
    assert account["state"] == "ok" and account["current"] is False


async def test_changes_between_syncs(infra):
    reader = infra.readers["azure"]
    reader.resources = TAGGED[:2]
    await infra.synced()
    reader.resources = [found("/vm/web-1", state="stopped"), found("/vm/new")]
    await infra.synced()
    changes = (await infra.client.get("/api/infra/overview")).json()["changes"]
    seen = {(c["change"], c["name"], c["before"], c["after"]) for c in changes}
    assert seen == {
        ("state", "web-1", "running", "stopped"),
        ("appeared", "new", None, "running"),
        ("disappeared", "web-2", "running", None),
    }


async def test_search_off_is_a_notice_not_attention(infra):
    reader = infra.readers["azure"]
    reader.resources = TAGGED[:1]
    original = reader.collect

    async def collect(ctx):
        collected = await original(ctx)
        collected.notices = [Notice("search_off", "Resource Graph is off.", "https://portal")]
        return collected

    reader.collect = collect
    await infra.synced()
    body = (await infra.client.get("/api/infra/overview")).json()
    assert body["accounts"][0]["notices"][0]["code"] == "search_off"
    assert "search_off" not in {n["code"] for n in body["needs_look"]}
    off = await infra.client.get("/api/infra/search", params={"look": "search_off"})
    assert off.json()["total"] == 1


async def test_detail_is_read_live_and_falls_back_to_the_cache(infra):
    reader = infra.readers["azure"]
    reader.resources = [found("/bucket/logs", kind="bucket", tags={"owner": "x"})]
    await infra.synced()
    rid = rules.resource_id("az1", "/bucket/logs")
    first = (await infra.client.get(f"/api/infra/resources/{rid}")).json()
    assert first["detail"] is None and first["resource"]["native_id"] == "/bucket/logs"
    live = (await infra.client.get(f"/api/infra/resources/{rid}/detail")).json()
    assert live["fields"] == [{"label": "Size", "value": "Standard_B2s"}] and live["error"] is None
    looks = (await infra.client.get("/api/infra/search", params={"look": "public_buckets"})).json()
    assert looks["total"] == 1  # the detail's facts are written back
    reader.detail_answer = CloudError("Throttled.", status=429)
    cached = (await infra.client.get(f"/api/infra/resources/{rid}/detail")).json()
    assert cached["fields"] == live["fields"] and cached["error"]["code"] == "throttled"
    # a later sync keeps what the detail learnt
    await infra.synced()
    looks = (await infra.client.get("/api/infra/search", params={"look": "public_buckets"})).json()
    assert looks["total"] == 1


async def test_a_removed_login_is_forgotten(infra):
    infra.readers["azure"].resources = TAGGED
    await infra.synced()
    infra.hub.accounts = []
    await infra.app.state.syncer.forget_unlisted(set())
    infra.hub.accounts = [{"id": "az1", "provider": "azure", "name": "Contoso", "scope": "t"}]
    body = (await infra.client.get("/api/infra/search")).json()
    assert body["total"] == 0


async def test_cross_origin_reads_are_refused(infra):
    answer = await infra.client.get(
        "/api/infra/overview", headers={"Origin": "https://evil.example"}
    )
    assert answer.status_code == 403 and answer.json()["detail"]["code"] == "cross_origin"


async def test_twenty_thousand_resources_search_under_a_second(infra):
    infra.readers["azure"].resources = TAGGED[:1]
    await infra.synced()
    rows = []
    for n in range(20_000):
        tags = {"service": f"svc-{n % 40}", "env": ("dev", "prod")[n % 2], "owner": "ops"}
        name = f"vm-{n:05d}"
        rows.append({
            "id": f"r{n}", "account_id": "az1", "provider": "azure", "native_id": f"/vm/{name}",
            "name": name, "type": "type.vm", "kind": "vm", "scope": "sub-1",
            "region": "westeurope", "state": "running", "tags": tags, "ips": [], "facts": {},
            "created_at": None, "first_seen": NOW, "last_seen": NOW, "service": tags["service"],
            "environment": tags["env"], "team": None, "looks": " ",
            "search_text": rules.search_text([name, "westeurope"], tags, []),
            "tags_text": rules.tags_text(tags),
        })  # fmt: skip
    async with infra.app.state.sessionmaker() as session:
        await session.execute(insert(Resource), rows)
        await session.commit()
    for q in ("vm-1999", "env=prod service:svc-7", "region:west"):
        started = time.perf_counter()
        answer = await infra.client.get("/api/infra/search", params={"q": q})
        assert answer.status_code == 200
        assert time.perf_counter() - started < 1.0, q
    started = time.perf_counter()
    assert (await infra.client.get("/api/infra/overview")).status_code == 200
    assert time.perf_counter() - started < 1.0


async def test_attention_ranks_by_risk_and_names_the_worst(infra):
    def cert(name, days):
        expires = (NOW + timedelta(days=days)).isoformat()
        return found(f"/cert/{name}", kind="certificate", facts={"expires": expires},
                     tags={"owner": "x"})  # fmt: skip

    infra.readers["azure"].resources = [
        cert("later.example", 20),
        cert("soon.example", 4),
        found("/bucket/a-dev", kind="bucket", facts={"public": True}, tags={"env": "dev"}),
        found("/bucket/z-prod", kind="bucket", facts={"public": True}, tags={"env": "prod-euw"}),
        replace(
            found("/disk/leftover", kind="disk", state="available", tags={"owner": "unknown"}),
            type="ec2:volume",
        ),
    ]
    await infra.synced()
    body = (await infra.client.get("/api/infra/overview")).json()
    rows = [(n["code"], n["count"], n["worst"]) for n in body["needs_look"]]
    assert rows == [
        ("public_buckets", 2, "z-prod"),
        ("certs_expiring", 2, "soon.example"),
        ("waste", 1, "leftover"),
        ("no_owner", 3, "z-prod"),
    ]
    waste = await infra.client.get("/api/infra/search", params={"look": "waste"})
    assert [r["name"] for g in waste.json()["groups"] for r in g["resources"]] == ["leftover"]
    certs = await infra.client.get("/api/infra/search", params={"q": "soon"})
    assert certs.json()["groups"][0]["resources"][0]["expires"].startswith("20")


def test_placeholder_tags_protected_names_and_unattached_disks():
    tags = {"service": "TBD", "app": "shop", "owner": "N/A"}
    assert rules.tag(tags, rules.SERVICE_TAGS) == "shop"
    assert rules.tag(tags, rules.OWNER_TAGS) is None
    assert [rules.protected(n) for n in ("prod", "Prod-euw", "production-us", "product", "preprod")] == [
        True, True, True, False, False,
    ]  # fmt: skip
    assert rules.env_order({"prod-euw", "dev", "qa", "prod"}) == ["dev", "qa", "prod", "prod-euw"]
    free = rules.looks("disk", "available", {"owner": "x"}, {}, NOW, "ec2:volume")
    assert free == " unattached_disks "
    assert rules.looks("disk", "available", {"owner": "x"}, {}, NOW, "Volume") == " "


async def test_a_scan_that_cannot_be_saved_says_so(infra, monkeypatch):
    async def full(*_):
        raise OperationalError("insert", {}, Exception("database or disk is full"))

    monkeypatch.setattr(infra.app.state.syncer, "_store", full)
    await infra.synced("az1")
    account = (await infra.client.get("/api/infra/overview")).json()["accounts"][0]
    assert account["state"] == "failed" and account["error"]["code"] == "not_saved"
