"""The check registry: pure functions over the facts the hub gives. A fact that is missing or
unknown is an issue of its own, never a pass."""

import copy

from omnikrux.compliance import checks, library

# The facts a fresh install with compliance mode off gives (the shape of GET /internal/compliance).
FRESH = {
    "on": False,
    "settings": [
        {"id": "totp", "value": "optional"},
        {"id": "idle_timeout", "value": 60},
        {"id": "session_length", "value": 24},
        {"id": "token_days", "value": 365},
        {"id": "audit_retention", "value": 90},
        {"id": "audit_stream", "value": False},
        {"id": "chain_watch", "value": False},
        {"id": "security_events", "value": False},
        {"id": "https", "value": False},
        {"id": "plain_connections", "value": "allowed"},
        {"id": "secret_key", "value": "file"},
    ],
    "checks": [
        {"id": "uid", "value": 10001},
        {"id": "capabilities", "value": "none"},
        {"id": "read_only_root", "value": True},
        {"id": "key_source", "value": "file"},
        {"id": "public_address", "value": "http://127.0.0.1:9998"},
        {"id": "sso", "value": False},
        {"id": "totp", "value": False},
        {"id": "chain", "value": "intact"},
        {"id": "keep_source", "value": "default"},
        {"id": "last_backup", "value": "none recorded"},
        {"id": "backup_recent", "value": False},
        {"id": "last_restore_test", "value": "none recorded"},
        {"id": "restore_test_recent", "value": False},
    ],
    "plain_connections": [],
    # Who holds what: a fresh install has only the break-glass account, granted Admin directly.
    "access": {
        "grants": [{"id": "g1", "subject_kind": "user", "subject": "u-bg", "app": "omnikrux", "role": "admin", "scope": None}],
        "people": [{"id": "u-bg", "kind": "break_glass", "name": "admin", "groups": [], "last_seen_at": "2026-12-13T08:00:00+00:00"}],
        "tokens": [],
        "not_seen_90_days": [],
        "default_channel_set": False,
    },
}  # fmt: skip


def with_(part: str, key: str, value) -> dict:
    facts = copy.deepcopy(FRESH)
    for item in facts[part]:
        if item["id"] == key:
            item["value"] = value
    return facts


def result(results: list[dict], check: str, target=None) -> dict:
    return next(r for r in results if r["check"] == check and r["target"] == target)


def run(facts=FRESH, clusters=(), attested=frozenset()):
    return checks.evaluate(
        facts, clusters if isinstance(clusters, str) else list(clusters), set(attested)
    )


def test_every_check_names_real_controls_and_a_fix():
    known = {c.id for c in library.CONTROLS}
    for check in checks.CHECKS:
        assert check.controls and set(check.controls) <= known, check.id
        assert check.fix["kind"] in ("apply", "switch", "task"), check.id
        assert check.fix["steps"], check.id


def test_a_fresh_install_fails_what_the_switch_and_the_company_must_fix():
    results = run()
    assert {r["check"]: r["status"] for r in results} == {
        "H1": "fail",  # no single sign-on
        "H2": "fail",  # break-glass authenticator optional
        "H5": "fail",  # timeouts too long
        "H6": "fail",  # tokens too long
        "H8": "fail",  # 90 days retention
        "H9": "pass",  # chain intact
        "H10": "fail",  # no audit stream
        "H11": "fail",  # http://, even on this machine: on needs https://
        "H12": "fail",  # key in the data folder
        "H13": "fail",  # no backup recorded
        "H15": "pass",  # hardened container
        "H16": "pass",  # no plain connections
        "H19": "fail",  # MFA at the identity provider not attested
        "H3": "fail",  # no SSO admins through a group
        "H4": "pass",  # only the break-glass account holds a direct grant
        "H7": "pass",  # everyone with a grant was seen
        "H14": "fail",  # security events reach only the bell
    }
    assert result(results, "H8")["fix"]["kind"] == "apply"
    assert result(results, "H8")["fix"]["body"] == {"days": 400}
    assert result(results, "H2")["fix"]["kind"] == "switch"


def test_compliance_mode_on_passes_what_the_switch_holds():
    facts = copy.deepcopy(FRESH)
    facts["on"] = True
    on_values = {
        "totp": "required",
        "idle_timeout": 30,
        "session_length": 12,
        "token_days": 90,
        "audit_stream": True,
        "chain_watch": True,
        "security_events": True,
    }
    for item in facts["settings"]:
        item["value"] = on_values.get(item["id"], item["value"])
    results = run(facts)
    for check in ("H2", "H5", "H6", "H10"):
        assert result(results, check)["status"] == "pass", check


def test_retention_for_ever_or_at_least_400_days_passes():
    assert result(run(with_("settings", "audit_retention", 0)), "H8")["status"] == "pass"
    assert result(run(with_("settings", "audit_retention", 400)), "H8")["status"] == "pass"
    assert result(run(with_("settings", "audit_retention", 399)), "H8")["status"] == "fail"


def test_a_broken_chain_is_a_task_never_an_automatic_fix():
    found = result(run(with_("checks", "chain", "broken at record 17")), "H9")
    assert found["status"] == "fail"
    assert found["severity"] == "blocker"
    assert found["fix"]["kind"] == "task"
    assert "broken at record 17" in found["found"]


def test_an_unknown_fact_is_unread_never_a_pass():
    assert result(run(with_("checks", "chain", "unknown")), "H9")["status"] == "unread"
    assert result(run(with_("checks", "read_only_root", "unknown")), "H15")["status"] == "unread"
    # one part known to fail is a fail, even when another is unknown
    facts = with_("checks", "read_only_root", "unknown")
    for item in facts["checks"]:
        if item["id"] == "uid":
            item["value"] = 0
    assert result(run(facts), "H15")["status"] == "fail"


def test_a_missing_fact_is_unread():
    facts = copy.deepcopy(FRESH)
    facts["checks"] = [c for c in facts["checks"] if c["id"] != "sso"]
    del facts["plain_connections"]
    results = run(facts)
    assert result(results, "H1")["status"] == "unread"
    assert result(results, "H16")["status"] == "unread"
    assert result(results, "H1")["found"] == "The hub does not share sso yet."


def test_https_needed_for_an_address_off_this_machine():
    assert result(run(with_("checks", "public_address", "https://ok.example")), "H11")[
        "status"
    ] == ("pass")
    assert result(run(with_("checks", "public_address", "http://ok.example")), "H11")["status"] == (
        "fail"
    )
    for address in ("http://localhost:9998", "ftp://ok.example"):
        assert result(run(with_("checks", "public_address", address)), "H11")["status"] == "fail"


def test_plain_connections_are_counted_not_named():
    facts = copy.deepcopy(FRESH)
    facts["plain_connections"] = [{"kind": "mail", "id": "a1", "name": "ops@example.com"}]
    found = result(run(facts), "H16")
    assert found["status"] == "fail"
    assert "ops@example.com" not in found["found"] and "1" in found["found"]


def test_attesting_mfa_at_the_identity_provider_passes_it():
    assert result(run(attested={"H19"}), "H19")["status"] == "pass"


def test_unreadable_facts_are_one_blocker_of_their_own():
    results = run("The hub does not share its compliance facts yet.")
    hub = result(results, "HUB")
    assert hub["status"] == "unread"
    assert hub["severity"] == "blocker"
    assert "does not share" in hub["found"]
    assert not [
        r for r in results if r["check"].startswith("H") and r["check"] not in ("H19", "HUB")
    ]


def test_a_cluster_not_read_is_an_issue():
    results = run(clusters=[{"id": "c1", "name": "prod"}])
    found = result(results, "K0", "c1")
    assert found["status"] == "unread"
    assert found["severity"] == "warning"
    assert "prod" in found["title"]
    assert result(run(clusters="the hub can't be reached"), "K0")["status"] == "unread"


def test_open_blockers_leave_out_what_turning_on_fixes_and_accepted_issues():
    results = run()
    blockers = {r["check"] for r in results if checks.blocks(r, accepted=set())}
    assert blockers == {"H1", "H8", "H11", "H12", "H13", "H19"}
    assert {r["check"] for r in results if checks.blocks(r, accepted={("H1", None)})} == {
        "H8",
        "H11",
        "H12",
        "H13",
        "H19",
    }


def sso(facts: dict, *people: tuple[str, list[str]]) -> dict:
    """Adds SSO people with their groups, and gives the group "admins" Admin on OmniKrux."""
    facts = copy.deepcopy(facts)
    access = facts["access"]
    access["grants"].append(
        {
            "id": "g2",
            "subject_kind": "group",
            "subject": "admins",
            "app": "omnikrux",
            "role": "admin",
            "scope": None,
        }
    )
    for pid, groups in people:
        access["people"].append(
            {"id": pid, "kind": "sso", "name": pid, "groups": groups, "last_seen_at": None}
        )
    return facts


def test_two_sso_admins_through_a_group_pass_h3():
    assert result(run(sso(FRESH, ("ann", ["admins"]))), "H3")["status"] == "fail"
    assert result(run(sso(FRESH, ("ann", ["admins"]), ("bo", ["ops"]))), "H3")["status"] == "fail"
    two = run(sso(FRESH, ("ann", ["admins"]), ("bo", ["admins", "ops"])))
    assert result(two, "H3")["status"] == "pass"
    assert "2" in result(two, "H3")["found"]


def test_a_grant_to_one_person_fails_h4_but_the_break_glass_account_does_not():
    facts = sso(FRESH, ("ann", []))
    facts["access"]["grants"].append(
        {
            "id": "g3",
            "subject_kind": "user",
            "subject": "ann",
            "app": "kubernetes",
            "role": "operator",
            "scope": None,
        }
    )
    found = result(run(facts), "H4")
    assert found["status"] == "fail"
    assert "ann" in found["found"]


def test_people_not_seen_for_90_days_are_named_in_h7():
    facts = sso(FRESH, ("ann", ["admins"]))
    facts["access"]["not_seen_90_days"] = ["ann"]
    found = result(run(facts), "H7")
    assert found["status"] == "fail"
    assert found["severity"] == "warning"
    assert "ann" in found["found"]


def test_a_default_channel_passes_h14():
    facts = copy.deepcopy(FRESH)
    facts["access"]["default_channel_set"] = True
    assert result(run(facts), "H14")["status"] == "pass"


def test_checks_the_hub_does_not_share_yet_are_unread_warnings():
    facts = copy.deepcopy(FRESH)
    del facts["access"]
    facts["settings"] = [s for s in facts["settings"] if s["id"] != "token_days"]
    results = run(facts)
    for check in ("H3", "H4", "H6", "H7", "H14"):
        found = result(results, check)
        assert (found["status"], found["severity"]) == ("unread", "warning"), check
        assert "does not share" in found["found"] and "yet" in found["found"], check


def test_a_value_of_the_wrong_shape_is_unread_never_a_crash_or_a_pass():
    for part, key, value in [
        ("settings", "audit_retention", False),  # False == 0 would read as "kept for ever"
        ("settings", "idle_timeout", True),
        ("settings", "token_days", "90"),
    ]:
        found = result(
            run(with_(part, key, value)),
            {"audit_retention": "H8", "idle_timeout": "H5", "token_days": "H6"}[key],
        )
        assert found["status"] == "unread", key
    facts = copy.deepcopy(FRESH)
    facts["plain_connections"] = ["not a dict"]
    facts["access"]["people"] = [7]
    results = checks.evaluate(facts, [{"name": "no id"}], set())
    assert result(results, "H16")["status"] == "unread"
    assert result(results, "H4")["status"] == "unread"
