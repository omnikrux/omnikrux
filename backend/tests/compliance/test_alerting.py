"""The Monitoring and Calendar checks: a fail names what is wrong, a missing, old or cut read
never passes, and a scan keeps counts and ids that the export holds."""

import io
import zipfile
from datetime import UTC, datetime, timedelta

from omnikrux.compliance import alerting, export

NOW = datetime(2026, 12, 14, 9, tzinfo=UTC)
CLUSTERS = [{"id": "c1", "name": "prod"}]


def ago(**over) -> str:
    return (NOW - timedelta(**over)).isoformat()


def rule(name="High latency", **over):
    return {"id": name, "name": name, "engine": "omnikrux", "paused": False, "every_seconds": 60,
            "contact_ids": ["p1"], "receiver": None,
            "projects": [{"name": "Shop", "cluster_id": "c1", "state": "ok",
                          "last_eval_at": ago(minutes=1)}]} | over  # fmt: skip


def monitoring(**over):
    return {"read_at": NOW.isoformat(), "history_days": 7, "rules": [rule()],
            "contacts": [{"id": "p1", "name": "Ops", "type": "webhook", "last_ok_at": ago(days=3)}],
            "owed": [], "fired": 2, "unsent": [], "unproven": 0, "silences": [], "problems": [],
            "truncated": False} | over  # fmt: skip


def calendar(**over):
    return {"read_at": NOW.isoformat(), "zone": "Europe/Bucharest", "days": 14, "configured": True,
            "people": ["Ana", "Dan"], "gaps": [], "truncated": False} | over  # fmt: skip


def run(m=None, c=None, clusters=CLUSTERS):
    v = {"read_at": NOW.isoformat(), "monitoring": m, "calendar": c}
    return {r["check"]: r for r in alerting.results(v, clusters, NOW)}


def statuses(found):
    return {k: r["status"] for k, r in found.items()}


def test_everything_in_order_passes_and_each_links_to_its_app():
    found = run(monitoring(), calendar())
    assert statuses(found) == dict.fromkeys(["M1", "M2", "M3", "M4", "M5"], "pass")
    assert found["M1"]["target"] == "c1" and found["M1"]["title"].startswith("prod: ")
    assert found["M2"]["fix"]["link"]["href"] == "#/monitoring"
    assert found["M5"]["fix"]["link"]["href"] == "#/calendar"
    assert found["M2"]["controls"] == ["OPS-10", "INC-2"]


def test_each_failure_names_what_is_wrong():
    m = monitoring(
        rules=[
            rule(projects=[{"name": "Shop", "cluster_id": "c1", "state": "unreachable",
                            "last_eval_at": ago(minutes=1)}]),
            rule("Disk full", contact_ids=[]),
            rule("Old", contact_ids=["p2"]),
        ],
        contacts=[{"id": "p2", "name": "Pager", "type": "webhook", "last_ok_at": ago(days=91)}],
        owed=[{"rule": "Disk full", "project": "Shop", "contact_id": "p2",
               "created_at": ago(hours=2)}],
        unsent=[{"rule": "Old", "project": "Shop", "at": ago(days=1)}],
        silences=[{"matchers": 'team="a"', "where": "OmniKrux", "starts_at": ago(days=31),
                   "ends_at": ago(days=-1), "created_by": "Ana"}],
    )  # fmt: skip
    c = calendar(people=["Ana"], gaps=[{"start": "2026-12-19T22:00:00+00:00",
                                        "end": "2026-12-20T22:00:00+00:00"}])  # fmt: skip
    found = run(m, c, [*CLUSTERS, {"id": "c2", "name": "dev"}])
    assert set(statuses(found).values()) == {"fail"}
    assert "Disk full in Shop (no contact point)" in found["M2"]["found"]
    assert (
        "Old in Shop (Pager: no delivery that worked on record in 90 days)" in found["M2"]["found"]
    )
    assert "Disk full to Pager" in found["M3"]["found"] and "Old fired" in found["M3"]["found"]
    assert 'team="a"' in found["M4"]["found"] and "by Ana" in found["M4"]["found"]
    # the gap in the rota's own zone, by date and hour
    assert "Sun 20 Dec 00:00 to Mon 21 Dec 00:00" in found["M5"]["found"]
    assert "Only Ana" in found["M5"]["found"]


def test_missing_old_cut_or_tool_reads_never_pass():
    assert set(statuses(run()).values()) == {"fail"}
    assert all(r["found"].startswith("Not set up") for r in run().values())
    down = {"error": "The hub can't be reached."}
    assert set(statuses(run(down, down)).values()) == {"unread"}
    old = run(monitoring(read_at=ago(days=3)), calendar(read_at=ago(days=3)))
    assert set(statuses(old).values()) == {"unread"}
    cut = run(monitoring(truncated=True), calendar(truncated=True))
    assert statuses(cut) == {"M1": "pass"} | dict.fromkeys(["M2", "M3", "M4", "M5"], "unread")
    assert statuses(run(monitoring(unproven=1), calendar()))["M3"] == "unread"
    left_out = monitoring(rules=[rule(contact_ids=["p1", "gone"])], contacts=[], truncated=True)
    assert statuses(run(left_out, calendar()))["M2"] == "unread"
    assert not any(alerting.BY_ID[c.id].attest for c in alerting.CHECKS)
    tool = run(monitoring(rules=[rule(engine="tool")]), calendar())
    assert statuses(tool)["M2"] == statuses(tool)["M3"] == "unread"
    assert "High latency" in tool["M2"]["found"]
    empty = run(monitoring(rules=[]), calendar(configured=False))
    assert set(statuses(empty).values()) == {"fail"}
    assert statuses(run(monitoring(problems=["AM: no answer"]), calendar()))["M4"] == "unread"
    assert set(statuses(run(monitoring(rules=None), calendar()))) >= {"M2"}
    assert statuses(run(monitoring(rules=None), calendar()))["M2"] == "unread"
    assert run(monitoring(), calendar(), "no hub")["M1"]["status"] == "unread"
    assert run(monitoring(), calendar(), [])["M1"]["status"] == "fail"


class Scan:
    id = "scan_1"
    finished_at = NOW

    def __init__(self, v):
        self.facts = {"alerting": alerting.kept(v)}
        self.results = alerting.results(v, CLUSTERS, NOW)


def test_a_scan_keeps_counts_and_ids_and_the_export_holds_a_file_per_check():
    v = {"read_at": NOW.isoformat(), "monitoring": monitoring(), "calendar": calendar()}
    kept = alerting.kept(v)
    assert kept["monitoring"]["contacts"] == [{"id": "p1", "last_ok_at": ago(days=3)}]
    assert kept["calendar"]["people"] == 2 and "Ana" not in str(kept)
    out = io.BytesIO()
    found = {"records": [], "policies": [], "docs": {}, "scans": [Scan(v)], "evidence": []}
    with zipfile.ZipFile(out, "w") as z:
        export.build(z, "iso", found, [])
    with zipfile.ZipFile(out) as z:
        names = [n for n in z.namelist() if "/alerting/" in n]
        assert {n.rsplit("/", 1)[1] for n in names} == {
            f"M{i}.{ext}" for i in range(1, 6) for ext in ("csv", "json")
        }
        assert b"scan_1" in z.read(next(n for n in names if n.endswith("M5.json")))
