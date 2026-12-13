"""The ISMS core: records, policies and acceptance, evidence, coverage, export, My tasks."""

import io
import zipfile

from omnikrux.compliance import documents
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

    answer = await admin.get(f"/api/compliance/export?period={period}&layout=soc2")
    assert answer.status_code == 200, answer.text
    with zipfile.ZipFile(io.BytesIO(answer.content)) as z:
        names = z.namelist()
        assert any(n.startswith("CC6") and n.endswith("-list.txt") for n in names), names
        risks = next(n for n in names if n.endswith("records/risk.csv"))
        assert "'=1+1" in z.read(risks).decode()
        assert "audit/records.json" in names
    comp.hub.audit_refused = True
    answer = await admin.get(f"/api/compliance/export?period={period}")
    with zipfile.ZipFile(io.BytesIO(answer.content)) as z:
        assert "NOT included" in z.read("README.txt").decode()
        assert "management-system/records/risk.csv" in z.namelist()  # no Annex A id
        assert "statement-of-applicability.csv" in z.namelist()
