"""Security's counts as evidence (S8): the six SEC checks pass or fail on them, and with Security
off or silent they are unread ("Needs the Security app"), never failed."""

from omnikrux.compliance import secops

AREA = {"area": "code", "open": {"critical": 0, "high": 0, "medium": 0, "low": 0},
        "overdue": 0, "overdue_critical": 0, "oldest_open_days": None, "last_scan_at": None}  # fmt: skip
GOOD = {
    "generated_at": "2026-12-15T10:00:00+00:00", "areas": [AREA], "connections": 2,
    "connections_stale": 0, "scanned_repos": 4, "accepted": 1, "accepted_without_reason": 0,
    "secrets_open": 0, "fix_prs_open": 0,
    "siem": {"sending": True, "destinations": 1, "wazuh_linked": False, "last_sent_at": None},
    "detections": {"rules_on": 5, "rules_total": 5, "critical_new_over_7_days": 0,
                   "last_7_days": {"critical": 0, "high": 0}, "falco_clusters": 0},
}  # fmt: skip


def status(read) -> dict[str, str]:
    return {r["check"]: r["status"] for r in secops.results(read)}


def test_everything_in_order_passes_all_six():
    assert status(GOOD) == dict.fromkeys(["SEC1", "SEC2", "SEC3", "SEC4", "SEC5", "SEC6"], "pass")


def test_each_check_fails_on_its_own_count():
    bad = {
        "SEC1": GOOD | {"areas": [AREA | {"overdue_critical": 1}]},
        "SEC2": GOOD | {"secrets_open": 1},
        "SEC3": GOOD | {"connections_stale": 1},
        "SEC4": GOOD | {"accepted_without_reason": 1},
        "SEC5": GOOD | {"siem": None},
        "SEC6": GOOD | {"detections": GOOD["detections"] | {"critical_new_over_7_days": 1}},
    }
    for check, read in bad.items():
        got = status(read)
        assert got.pop(check) == "fail", check
        assert set(got.values()) == {"pass"}, check
    assert (
        status(GOOD | {"siem": GOOD["siem"] | {"sending": False, "wazuh_linked": True}})["SEC5"]
        == "pass"
    )
    assert status(GOOD | {"connections": 0})["SEC3"] == "fail"  # nothing connected is not a pass
    assert status(GOOD | {"detections": GOOD["detections"] | {"rules_on": 4}})["SEC6"] == "fail"


def test_off_or_silent_is_unread_never_failed_and_never_blocks():
    for read, words in (
        (None, "Needs the Security app."),
        ({"error": "Security is not responding."}, "not responding"),
    ):
        got = secops.results(read)
        assert {r["status"] for r in got} == {"unread"} and len(got) == 6
        assert words in got[0]["found"]
        assert {r["severity"] for r in got} == {"warning"}  # a blocker would block the switch
    assert set(status(GOOD | {"secrets_open": "many"}).values()) == {
        "pass",
        "unread",
    }  # wrong shape


async def test_a_scan_keeps_the_counts_and_adds_the_checks(comp, app_for):
    comp.hub.secops = GOOD
    view = (await (await app_for()).post("/api/compliance/scans")).json()
    got = (
        await (await app_for("viewer")).get(f"/api/compliance/scans/{view['scan']['id']}")
    ).json()
    assert got["facts"]["secops"] == GOOD
    by_id = {r["check"]: r for r in got["results"]}
    assert by_id["SEC1"]["status"] == "pass" and by_id["SEC5"]["controls"] == ["OPS-9", "OPS-10"]
    comp.hub.secops = (
        503,
        {"code": "app_not_responding", "message": "Security is not responding."},
    )
    again = (await (await app_for()).post("/api/compliance/scans")).json()
    got = (
        await (await app_for("viewer")).get(f"/api/compliance/scans/{again['scan']['id']}")
    ).json()
    assert got["facts"]["secops"] == {"error": "Security is not responding."}
