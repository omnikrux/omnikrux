"""The process through the API: scan, issues, tasks, attestations, the risk register, the daily
re-scan, and an audit record for each change."""

import asyncio
import copy
from datetime import UTC, date, datetime, timedelta

import pytest

from omnikrux.compliance import scan
from tests.compliance.test_checks import FRESH

OUTAGE = (503, {"code": "down"})


def today() -> date:
    return datetime.now(UTC).date()  # the server's day, not this machine's


def facts_are(comp, facts):
    """What the fake hub answers GET /internal/compliance with: facts, or an outage."""
    comp.hub.facts, comp.hub.facts_refused = (
        (copy.deepcopy(facts), None) if isinstance(facts, dict) else (None, OUTAGE)
    )


def issue(view: dict, check: str, target=None) -> dict:
    return next(i for i in view["issues"] if i["check"] == check and i["target"] == target)


async def test_nothing_is_scanned_until_an_admin_runs_the_process(comp, app_for):
    view = (await (await app_for("viewer")).get("/api/compliance/process")).json()
    assert view["scan"] is None and view["issues"] == [] and view["on"] is None
    refused = await (await app_for("operator")).post("/api/compliance/scans")
    assert refused.status_code == 403
    assert comp.hub.audit == []


async def test_without_the_hubs_facts_the_scan_says_so(comp, app_for):
    comp.hub.clusters = [{"id": "c1", "name": "prod"}]
    view = (await (await app_for()).post("/api/compliance/scans")).json()
    hub = issue(view, "HUB")
    assert hub["status"] == "unread" and "does not share" in hub["found"]
    assert issue(view, "K0", "c1")["severity"] == "warning"
    assert view["scan"]["unread"] and view["open_blockers"] == 2  # the facts and H19
    record = comp.hub.audit[-1]
    assert (record["action"], record["app"], record["actor"]) == (
        "compliance_scan",
        "compliance",
        "u-ada",
    )
    assert comp.hub.finished[-1]["outcome"] == "succeeded"


async def test_a_scan_is_kept_as_dated_evidence(comp, app_for):
    facts_are(comp, FRESH)
    client = await app_for()
    view = (await client.post("/api/compliance/scans")).json()
    assert view["open_blockers"] == 6  # H1, H8, H11, H12, H13, H19
    # A1, A2: nobody holds a grant, so no leaver and nothing to review; C1: no cluster or cloud app
    passed = {"H4", "H7", "H9", "H15", "H16", "A1", "A2", "C1"}
    assert {p["check"] for p in view["passed"]} == passed
    kept = (
        await (await app_for("auditor")).get(f"/api/compliance/scans/{view['scan']['id']}")
    ).json()
    assert kept["facts"].pop("access_area")["leavers"] == []
    assert kept["facts"].pop("changes") == {
        "window": None,
        "changes": None,
        "kubernetes": None,
        "cloud": None,
    }  # no audit period open, no cluster or cloud app
    assert kept["facts"].pop("alerting")["monitoring"] is None  # neither app installed
    assert kept["facts"].pop("secops") is None  # Security is not installed
    assert kept["facts"] == FRESH | {"security": {"clusters": {}, "cloud": None}}
    assert (
        len(kept["results"]) == 34
    )  # with C1 to C4 (G6b), the alerting checks (none for M1 without a cluster) and the six SEC checks
    assert kept["finished_at"]
    assert (await client.get("/api/compliance/scans/nope")).status_code == 404


async def test_no_audit_no_scan(comp, app_for):
    comp.hub.audit_down = True
    answer = await (await app_for()).post("/api/compliance/scans")
    assert answer.status_code == 503
    assert answer.json()["detail"]["code"] == "audit_unavailable"
    comp.hub.audit_down = False
    assert (await (await app_for()).get("/api/compliance/process")).json()["scan"] is None


async def test_a_task_closes_when_its_check_passes(comp, app_for):
    facts_are(comp, FRESH)
    admin, operator = await app_for(), await app_for("operator")
    await admin.post("/api/compliance/scans")
    due = (today() + timedelta(days=7)).isoformat()
    made = await operator.post(
        "/api/compliance/tasks", json={"check": "H12", "owner_id": "u-bob", "due": due}
    )
    assert made.status_code == 200, made.text
    assert comp.hub.audit[-1]["action"] == "compliance_task_add"
    again = await operator.post("/api/compliance/tasks", json={"check": "H12"})
    assert again.status_code == 409
    view = (await admin.get("/api/compliance/process")).json()
    assert issue(view, "H12")["task"]["owner"] == "Bob Builder"
    # not attestable: OmniKrux checks it itself
    refused = await admin.post(
        f"/api/compliance/tasks/{made.json()['id']}/attest", json={"note": "done"}
    )
    assert refused.status_code == 409

    fixed = copy.deepcopy(FRESH)
    for item in fixed["checks"]:
        if item["id"] == "key_source":
            item["value"] = "environment"
    facts_are(comp, fixed)
    view = (await admin.post("/api/compliance/scans")).json()
    task = next(t for t in view["tasks"] if t["id"] == made.json()["id"])
    assert task["done_at"] and task["done_by"].startswith("the scan ")
    assert "H12" in {p["check"] for p in view["passed"]}


async def test_a_task_is_only_for_an_issue_of_the_latest_scan(comp, app_for):
    facts_are(comp, FRESH)
    operator = await app_for("operator")
    assert (await operator.post("/api/compliance/tasks", json={"check": "H1"})).status_code == 404
    await (await app_for()).post("/api/compliance/scans")
    assert (await operator.post("/api/compliance/tasks", json={"check": "H9"})).status_code == 404
    past = (today() - timedelta(days=2)).isoformat()
    answer = await operator.post("/api/compliance/tasks", json={"check": "H1", "due": past})
    assert answer.status_code == 422


async def test_an_attestation_passes_its_check_at_the_next_scan(comp, app_for):
    facts_are(comp, FRESH)
    admin, operator = await app_for(), await app_for("operator")
    await admin.post("/api/compliance/scans")
    task = (await operator.post("/api/compliance/tasks", json={"check": "H19"})).json()
    refused = await operator.post(f"/api/compliance/tasks/{task['id']}/attest", json={"note": "x"})
    assert refused.status_code == 403  # an attestation passes a blocker: Admin, as for a risk
    blank = await admin.post(f"/api/compliance/tasks/{task['id']}/attest", json={"note": "  "})
    assert blank.status_code == 422
    done = await admin.post(
        f"/api/compliance/tasks/{task['id']}/attest",
        json={"note": "Okta asks every person for a key."},
    )
    assert done.status_code == 200 and done.json()["note"].startswith("Okta")
    assert comp.hub.audit[-1]["action"] == "compliance_attest"
    view = (await admin.post("/api/compliance/scans")).json()
    assert "H19" in {p["check"] for p in view["passed"]}
    assert view["open_blockers"] == 5


async def test_an_accepted_risk_leaves_the_open_blockers_until_it_ends(comp, app_for):
    facts_are(comp, FRESH)
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    expires = (today() + timedelta(days=90)).isoformat()
    body = {
        "check": "H13",
        "reason": "Backups start with B1.",
        "owner_id": "u-bob",
        "expires": expires,
    }
    assert (
        await (await app_for("operator")).post("/api/compliance/risks", json=body)
    ).status_code == 403
    for bad in ({"reason": " "}, {"owner_id": ""}, {"expires": today().isoformat()},
                {"expires": (today() + timedelta(days=400)).isoformat()}):  # fmt: skip
        assert (await admin.post("/api/compliance/risks", json=body | bad)).status_code == 422, bad
    risk = await admin.post("/api/compliance/risks", json=body)
    assert risk.status_code == 200, risk.text
    record = comp.hub.audit[-1]
    assert record["action"] == "compliance_exception_add"
    assert record["details"]["reason"] == "Backups start with B1."
    assert (await admin.post("/api/compliance/risks", json=body)).status_code == 409
    view = (await admin.get("/api/compliance/process")).json()
    assert view["open_blockers"] == 5
    assert issue(view, "H13")["risk"]["owner"] == "Bob Builder"
    assert view["risks"][0]["active"] is True

    ended = await admin.post(f"/api/compliance/risks/{risk.json()['id']}/end")
    assert ended.status_code == 200 and ended.json()["active"] is False
    assert comp.hub.audit[-1]["action"] == "compliance_exception_end"
    view = (await admin.get("/api/compliance/process")).json()
    assert view["open_blockers"] == 6
    assert (await admin.post(f"/api/compliance/risks/{risk.json()['id']}/end")).status_code == 404


async def test_a_new_blocker_while_on_raises_a_notice_and_a_task(comp, app_for):
    on = copy.deepcopy(FRESH)
    on["on"] = True
    facts_are(comp, on)
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    assert comp.hub.notices == []  # the first scan finds what is there; nothing is new

    broken = copy.deepcopy(on)
    for item in broken["checks"]:
        if item["id"] == "chain":
            item["value"] = "broken at record 9"
    facts_are(comp, broken)
    await scan.run(comp.app.state, scan.DAILY)
    assert len(comp.hub.notices) == 1
    assert comp.hub.notices[0]["link"] == "/#/compliance"
    assert comp.hub.audit[-1]["actor"] == scan.DAILY
    view = (await admin.get("/api/compliance/process")).json()
    assert issue(view, "H9")["task"]["created_by"] == scan.DAILY

    await scan.run(comp.app.state, scan.DAILY)  # still broken: not new, no second notice
    assert len(comp.hub.notices) == 1


async def test_while_off_a_new_blocker_raises_nothing(comp, app_for):
    facts_are(comp, FRESH)
    await (await app_for()).post("/api/compliance/scans")
    facts_are(comp, OUTAGE)
    await scan.run(comp.app.state, scan.DAILY)
    assert comp.hub.notices == []


async def test_the_daily_scan_waits_for_the_first_and_a_day(comp, app_for):
    state = comp.app.state
    assert await scan.due(state) is False  # never run: an Admin starts the process
    await (await app_for()).post("/api/compliance/scans")
    assert await scan.due(state) is False
    later = datetime.now(UTC) + timedelta(days=1, minutes=1)
    state.clock = lambda: later
    assert await scan.due(state) is True


async def test_the_daily_scan_lets_the_other_apps_start_first(monkeypatch):
    seen = []

    async def sleep(seconds):
        seen.append(seconds)
        if len(seen) > 1:
            raise asyncio.CancelledError  # one look is enough

    async def due(state):
        return True

    async def run(state, actor):
        seen.append(actor)

    monkeypatch.setattr(scan.asyncio, "sleep", sleep)
    monkeypatch.setattr(scan, "due", due)
    monkeypatch.setattr(scan, "run", run)
    with pytest.raises(asyncio.CancelledError):
        await scan.daily(None)
    assert seen == [scan.AFTER_START_SECONDS, scan.DAILY, scan.LOOK_EVERY_SECONDS]


async def test_an_outage_between_two_scans_raises_no_old_blocker_as_new(comp, app_for):
    on = copy.deepcopy(FRESH)
    on["on"] = True
    facts_are(comp, on)
    await (await app_for()).post("/api/compliance/scans")
    facts_are(comp, OUTAGE)
    await scan.run(comp.app.state, scan.DAILY)  # unread: no notice, no task for the facts
    facts_are(comp, on)
    await scan.run(comp.app.state, scan.DAILY)  # read again: the same blockers, nothing new
    assert comp.hub.notices == []
    view = (await (await app_for()).get("/api/compliance/process")).json()
    assert [i for i in view["issues"] if i["task"]] == []


async def test_each_role_may_do_only_its_part(comp, app_for):
    facts_are(comp, FRESH)
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    task = (await admin.post("/api/compliance/tasks", json={"check": "H19"})).json()
    risk = {
        "check": "H8",
        "reason": "r",
        "owner_id": "u-bob",
        "expires": (today() + timedelta(days=30)).isoformat(),
    }
    writes = [
        ("/api/compliance/scans", None, "admin"),
        ("/api/compliance/tasks", {"check": "H1"}, "operator"),
        (f"/api/compliance/tasks/{task['id']}/attest", {"note": "n"}, "admin"),
        ("/api/compliance/risks", risk, "admin"),
        ("/api/compliance/risks/nope/end", None, "admin"),
        ("/api/compliance/on", None, "admin"),
    ]
    order = ["viewer", "auditor", "operator", "admin"]
    for role in ("viewer", "auditor", "operator"):
        client = await app_for(role)
        assert (await client.get("/api/compliance/process")).status_code == 200, role
        for path, body, needs in writes:
            allowed = order.index(role) >= order.index(needs) and role != "auditor"
            answer = await client.post(path, json=body)
            assert (answer.status_code != 403) == allowed, (role, path, answer.status_code)


async def test_no_audit_no_change_for_every_write(comp, app_for):
    facts_are(comp, FRESH)
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    task = (await admin.post("/api/compliance/tasks", json={"check": "H19"})).json()
    comp.hub.audit_down = True
    expires = (today() + timedelta(days=30)).isoformat()
    for path, body in [
        ("/api/compliance/scans", None),
        ("/api/compliance/tasks", {"check": "H1"}),
        (f"/api/compliance/tasks/{task['id']}/attest", {"note": "n"}),
        (
            "/api/compliance/risks",
            {"check": "H8", "reason": "r", "owner_id": "u-bob", "expires": expires},
        ),
        ("/api/compliance/on", None),
    ]:
        assert (await admin.post(path, json=body)).status_code == 503, path
    comp.hub.audit_down = False
    view = (await admin.get("/api/compliance/process")).json()
    assert len(view["scans"]) == 1 and len(view["tasks"]) == 1 and view["risks"] == []
    assert view["tasks"][0]["done_at"] is None


async def test_every_scan_reads_the_whole_install_as_the_daily_scan_does(comp, app_for):
    # A person's read would leave out mail accounts they can't use, so a plain one could pass.
    facts_are(comp, FRESH)
    await (await app_for()).post("/api/compliance/scans")
    await scan.run(comp.app.state, scan.DAILY)
    assert comp.hub.fact_reads == [False, False]


async def test_a_refused_read_says_why(comp, app_for):
    message = "Reading compliance facts takes Viewer on OmniKrux."
    comp.hub.facts_refused = (403, {"code": "forbidden", "message": message})
    view = (await (await app_for()).post("/api/compliance/scans")).json()
    assert issue(view, "HUB")["found"] == message
    facts_are(comp, OUTAGE)
    view = (await (await app_for()).post("/api/compliance/scans")).json()
    assert issue(view, "HUB")["found"] == "The hub answered HTTP 503."


READY = copy.deepcopy(FRESH)  # every blocker fixed but H19, which a person attests
for _part, _key, _value in [
    ("checks", "sso", True),
    ("checks", "key_source", "environment"),
    ("checks", "public_address", "https://omnikrux.example"),
    ("checks", "backup_recent", True),
    ("checks", "restore_test_recent", True),
    ("settings", "audit_retention", 400),
]:
    next(i for i in READY[_part] if i["id"] == _key)["value"] = _value


async def ready(comp, admin):
    facts_are(comp, READY)
    await admin.post("/api/compliance/scans")
    task = (await admin.post("/api/compliance/tasks", json={"check": "H19"})).json()
    await admin.post(f"/api/compliance/tasks/{task['id']}/attest", json={"note": "Okta asks."})


async def test_turning_on_is_refused_while_a_blocker_is_open(comp, app_for):
    facts_are(comp, FRESH)
    answer = await (await app_for()).post("/api/compliance/on")
    assert answer.status_code == 409
    assert answer.json()["detail"]["code"] == "open_blockers"
    assert comp.hub.turned_on == []


async def test_turning_on_scans_first_then_asks_the_hub_for_the_person(comp, app_for):
    admin = await app_for()
    await ready(comp, admin)
    answer = await admin.post("/api/compliance/on")
    assert answer.status_code == 200, answer.text
    (call,) = comp.hub.turned_on
    assert call["person"] is True and call["body"]["open_blockers"] == 0  # the hub checks Admin
    kept = [s["id"] for s in answer.json()["scans"]]
    assert call["body"]["scan_id"] == kept[1]  # the scan it turned on with, then the one after
    view = answer.json()
    assert view["on"] is True and view["open_blockers"] == 0


async def test_an_accepted_risk_lets_compliance_mode_turn_on(comp, app_for):
    admin = await app_for()
    await ready(comp, admin)
    facts_are(comp, with_ready("checks", "sso", False))
    await admin.post("/api/compliance/scans")
    expires = (today() + timedelta(days=30)).isoformat()
    risk = {"check": "H1", "reason": "SSO next quarter", "owner_id": "u-bob", "expires": expires}
    assert (await admin.post("/api/compliance/risks", json=risk)).status_code == 200
    assert (await admin.post("/api/compliance/on")).status_code == 200


def with_ready(part: str, key: str, value) -> dict:
    facts = copy.deepcopy(READY)
    next(i for i in facts[part] if i["id"] == key)["value"] = value
    return facts


async def test_the_hubs_refusal_to_turn_on_is_passed_on(comp, app_for):
    admin = await app_for()
    await ready(comp, admin)
    message = "Compliance mode needs HTTPS: save an https:// public address in Settings."
    comp.hub.on_refused = (409, {"code": "https_needed", "message": message})
    answer = await admin.post("/api/compliance/on")
    assert answer.status_code == 409
    assert answer.json()["detail"] == {"code": "https_needed", "message": message}


async def test_unread_facts_take_no_task_or_risk_and_never_turn_on(comp, app_for):
    admin = await app_for()
    await ready(comp, admin)
    facts_are(comp, OUTAGE)
    await admin.post("/api/compliance/scans")
    expires = (today() + timedelta(days=30)).isoformat()
    risk = {"check": "HUB", "reason": "r", "owner_id": "u-bob", "expires": expires}
    assert (await admin.post("/api/compliance/risks", json=risk)).status_code == 409
    assert (await admin.post("/api/compliance/tasks", json={"check": "HUB"})).status_code == 409
    answer = await admin.post("/api/compliance/on")
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "facts_unread"
    assert comp.hub.turned_on == []


async def test_a_risk_that_ends_while_on_raises_its_blocker_as_new(comp, app_for):
    admin = await app_for()
    await ready(comp, admin)
    facts_are(comp, with_ready("checks", "sso", False))
    await admin.post("/api/compliance/scans")
    expires = (today() + timedelta(days=30)).isoformat()
    body = {"check": "H1", "reason": "SSO next quarter", "owner_id": "u-bob", "expires": expires}
    risk = (await admin.post("/api/compliance/risks", json=body)).json()
    assert (await admin.post("/api/compliance/on")).status_code == 200
    assert comp.hub.notices == []
    await admin.post(f"/api/compliance/risks/{risk['id']}/end")
    await scan.run(comp.app.state, scan.DAILY)
    assert len(comp.hub.notices) == 1
    view = (await admin.get("/api/compliance/process")).json()
    assert issue(view, "H1")["task"]["created_by"] == scan.DAILY


async def test_on_stays_on_screen_when_the_scan_after_it_is_not_kept(comp, app_for):
    admin = await app_for()
    await ready(comp, admin)
    real = comp.app.state.audit.begin_app
    calls = 0

    async def second_fails(entry):
        nonlocal calls
        calls += 1
        if calls == 2:
            from omnikrux.audit.store import AuditUnavailable

            raise AuditUnavailable("full")
        return await real(entry)

    comp.app.state.audit.begin_app = second_fails
    answer = await admin.post("/api/compliance/on")
    assert answer.status_code == 503 and "is on" in answer.json()["detail"]["message"]
    comp.app.state.audit.begin_app = real
    assert (await admin.get("/api/compliance/process")).json()["on"] is True


async def test_a_hub_failure_reaches_the_browser_as_bad_gateway(comp, app_for):
    admin = await app_for()
    await ready(comp, admin)
    for status in (401, 500):
        comp.hub.on_refused = (status, {"code": "x"})
        answer = await admin.post("/api/compliance/on")
        assert answer.status_code == 502, status


async def test_a_running_scan_says_what_it_is_reading_and_clears_after(comp, app_for):
    admin = await app_for()
    assert (await admin.get("/api/compliance/scans/running")).json() is None
    seen = []
    real = scan.security.read

    async def peek(state, clusters):
        seen.append((await admin.get("/api/compliance/scans/running")).json())
        return await real(state, clusters)

    scan.security.read = peek
    try:
        assert (await admin.post("/api/compliance/scans")).status_code == 200
    finally:
        scan.security.read = real
    mid = seen[0]
    assert mid["total"] == 8 and mid["done"] >= 2  # the hub facts and the clusters are read first
    assert "Security settings" in mid["reading"]
    assert (await admin.get("/api/compliance/scans/running")).json() is None


async def test_a_task_about_a_removed_cluster_is_closed_by_the_next_scan(comp, app_for):
    from sqlalchemy import select

    from omnikrux.compliance.models import Task

    facts_are(comp, FRESH)
    comp.hub.clusters = [{"id": "c1", "name": "prod"}]
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    async with comp.app.state.sessionmaker() as session:
        session.add(Task(id="t-gone", check_id="K2", target="c1", title="Fix", created_by="x"))
        session.add(Task(id="t-kept", check_id="K2", target="c9", title="Fix", created_by="x"))
        await session.commit()

    async def state_of(id: str):
        async with comp.app.state.sessionmaker() as session:
            return (await session.scalar(select(Task).where(Task.id == id))).done_by

    comp.hub.clusters = [{"id": "c9", "name": "other"}]  # c1 was removed from OmniKrux
    await admin.post("/api/compliance/scans")
    assert "target was removed" in await state_of("t-gone")
    assert "target was removed" not in (await state_of("t-kept") or "")


async def test_with_no_cluster_the_old_no_cluster_finding_closes_and_none_is_raised(comp, app_for):
    from sqlalchemy import select

    from omnikrux.compliance.models import Task

    facts_are(comp, FRESH)
    comp.hub.clusters = []
    admin = await app_for()
    async with comp.app.state.sessionmaker() as session:
        session.add(Task(id="t-old", check_id="M1", target=None, title="Connect", created_by="x"))
        await session.commit()
    view = (await admin.post("/api/compliance/scans")).json()
    assert not [i for i in view["issues"] if i["check"] == "M1"]
    async with comp.app.state.sessionmaker() as session:
        done = (await session.scalar(select(Task).where(Task.id == "t-old"))).done_by
    assert "no cluster to check" in done
