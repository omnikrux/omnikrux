"""The ISMS core: records, policies and acceptance, evidence, coverage, export, My tasks."""

import io
import json
import re
import zipfile
from datetime import date

from omnikrux.compliance import documents, isms
from tests.compliance.test_changes import change
from tests.compliance.test_checks import FRESH

RISK = {"title": "Lost laptop", "owner": "Ada", "likelihood": "low", "impact": "high",
        "treatment": "reduce", "status": "open"}  # fmt: skip
PERIOD = {"title": "2026", "framework": "both", "from": "2026-01-01", "to": "2026-12-31",
          "status": "open"}  # fmt: skip


def facts(comp):
    comp.hub.facts = FRESH | {
        "access": FRESH["access"]
        | {"people": [{"id": "u-ada", "last_seen_at": "2026-12-01T00:00:00+00:00"}]}
    }


async def upload(client, controls="ACC-1", name="../../x\n.txt", data=b"proof"):
    form = {"controls": controls, "evidence_date": "2026-03-01"}
    return await client.post("/api/compliance/evidence", data=form, files={"file": (name, data)})


async def test_records_are_checked_against_their_kind(app_for):
    admin, viewer = await app_for("admin"), await app_for("viewer")
    path = "/api/compliance/records/risk"
    assert (await viewer.post(path, json={"fields": RISK})).status_code == 403
    for bad in ({"title": "x"}, RISK | {"impact": "huge"}, RISK | {"extra": "y"},
                RISK | {"due": "soon"}):  # fmt: skip
        assert (await admin.post(path, json={"fields": bad})).status_code == 422
    made = (await admin.post(path, json={"fields": RISK})).json()
    changed = await admin.put(f"{path}/{made['id']}", json={"fields": RISK | {"status": "closed"}})
    assert changed.json()["fields"]["status"] == "closed"
    assert (await viewer.get(path)).json()[0]["id"] == made["id"]
    operator = await app_for("operator")
    assert (await operator.delete(f"{path}/{made['id']}")).status_code == 403
    assert (await admin.delete(f"{path}/{made['id']}")).status_code == 204
    assert (await viewer.get(path)).json() == []


async def test_no_audit_means_no_record(comp, app_for):
    admin = await app_for("admin")
    comp.hub.audit_down = True
    answer = await admin.post("/api/compliance/records/risk", json={"fields": RISK})
    assert answer.status_code == 503
    assert (await admin.get("/api/compliance/records/risk")).json() == []


async def test_an_open_period_is_told_to_the_hub_before_it_is_saved(comp, app_for):
    admin = await app_for("admin")
    path = "/api/compliance/records/audit-period"
    made = (await admin.post(path, json={"fields": PERIOD})).json()
    assert comp.hub.holds[-1] == {"start": "2026-01-01"}
    await admin.put(f"{path}/{made['id']}", json={"fields": PERIOD | {"status": "closed"}})
    assert comp.hub.holds[-1] == {"start": None}
    operator = await app_for("operator")
    assert (await operator.put(f"{path}/{made['id']}", json={"fields": PERIOD})).status_code == 403
    comp.hub.hold_down = True
    assert (await admin.post(path, json={"fields": PERIOD})).status_code == 503
    assert len((await admin.get(path)).json()) == 1


async def test_a_member_accepts_the_published_version_once(comp, app_for):
    facts(comp)
    admin, member = await app_for("admin"), await app_for("member")
    policy = "/api/compliance/policies/access-control"
    assert (await member.get("/api/compliance/policies")).status_code == 403
    assert (await admin.post(f"{policy}/publish")).status_code == 409
    template = next(p for p in documents.POLICIES if p.id == "access-control").body
    await admin.put(policy, json={"draft": template})
    assert (await admin.post(f"{policy}/publish")).status_code == 409  # still says [Company]
    security = next(p for p in documents.POLICIES if p.id == "information-security").body
    other = "/api/compliance/policies/information-security"
    await admin.put(other, json={"draft": security.replace("[Company]", "Acme")})
    assert (await admin.post(f"{other}/publish")).status_code == 409  # other placeholders too
    await admin.put(policy, json={"draft": "Acme gives the least access."})
    operator = await app_for("operator")
    assert (await operator.post(f"{policy}/publish")).status_code == 403
    assert (await admin.post(f"{policy}/publish")).json()["version"] == 1
    assert (await admin.post(f"{policy}/publish")).status_code == 409  # unchanged
    [mine] = (await member.get("/api/compliance/me")).json()["policies"]
    assert mine["accepted"] is False
    accept = {"item": "access-control", "version": 1}
    wrong = accept | {"version": 2}
    assert (await member.post("/api/compliance/me/accept", json=wrong)).status_code == 409
    assert (await member.post("/api/compliance/me/accept", json=accept)).status_code == 204
    assert (await member.post("/api/compliance/me/accept", json=accept)).status_code == 204
    out = (await admin.get("/api/compliance/policies")).json()
    found = next(p for p in out["policies"] if p["id"] == "access-control")
    assert (found["accepted"], out["people"]) == (1, 1)
    assert [a["action"] for a in comp.hub.audit].count("compliance_accept") == 1


async def test_evidence_is_encrypted_named_safely_and_downloads_audited(comp, app_for):
    admin, viewer = await app_for("admin"), await app_for("viewer")
    assert (await upload(viewer)).status_code == 403
    assert (await upload(admin, controls="NOPE-1")).status_code == 422
    assert (await upload(admin, data=b"")).status_code == 422
    made = (await upload(admin)).json()
    assert made["name"] == "x%0A.txt" and made["size"] == 5
    stored = (comp.app.state.settings.data_dir / "omnikrux.db").read_bytes()
    assert b"proof" not in stored
    got = await viewer.get(f"/api/compliance/evidence/{made['id']}/file")
    assert got.content == b"proof" and "attachment" in got.headers["content-disposition"]
    assert comp.hub.audit[-1]["action"] == "compliance_evidence_download"


async def test_coverage_and_export_hold_what_the_period_has(comp, app_for):
    facts(comp)
    admin = await app_for("admin")
    period = (
        await admin.post("/api/compliance/records/audit-period", json={"fields": PERIOD})
    ).json()["id"]
    await upload(admin, name="list.txt")
    risk = RISK | {"title": "=1+1"}
    await admin.post("/api/compliance/records/risk", json={"fields": risk})
    seen = (await admin.get(f"/api/compliance/coverage?period={period}")).json()["controls"]
    assert seen["ACC-1"]["files"] == 1 and seen["ACC-1"]["records"] == 0
    operator = await app_for("operator")
    assert (await operator.get(f"/api/compliance/export?period={period}")).status_code == 403

    comp.hub.changes = [change("a1", actor="=cmd", approver="bo@x.io")]
    await admin.post("/api/compliance/scans")
    answer = await admin.get(f"/api/compliance/export?period={period}&layout=soc2")
    assert answer.status_code == 200, answer.text
    with zipfile.ZipFile(io.BytesIO(answer.content)) as z:
        names = z.namelist()
        log = z.read("CC8.1/changes.csv").decode()
        assert "prod/shop/Deployment/web" in log and "'=cmd" in log and "bo@x.io" in log
        assert json.loads(z.read("CC8.1/changes.json"))["changes"][0]["approver"] == "bo@x.io"
        assert "CC8.1/checks/C2.csv" in names and "CC8.1/checks/C2.json" in names
        assert "Change log: 1 changes" in z.read("README.txt").decode()
        assert any(n.startswith("CC6") and n.endswith("-list.txt") for n in names), names
        risks = next(n for n in names if n.endswith("records/risk.csv"))
        assert "'=1+1" in z.read(risks).decode()
        assert "audit/records.json" in names
    # the export reads the log page by page; a page that fails says the log was cut
    comp.hub.changes = [change("a1", approver="bo@x.io"), change("a2", approver="bo@x.io")]
    comp.hub.changes_page, comp.hub.changes_fail_after = 1, 1
    answer = await admin.get(f"/api/compliance/export?period={period}&layout=soc2")
    with zipfile.ZipFile(io.BytesIO(answer.content)) as z:
        assert len(json.loads(z.read("CC8.1/changes.json"))["changes"]) == 1
        assert "Only the oldest are here" in z.read("README.txt").decode()
    comp.hub.changes_fail_after = None
    answer = await admin.get(f"/api/compliance/export?period={period}&layout=soc2")
    with zipfile.ZipFile(io.BytesIO(answer.content)) as z:
        assert len(json.loads(z.read("CC8.1/changes.json"))["changes"]) == 2
        assert "Only the oldest" not in z.read("README.txt").decode()
    comp.hub.audit_refused = True
    answer = await admin.get(f"/api/compliance/export?period={period}")
    with zipfile.ZipFile(io.BytesIO(answer.content)) as z:
        readme = z.read("README.txt").decode()
        assert "Audit records: NOT included" in readme and "Change log: NOT included" in readme
        assert not any(n.endswith("changes.csv") for n in z.namelist())
        assert "A.8.32/checks/C2.csv" in z.namelist()
        assert "management-system/records/risk.csv" in z.namelist()  # no Annex A id
        assert "statement-of-applicability.csv" in z.namelist()


async def test_acceptance_counts_the_directory_once_it_is_read(comp, app_for):
    """G2: everyone the directory counts, signed in or not; else who signed in, said which."""
    from datetime import UTC, datetime, timedelta

    from omnikrux.compliance.scan import _kept

    admin, member = await app_for("admin"), await app_for("member")
    policy = "/api/compliance/policies/access-control"
    await admin.put(policy, json={"draft": "Acme gives the least access."})
    await admin.post(f"{policy}/publish")
    await member.post("/api/compliance/me/accept", json={"item": "access-control", "version": 1})
    read_at = datetime.now(UTC).isoformat()
    people = [
        {"id": "oid-ada", "user_id": "u-ada"},
        {"id": "oid-bo", "user_id": None},
        {"id": "oid-cy", "user_id": None},
    ]
    read = {"provider": "entra", "read_at": read_at, "failed_at": None, "error": None,
            "group": "Staff", "people": people}  # fmt: skip
    signed_in = [
        {"id": "u-ada", "last_seen_at": read_at},
        {"id": "u-glass", "kind": "break_glass", "last_seen_at": read_at},
    ]
    access = FRESH["access"] | {"people": signed_in}
    comp.hub.facts = FRESH | {"access": access, "directory": read}

    async def counted() -> tuple[int, int, dict]:
        out = (await admin.get("/api/compliance/policies")).json()
        found = next(p for p in out["policies"] if p["id"] == "access-control")
        return found["accepted"], out["people"], out["counted_over"]

    accepted, total, over = await counted()
    assert (accepted, total) == (1, 3)
    assert over == {"list": "directory", "provider": "entra", "read_at": read_at,
                    "failed_at": None, "error": None, "group": "Staff", "stale": False}  # fmt: skip

    old = (datetime.now(UTC) - timedelta(days=3)).isoformat()
    failed = read | {"read_at": old, "failed_at": read_at, "error": "The directory answered 401."}
    comp.hub.facts = FRESH | {"access": access, "directory": failed}
    accepted, total, over = await counted()
    assert (accepted, total) == (1, 3)  # the last good list still counts, shown as old and failed
    assert over["stale"] is True and over["error"] == "The directory answered 401."

    never = failed | {"read_at": None, "people": []}
    comp.hub.facts = FRESH | {"access": access, "directory": never}
    accepted, total, over = await counted()
    assert (accepted, total) == (1, 1)  # who signed in, never the break-glass account
    assert over["list"] == "signed_in" and over["error"] == "The directory answered 401."

    comp.hub.facts_refused = (503, {"code": "down", "message": "Down."})
    assert (await counted())[1:] == (None, None)
    kept = _kept(FRESH | {"directory": read})
    assert kept["directory"]["people"] == 3 and kept["directory"]["read_at"] == read_at


async def test_only_a_never_published_company_policy_can_be_deleted(comp, app_for):
    admin, operator = await app_for("admin"), await app_for("operator")
    path = "/api/compliance/policies"
    body = {"title": "Clean desk", "draft": "Lock your screen.", "controls": ["GOV-1"]}
    draft = (await admin.post(path, json=body)).json()["id"]
    assert (await operator.delete(f"{path}/{draft}")).status_code == 403
    assert (await admin.delete(f"{path}/access-control")).status_code == 422
    assert (await admin.delete(f"{path}/{draft}")).status_code == 204
    assert draft not in {p["id"] for p in (await admin.get(path)).json()["policies"]}
    assert (await admin.delete(f"{path}/{draft}")).status_code == 404
    kept = (await admin.post(path, json=body)).json()["id"]
    assert (await admin.post(f"{path}/{kept}/publish")).status_code == 200
    assert (await admin.delete(f"{path}/{kept}")).status_code == 409


async def test_a_policy_names_the_placeholder_still_in_it(app_for):
    admin = await app_for("admin")
    listed = (await admin.get("/api/compliance/policies")).json()["policies"]
    assert {p["id"]: p["placeholder"] for p in listed}["access-control"] == "[Company]"
    body = {"title": "Clean desk", "draft": "Lock [Company] screens.", "controls": ["GOV-1"]}
    made = (await admin.post("/api/compliance/policies", json=body)).json()
    assert made["placeholder"] is None  # a company's own words have no blanks of ours


async def test_a_policy_with_a_lowercase_blank_still_in_it_is_not_published(app_for):
    admin = await app_for("admin")
    path = "/api/compliance/policies/incident-response"
    template = next(p for p in documents.POLICIES if p.id == "incident-response").body
    assert "[contact]" in template
    await admin.put(path, json={"draft": template.replace("[Company]", "Acme")})
    answer = await admin.post(f"{path}/publish")
    assert answer.status_code == 409 and "[contact]" in answer.text


async def test_coverage_reads_only_the_scans_of_the_period_and_no_facts(comp, app_for):
    from datetime import datetime

    from omnikrux.compliance.models import Scan

    admin = await app_for("admin")
    async with comp.app.state.sessionmaker() as session:
        for i, day in enumerate(("2020-01-05", "2020-06-05", "2021-03-05", "2020-06-30")):
            at = datetime.fromisoformat(f"{day}T23:59:59")
            session.add(Scan(id=f"s{i}", started_at=at, finished_at=at, started_by="x",
                             facts={"big": "x" * 50}, results=[]))  # fmt: skip
        await session.commit()
        got = await isms.gather(session, date(2020, 6, 1), date(2020, 6, 30), facts=False)
    assert [s.id for s in got["scans"]] == ["s1", "s3"]  # the last day of the period counts
    async with comp.app.state.sessionmaker() as session:  # an end of 9999-12-31 must not overflow
        late = await isms.gather(session, date(2021, 1, 1), date(9999, 12, 31), facts=False)
    assert [s.id for s in late["scans"]] == ["s2"]
    assert "facts" not in got["scans"][0].__dict__  # deferred: never loaded
    seen = []
    from sqlalchemy import event

    engine = comp.app.state.sessionmaker.kw["bind"].sync_engine
    hook = lambda conn, cur, stmt, *a: seen.append(stmt)
    event.listen(engine, "before_cursor_execute", hook)
    try:
        assert (await admin.get("/api/compliance/process")).status_code == 200
    finally:
        event.remove(engine, "before_cursor_execute", hook)
    bare = [s for s in seen if re.search(r"(?<!json_extract\()compliance_scans\.facts", s)]
    assert len(bare) <= 1  # only the newest scan is read whole
