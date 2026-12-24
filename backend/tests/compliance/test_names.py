"""People's names in a check's words are for an Auditor or Admin; everyone else gets the count."""

import copy

from omnikrux.compliance import access, changes, checks
from omnikrux.compliance.models import now
from tests.compliance.test_checks import FRESH
from tests.compliance.test_process import facts_are


def held_by_one_person() -> dict:
    facts = copy.deepcopy(FRESH)
    facts["access"] = facts["access"] | {
        "people": [{"id": "u-nora", "kind": "sso", "name": "Nora Person", "groups": []}],
        "grants": [
            {"subject_kind": "user", "subject": "u-nora", "app": "omnikrux", "role": "admin"}
        ],
        "not_seen_90_days": ["u-nora"],
    }
    return facts


async def test_only_an_auditor_reads_names_in_a_result(comp, app_for):
    facts_are(comp, held_by_one_person())
    admin = await app_for("admin")
    view = (await admin.post("/api/compliance/scans")).json()
    assert "Nora Person" in str(view["issues"])
    made = await admin.post("/api/compliance/tasks", json={"check": "H4", "target": None})
    assert made.status_code < 300, made.text
    task = made.json()["id"]
    urls = [
        "/api/compliance/process",
        f"/api/compliance/scans/{view['scan']['id']}",
        f"/api/compliance/tasks/{task}",
    ]
    for role in ("viewer", "operator"):
        client = await app_for(role)
        for url in urls:
            got = await client.get(url)
            assert got.status_code == 200 and "Nora" not in got.text, (role, url)
            assert "Granted to one person: 1." in got.text, (role, url)
    auditor = await app_for("auditor")
    for url in urls:
        assert "Nora Person" in (await auditor.get(url)).text, url


def test_a_scan_kept_before_shows_no_names_either():
    old = [
        {"check": c, "status": "fail", "found": "Nora Person, nora@example.test"}
        for c in sorted(checks.NAMING)
    ]
    assert "nora" not in str(checks.shown(old, None)).lower()
    assert {"H4", "H7", "H16", "A1", "A2", "M2", "M3", "M4", "M5", "C1", "C2", "C3", "C4"} <= (
        checks.NAMING
    )


def test_an_error_that_quotes_a_user_and_a_certificate_subject_stay_hidden():
    words = 'secrets is forbidden: User "nora@example.test" cannot list resource'
    results = [{"check": "K0", "status": "unread", "found": words}]
    assert "nora" not in checks.shown(results, None)[0]["found"]
    tls = {"items": [{"name": "web", "subject": "nora@example.test"}]}
    facts = {"security": {"clusters": {"c1": {"error": words, "certificates": {"tls": tls}}}}}
    out = str(checks.no_names(facts))
    assert "nora" not in out and "web" in out


def test_words_without_a_name_stay_readable():
    results = checks.evaluate({}, [], set()) + access.results({"read_at": None}, [], now())
    for read, raw in zip(checks.shown(results, None), results, strict=True):
        assert read["found"] == raw["found"], raw["check"]
    off = {"read_at": None, "window": None, "changes": None, "kubernetes": None, "cloud": None}
    made = changes.results(off)
    assert [r["found"] for r in checks.shown(made, None)] == [r["found"] for r in made]
