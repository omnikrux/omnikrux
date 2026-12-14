"""The change records (G6b): the second-approver policy, who made and approved each change, the
cloud plans and break-glass, never passing on a cut, failed or missing read."""

from omnikrux.compliance import changes

JUST = "2026-12-14T09:00:00+00:00"
PERIOD = {
    "title": "2026",
    "framework": "both",
    "from": "2026-01-01",
    "to": "2026-12-31",
    "status": "open",
}


def change(
    cid,
    *,
    action="scale",
    app="kubernetes",
    cluster_id="c1",
    actor="ana@x.io",
    actor_kind="person",
    approver=None,
    break_glass=False,
    plan=None,
):
    return {"id": cid, "at": "2026-06-01T10:00:00+00:00", "app": app, "action": action,
            "cluster_id": cluster_id, "cluster": "prod", "namespace": "shop", "kind": "Deployment",
            "name": "web", "outcome": "success", "actor": actor, "actor_kind": actor_kind,
            "approver": approver, "approver_kind": approver and "person",
            "break_glass": break_glass, "plan": plan, "request": None, "protected": None}  # fmt: skip


def apply(cid, plan, **over):
    return change(cid, action="infra_apply", app="infra", cluster_id=None, plan=plan, **over)


def kube(*rows):
    return {"read_at": JUST, "clusters": [
        {"id": i, "name": i, "environment": env, "second_approver": second} for i, env, second in rows]}  # fmt: skip


def cloud(envs=(), plans=None):
    return {"read_at": JUST, "plans": plans or {}, "environments": [
        {"id": i, "label": f"aws/{i}", "protected": p, "second_approver": s} for i, p, s in envs]}  # fmt: skip


def plan(env, audit_id, decision="approved"):
    return {"environment_id": env, "audit_id": audit_id, "decision": decision}


def read(found=(), *, truncated=False, kubernetes=None, cloud_read=None):
    return {"window": ["2026-01-01", "2026-12-14"],
            "changes": {"read_at": JUST, "changes": list(found), "truncated": truncated},
            "kubernetes": kube(("c1", "production", True)) if kubernetes is None else kubernetes,
            "cloud": cloud() if cloud_read is None else cloud_read}  # fmt: skip


def by_id(r):
    return {x["check"]: x for x in changes.results(r)}


def test_a_clean_period_passes_every_check():
    got = by_id(read([change("a1", approver="bo@x.io"), apply("a2", "p1", approver="bo@x.io")],
                     cloud_read=cloud([("e1", True, True)], {"p1": plan("e1", "a2")})))  # fmt: skip
    assert {k: v["status"] for k, v in got.items()} == dict.fromkeys(
        ("C1", "C2", "C3", "C4"), "pass"
    )


def test_production_without_a_second_approver_or_unmarked_fails_in_words():
    r = read(kubernetes=kube(("c1", "production", False), ("c2", "unknown", False), ("c3", "dev", False)),
             cloud_read=cloud([("e1", True, False), ("e2", False, False)]))  # fmt: skip
    c1 = by_id(r)["C1"]
    assert c1["status"] == "fail"
    assert "c2 (production not marked)" in c1["found"] and "c1 (changes go at once)" in c1["found"]
    assert "aws/e1" in c1["found"] and "c3" not in c1["found"] and "aws/e2" not in c1["found"]


def test_turning_protection_off_fails_c1_and_not_production_is_named():
    got = by_id(read(kubernetes=kube(("c1", "production", True), ("c3", "development", True))))
    assert got["C1"]["status"] == "pass" and "Counted as not production: c3." in got["C1"]["found"]
    off = change("a1", action="infra_protect", app="infra", cluster_id=None) | {"protected": False,
                                                                            "name": "aws/e1"}  # fmt: skip
    on = change("a2", action="infra_protect", app="infra", cluster_id=None) | {"protected": True}
    got = by_id(read([off, on]))
    assert got["C1"]["status"] == "fail" and "protection off for aws/e1" in got["C1"]["found"]
    assert "protection on" not in got["C1"]["found"] and got["C2"]["status"] == "pass"


def test_an_app_that_cant_be_read_never_passes_and_a_missing_one_is_skipped():
    r = read(kubernetes={"error": "Kubernetes didn't answer."}, cloud_read=None) | {"cloud": None}
    assert by_id(r)["C1"]["status"] == "unread"
    assert by_id(read() | {"cloud": None})["C1"]["status"] == "pass"


def test_without_an_open_period_or_with_a_failed_log_the_changes_are_unread():
    for r in (
        read() | {"window": None, "changes": None},
        read() | {"changes": {"error": "No hub."}},
    ):
        got = by_id(r)
        assert [got[c]["status"] for c in ("C2", "C3", "C4")] == ["unread"] * 3
    assert by_id(read() | {"changes": {"error": "No hub."}})["C1"]["status"] == "unread"
    assert by_id(read() | {"window": None, "changes": None})["C1"]["status"] == "pass"
    assert "audit period" in by_id(read() | {"changes": None})["C2"]["found"]


def test_a_cut_log_never_passes():
    got = by_id(read([change("a1", approver="bo@x.io")], truncated=True))
    assert [got[c]["status"] for c in ("C1", "C2", "C3", "C4")] == ["unread"] * 4


def test_who_made_and_approved_each_change():
    r = read([change("a1", actor="local", actor_kind="local"),
              change("a2", approver="ana@x.io"),
              change("a3"),
              change("a4", cluster_id="c2"),
              change("a5", break_glass=True),
              change("a6", actor="token ci", actor_kind="token", approver="bo@x.io")],
             kubernetes=kube(("c1", "production", True), ("c2", "dev", False)))  # fmt: skip
    c2 = by_id(r)["C2"]
    assert c2["status"] == "fail" and c2["found"].startswith("3 changes fall short")
    assert "an install without sign-in" in c2["found"] and "the same person" in c2["found"]
    assert "production, no second person" in c2["found"]
    unmarked = read([change("a1", cluster_id="gone")])
    assert by_id(unmarked)["C2"]["status"] == "unread"
    assert "production not marked" in by_id(unmarked)["C2"]["found"]


def test_every_cloud_apply_ran_from_its_own_saved_approved_plan():
    envs = [("e1", True, True), ("e2", False, False)]
    plans = {"p1": plan("e1", "a1"), "p2": plan("e1", "other"), "p3": plan("e1", "a3", "rejected"),
             "p4": plan("e2", "a4", None)}  # fmt: skip
    r = read([apply("a1", "p1", approver="bo@x.io"), apply("a2", "p2", approver="bo@x.io"),
              apply("a3", "p3", approver="bo@x.io"), apply("a4", "p4"), apply("a5", None)],
             cloud_read=cloud(envs, plans))  # fmt: skip
    c3 = by_id(r)["C3"]
    assert c3["status"] == "fail" and c3["found"].startswith("3 applies fall short")
    assert "not the apply of plan p2" in c3["found"] and "plan was not approved" in c3["found"]
    assert "no plan named" in c3["found"] and "a4" not in c3["found"]
    gone = by_id(read([apply("a1", "p9", approver="bo@x.io")], cloud_read=cloud(envs)))["C3"]
    assert gone["status"] == "unread" and "no longer has plan p9" in gone["found"]
    moved = cloud(envs, {"p1": plan("e9", "a1")})
    gone = by_id(read([apply("a1", "p1", approver="bo@x.io")], cloud_read=moved))["C3"]
    assert gone["status"] == "unread" and "no longer has its environment" in gone["found"]
    # an apply cancelled in its wait never ran: Cloud clears the plan's record, nothing to judge
    cancelled = apply("a1", "p2") | {"outcome": "ended"}
    assert by_id(read([cancelled], cloud_read=cloud(envs, plans)))["C3"]["status"] == "pass"
    down = read([], cloud_read={"error": "Cloud didn't answer."})
    assert by_id(down)["C3"]["status"] == "unread"


def test_break_glass_is_listed_never_hidden():
    c4 = by_id(
        read(
            [change("a1", actor="admin (break-glass)", actor_kind="break_glass", break_glass=True)]
        )
    )["C4"]
    assert c4["status"] == "fail" and "admin (break-glass)" in c4["found"]


def test_a_scan_keeps_counts_never_the_change_list():
    r = read([change("a1")], cloud_read=cloud(plans={"p1": plan("e1", "a1")}))
    kept = changes.kept(r)
    assert kept["changes"] == {"read_at": JUST, "count": 1, "truncated": False, "sessions": 0}
    assert "plans" not in kept["cloud"] and kept["kubernetes"] == r["kubernetes"]


def statuses(answer):
    found = {r["check"]: r["status"] for r in answer["issues"]}
    found |= {r["check"]: "pass" for r in answer["passed"]}
    return {k: v for k, v in found.items() if k in ("C1", "C2", "C3", "C4")}


async def test_a_scan_reads_the_period_and_the_policies(comp, app_for):
    admin = await app_for()
    comp.hub.kube_evidence = kube(("c1", "production", True))
    comp.hub.cloud_evidence = cloud([("e1", True, True)], {"p1": plan("e1", "a2")})
    before = statuses((await admin.post("/api/compliance/scans")).json())
    assert before == {"C1": "pass", "C2": "unread", "C3": "unread", "C4": "unread"}
    assert comp.hub.asked_changes == []

    assert (
        await admin.post("/api/compliance/records/audit-period", json={"fields": PERIOD})
    ).status_code == 201
    comp.hub.changes = [change("a1", approver="bo@x.io"), apply("a2", "p1", approver="bo@x.io"),
                        change("a3", break_glass=True)]  # fmt: skip
    scanned = (await admin.post("/api/compliance/scans")).json()
    scan = scanned["scan"]
    assert statuses(scanned) == {"C1": "pass", "C2": "pass", "C3": "pass", "C4": "fail"}
    assert comp.hub.asked_changes[-1]["start"] == "2026-01-01"
    assert comp.hub.asked_plans[-1] == ["p1"]
    kept = (await admin.get(f"/api/compliance/scans/{scan['id']}")).json()["facts"]["changes"]
    assert kept["changes"]["count"] == 3 and "plans" not in kept["cloud"]


async def test_every_page_of_changes_is_read_and_a_cut_one_never_passes(comp, app_for, monkeypatch):
    admin = await app_for()
    comp.hub.kube_evidence = kube(("c1", "production", True))
    comp.hub.cloud_evidence = cloud([("e1", True, True)], {"p1": plan("e1", "a1")})
    await admin.post("/api/compliance/records/audit-period", json={"fields": PERIOD})
    comp.hub.changes = [apply("a1", "p1", approver="bo@x.io")] + [
        change(f"k{i}", approver="bo@x.io") for i in range(4)
    ]
    comp.hub.changes_page = 2
    scanned = (await admin.post("/api/compliance/scans")).json()
    assert statuses(scanned) == {"C1": "pass", "C2": "pass", "C3": "pass", "C4": "pass"}
    assert [q.get("after") for q in comp.hub.asked_changes] == [None, "2", "4"]
    kept = (await admin.get(f"/api/compliance/scans/{scanned['scan']['id']}")).json()
    assert kept["facts"]["changes"]["changes"] == {
        "read_at": kept["facts"]["changes"]["changes"]["read_at"], "count": 5,
        "truncated": False, "sessions": 0}  # fmt: skip

    comp.hub.changes_fail_after = 1  # the second page fails: what was read is said as cut
    cut = statuses((await admin.post("/api/compliance/scans")).json())
    assert "pass" not in cut.values()

    comp.hub.changes_fail_after = None
    monkeypatch.setattr(changes, "PLANS_ASKED", 1)  # more plans than one call takes
    comp.hub.changes = [
        apply("a1", "p1", approver="bo@x.io"),
        apply("a2", "p2", approver="bo@x.io"),
    ]
    comp.hub.changes_page = 0
    comp.hub.cloud_evidence = cloud(
        [("e1", True, True)], {"p1": plan("e1", "a1"), "p2": plan("e1", "a2")}
    )
    batched = statuses((await admin.post("/api/compliance/scans")).json())
    assert sorted(comp.hub.asked_plans[-2:]) == [["p1"], ["p2"]] and batched["C3"] == "pass"
