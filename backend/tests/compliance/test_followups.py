"""Company policies, evidence delete and reminders."""

from datetime import UTC, datetime, timedelta

from omnikrux.compliance import reminders
from tests.compliance.test_isms import PERIOD, facts, upload

API = "/api/compliance"
NOW = datetime(2026, 12, 14, 12, tzinfo=UTC)
OWN = {"title": "Clean desk", "draft": "Lock the screen.", "controls": ["ACC-1"]}


def clock(comp, moment=NOW):
    comp.app.state.clock = lambda: moment


async def test_a_company_policy_is_versioned_approved_and_accepted(comp, app_for):
    facts(comp)
    admin, operator = await app_for("admin"), await app_for("operator")
    member = await app_for("member")
    assert (await operator.post(f"{API}/policies", json=OWN)).status_code == 403
    for bad in ({"controls": []}, {"controls": ["NOPE"]}, {"title": " "}):
        assert (await admin.post(f"{API}/policies", json=OWN | bad)).status_code == 422
    made = (await admin.post(f"{API}/policies", json=OWN)).json()
    assert made["custom"] and made["version"] == 0 and made["controls"] == ["ACC-1"]
    one = f"{API}/policies/{made['id']}"
    assert (await admin.post(f"{one}/publish")).json()["version"] == 1
    mine = (await member.get(f"{API}/me")).json()["policies"]
    assert [p["id"] for p in mine] == [made["id"]] and not mine[0]["accepted"]
    accept = {"item": made["id"], "version": 1}
    assert (await member.post(f"{API}/me/accept", json=accept)).status_code == 204
    assert (await operator.put(one, json={"draft": "Lock it."})).status_code == 200
    assert (await operator.put(one, json={"draft": "x", "title": "Other"})).status_code == 403
    assert (await admin.post(f"{one}/publish")).json()["version"] == 2
    assert not (await member.get(f"{API}/me")).json()["policies"][0]["accepted"]
    library = {"draft": "x", "title": "Renamed"}
    assert (await admin.put(f"{API}/policies/access-control", json=library)).status_code == 422
    saved = [a for a in comp.hub.audit if a["action"] == "compliance_policy_save"]
    assert saved[0]["details"]["controls"] == ["ACC-1"]


async def test_evidence_stays_while_retention_or_an_open_period_covers_it(comp, app_for):
    facts(comp)  # retention 90 days; uploads are dated 2026-03-01
    clock(comp)
    admin, operator = await app_for("admin"), await app_for("operator")
    old = (await upload(operator)).json()["id"]
    remove = f"{API}/evidence/{old}/delete"
    body = {"reason": "Wrong file"}
    assert (await operator.post(remove, json=body)).status_code == 403
    assert (await admin.post(remove, json={"reason": " "})).status_code == 422

    setting = next(s for s in comp.hub.facts["settings"] if s["id"] == "audit_retention")
    clock(comp, datetime.now(UTC))  # dated long ago, but uploaded today
    assert (await admin.post(remove, json=body)).status_code == 409
    clock(comp, datetime.now(UTC) + timedelta(days=100))
    for days, words in ((0, "for ever"), (400, "400 days")):
        setting["value"] = days
        refused = await admin.post(remove, json=body)
        assert refused.status_code == 409 and words in refused.json()["detail"]["message"]
    setting["value"] = 90
    period = (await admin.post(f"{API}/records/audit-period", json={"fields": PERIOD})).json()
    refused = await admin.post(remove, json=body)
    assert refused.status_code == 409 and "audit period" in refused.json()["detail"]["message"]
    closed = {"fields": PERIOD | {"status": "closed"}}
    await admin.put(f"{API}/records/audit-period/{period['id']}", json=closed)

    held, comp.hub.facts = comp.hub.facts, None
    assert (await admin.post(remove, json=body)).status_code == 503  # unknown is never yes
    comp.hub.facts = held
    before, setting["value"] = setting["value"], "unknown"
    assert (await admin.post(remove, json=body)).status_code == 503
    setting["value"] = before
    assert (await admin.post(remove, json=body)).status_code == 204
    assert (await admin.get(f"{API}/evidence")).json() == []
    gone = [a for a in comp.hub.audit if a["action"] == "compliance_evidence_delete"]
    assert gone[0]["details"]["reason"] == "Wrong file" and gone[0]["details"]["sha256"]


async def test_a_reminder_goes_once_then_weekly_while_it_stays_open(comp, app_for):
    facts(comp)
    clock(comp)
    state = comp.app.state
    admin = await app_for("admin")
    await reminders.remind(state)
    assert comp.hub.notices == []  # nothing open, nothing said

    made = (await admin.post(f"{API}/policies", json=OWN)).json()
    await admin.post(f"{API}/policies/{made['id']}/publish")
    comp.hub.notify_down = True
    await reminders.remind(state)
    comp.hub.notify_down = False
    await reminders.remind(state)  # not marked sent while the hub refused it
    assert len(comp.hub.notices) == 1
    assert "a policy to accept" in comp.hub.notices[0]["title"]
    assert comp.hub.notices[0]["link"] == "/#/compliance/mine"
    clock(comp, NOW + timedelta(days=6))
    await reminders.remind(state)
    assert len(comp.hub.notices) == 1
    clock(comp, NOW + timedelta(days=7))
    await reminders.remind(state)
    assert len(comp.hub.notices) == 2
    other = (await admin.post(f"{API}/policies", json=OWN | {"title": "Visitors"})).json()
    await admin.post(f"{API}/policies/{other['id']}/publish")
    await reminders.remind(state)  # something new doesn't wait for the week
    assert len(comp.hub.notices) == 3
    await reminders.remind(state)
    assert len(comp.hub.notices) == 3


async def test_the_page_learns_whether_a_channel_is_set(comp, app_for):
    member = await app_for("member")
    got = (await member.get(f"{API}/me/channel")).json()
    assert got == {"known": True, "channel": None}
    comp.hub.channel = "Office mail"
    assert (await member.get(f"{API}/me/channel")).json()["channel"] == "Office mail"


async def test_an_owner_is_asked_once_a_day_and_reminded_of_a_late_task(comp, app_for):
    facts(comp)
    clock(comp)
    state = comp.app.state
    admin, viewer = await app_for("admin"), await app_for("viewer")
    issue = (await admin.post(f"{API}/scans")).json()["issues"][0]
    wanted = {
        "check": issue["check"],
        "target": issue["target"],
        "owner_id": "u-bob",
        "due": "2026-12-20",
    }
    made = (await admin.post(f"{API}/tasks", json=wanted)).json()
    comp.hub.notices.clear()
    await reminders.remind(state)
    assert comp.hub.notices == []  # not past due yet
    ask = f"{API}/tasks/{made['id']}/remind"
    assert (await viewer.post(ask)).status_code == 403
    assert (await admin.post(ask)).json()["reminded_at"]
    assert (await admin.post(ask)).status_code == 409
    assert "Bob Builder" in comp.hub.notices[-1]["title"]
    clock(comp, NOW + timedelta(days=1))
    assert (await admin.post(ask)).status_code == 200
    comp.hub.notices.clear()
    clock(comp, NOW + timedelta(days=7))
    await reminders.remind(state)
    assert [n["title"] for n in comp.hub.notices] == [
        "Reminder: 1 person has a policy to accept or a task past due: Bob Builder"
    ]


async def test_a_draft_company_policy_can_be_deleted_a_published_one_cannot(comp, app_for):
    facts(comp)
    admin, operator = await app_for("admin"), await app_for("operator")
    draft = (await admin.post(f"{API}/policies", json=OWN)).json()
    kept = (await admin.post(f"{API}/policies", json=OWN | {"title": "Kept"})).json()
    assert (await admin.post(f"{API}/policies/{kept['id']}/publish")).status_code == 200
    assert (await operator.delete(f"{API}/policies/{draft['id']}")).status_code == 403
    assert (await admin.delete(f"{API}/policies/access-control")).status_code == 422
    assert (await admin.delete(f"{API}/policies/{kept['id']}")).status_code == 409
    assert (await admin.delete(f"{API}/policies/{draft['id']}")).status_code == 204
    assert any(a["action"] == "compliance_record_delete" for a in comp.hub.audit)
    assert (await admin.delete(f"{API}/policies/{draft['id']}")).status_code == 404
