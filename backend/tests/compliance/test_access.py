"""The Access area: matching people to grants, the leaver and review checks, reviews end to end."""

import json
from datetime import UTC, datetime, timedelta

from omnikrux.compliance import access
from omnikrux.compliance.models import Link, Review, ReviewItem

NOW = datetime(2026, 12, 14, 9, tzinfo=UTC)
JUST = NOW.isoformat()


def person(pid, email, *, active=True, groups=(), user_id=None, name=None):
    return {"id": pid, "name": name or pid, "email": email, "active": active,
            "groups": list(groups), "user_id": user_id}  # fmt: skip


def grant(gid, subject, app="kubernetes", role="admin", kind="user"):
    return {
        "id": gid,
        "subject_kind": kind,
        "subject": subject,
        "app": app,
        "role": role,
        "scope": None,
    }


def binding(name, *subjects, namespace="dev", role="edit", built_in=False, flags=None):
    return {"kind": "RoleBinding" if namespace else "ClusterRoleBinding", "namespace": namespace, "name": name,
            "role": {"kind": "ClusterRole", "name": role}, "built_in": built_in, "flags": flags or [],
            "subjects": [{"kind": k, "name": n, "namespace": ns} for k, n, ns in subjects]}  # fmt: skip


def hub(**over):
    directory = {
        "provider": "entra", "read_at": JUST, "error": None, "groups": {"g-ops": "Ops"},
        "people": [person("oid-ana", "ana@x.io", groups=["g-ops"], user_id="u-ana", name="Ana"),
                   person("oid-bo", "bo@x.io", active=False, name="Bo"),
                   person("oid-zed", "zed@x.io", user_id="u-zed", name="Zed")],
    }  # fmt: skip
    return {
        "users": [{"id": "u-ana", "kind": "sso", "name": "Ana", "email": "ana@x.io", "groups": ["g-ops"]},
                  {"id": "u-dan", "kind": "sso", "name": "Dan", "email": "dan@x.io", "groups": []},
                  {"id": "u-bg", "kind": "break_glass", "name": "admin", "email": None, "groups": []},
                  {"id": "u-zed", "kind": "sso", "name": "Zed", "email": "zed@x.io", "groups": []}],
        "grants": [grant("g1", "u-ana"), grant("g2", "g-ops", "monitoring", "operator", "group"),
                   grant("g3", "u-dan", "compliance", "viewer"),
                   grant("g9", "u-zed", "compliance", "admin")],
        "tokens": [{"id": "t1", "name": "ci", "created_by": "Ana", "revoked_at": None,
                    "grants": [{"app": "kubernetes", "role": "operator", "scope": None}]}],
        "directory": directory,
    } | over  # fmt: skip


def cluster(*items, truncated=False):
    return {"name": "prod", "read_at": JUST, "items": list(items), "truncated": truncated}


PROD = cluster(
    binding("devs", ("User", "oidc:bo@x.io", None), ("User", "eve@x.io", None),
            ("Group", "oidc:Ops", None), ("ServiceAccount", "builder", "dev")),
    binding("admins", ("Group", "system:masters", None), namespace=None, role="cluster-admin"),
    binding("system:basic", ("Group", "oidc:Ops", None), namespace=None, built_in=True),
)  # fmt: skip


def a_read(the_hub=None, clusters=None, at=JUST):
    return {"read_at": at, "clusters_error": None, "hub": the_hub or hub(),
            "clusters": {"c1": PROD} if clusters is None else clusters, "cloud": None}  # fmt: skip


def by_key(v):
    return {p["key"]: p for p in v["people"]}


def test_people_are_matched_by_directory_id_email_and_group_never_a_guess():
    v = access.view(a_read(), [], {"c1": "oidc:"}, NOW)
    people = by_key(v)
    ana = {r["key"] for r in people["d:oid-ana"]["rows"]}
    assert ana == {"g:g1", "m:g2:d:oid-ana", "m:b:RoleBinding/dev/devs/Group//oidc:Ops:d:oid-ana"}
    bo = people["d:oid-bo"]
    assert bo["status"] == "disabled" and [r["match"] for r in bo["rows"]] == ["email"]
    assert people["u:u-dan"]["status"] == "gone"  # signed in once, not in the directory now
    assert people["u:u-bg"]["break_glass"] and people["u:u-bg"]["status"] == "break_glass"
    # the cluster strips its own prefix only: eve has none, so she matches nobody
    assert [r["subject"]["name"] for r in v["unmatched"]] == ["eve@x.io"]
    assert {r["subject"]["kind"] for r in v["services"]} == {"Token", "ServiceAccount"}
    assert next(r for r in v["services"] if r["subject"]["kind"] == "Token")["owner"] == "Ana"
    # built-in bindings and the cluster's own system: groups are not people's access
    assert not any("system:" in r["key"] for r in v["_rows"])
    assert sorted(v["leavers"]) == ["d:oid-bo", "u:u-dan"]


def test_without_the_prefix_set_a_prefixed_name_matches_nobody():
    v = access.view(a_read(), [], {}, NOW)
    assert "d:oid-bo" not in by_key(v)
    # a Group no directory group is named after reaches nobody known: listed, never hidden
    assert {r["subject"]["name"] for r in v["unmatched"]} == {
        "oidc:bo@x.io",
        "eve@x.io",
        "oidc:Ops",
    }


def test_a_new_sign_in_after_the_directory_read_is_not_a_leaver():
    h = hub()
    h["users"].append({"id": "u-new", "kind": "sso", "name": "Nia", "email": "nia@x.io", "groups": [],
                       "created_at": (NOW + timedelta(minutes=5)).isoformat()})  # fmt: skip
    h["grants"].append(grant("g9", "u-new"))
    v = access.view(a_read(h), [], {"c1": "oidc:"}, NOW)
    assert by_key(v)["u:u-new"]["status"] == "unknown" and "u:u-new" not in v["leavers"]


def test_an_email_two_people_share_matches_nobody():
    h = hub()
    h["directory"]["people"].append(person("oid-bo2", "bo@x.io", name="Bo too"))
    v = access.view(a_read(h), [], {"c1": "oidc:"}, NOW)
    assert "oidc:bo@x.io" in {r["subject"]["name"] for r in v["unmatched"]}


def test_a_leaver_is_a_blocker_naming_what_they_reach():
    v = access.view(a_read(), [], {"c1": "oidc:"}, NOW)
    a1 = access.results(v, [], NOW)[0]
    assert (a1["check"], a1["severity"], a1["status"]) == ("A1", "blocker", "fail")
    assert "Bo (disabled in the directory) still reaches ClusterRole edit in dev" in a1["found"]
    assert "Dan (gone from the directory) still reaches Viewer on compliance" in a1["found"]


def test_links_and_marks_are_the_admins_word():
    links = [
        Link(area="cluster:c1", subject="User:eve@x.io", person="d:oid-ana", service=False, reason="her old login", by="u-ada", at=NOW),
        Link(area="people", subject="u:u-dan", person=None, service=False, reason="contractor, kept", by="u-ada", at=NOW),
    ]  # fmt: skip
    v = access.view(a_read(), links, {"c1": "oidc:"}, NOW)
    assert v["unmatched"] == [] and v["leavers"] == ["d:oid-bo"]
    eve = next(r for r in by_key(v)["d:oid-ana"]["rows"] if r["subject"]["name"] == "eve@x.io")
    assert eve["match"] == "link" and eve["link"]["reason"] == "her old login"
    assert by_key(v)["u:u-dan"]["marked"]["reason"] == "contractor, kept"


def test_a_cut_old_or_missing_read_never_passes():
    nobody = hub(users=[], grants=[], tokens=[])
    nobody["directory"]["people"] = []
    whole = access.view(a_read(nobody, {"c1": cluster()}), [], {}, NOW)
    assert access.results(whole, [], NOW)[0]["status"] == "pass"
    cut = access.view(a_read(nobody, {"c1": cluster(truncated=True)}), [], {}, NOW)
    assert "only part of the list" in access.results(cut, [], NOW)[0]["found"]
    old = access.view(a_read(nobody, {}, (NOW - timedelta(days=3)).isoformat()), [], {}, NOW)
    assert access.results(old, [], NOW)[0]["status"] == "unread"
    old_directory = hub(users=[], grants=[], tokens=[])
    old_directory["directory"]["read_at"] = (NOW - timedelta(days=3)).isoformat()
    v = access.view(a_read(old_directory, {}), [], {}, NOW)
    assert access.results(v, [], NOW)[0]["status"] == "unread"
    no_directory = access.view(a_read(hub(directory=None), {}), [], {}, NOW)
    assert "no directory read" in access.results(no_directory, [], NOW)[0]["found"]
    assert by_key(no_directory)["u:u-dan"]["status"] == "unknown"  # never "gone" without a read
    failed = access.view(
        a_read(nobody, {"c1": {"name": "prod", "error": "Not allowed."}}), [], {}, NOW
    )
    a2 = [r for r in access.results(failed, [], NOW) if r["target"] == "cluster:c1"]
    assert a2[0]["status"] == "unread" and access.results(failed, [], NOW)[0]["status"] == "unread"


def test_each_area_needs_a_finished_review_this_quarter():
    v = access.view(a_read(), [], {"c1": "oidc:"}, NOW)

    def a2(reviews):
        return {r["target"]: r["status"] for r in access.results(v, reviews, NOW)[1:]}

    assert a2([]) == {"omnikrux": "fail", "cluster:c1": "fail"}
    recent = Review(id="r1", area="cluster:c1", area_name="prod", reviewer="Ana", started_by="u-ada",
                    started_at=NOW - timedelta(days=10), closed_at=NOW - timedelta(days=5))  # fmt: skip
    old = Review(id="r2", area="omnikrux", area_name="OmniKrux", reviewer="Ana", started_by="u-ada",
                 started_at=NOW - timedelta(days=100), closed_at=NOW - timedelta(days=93))  # fmt: skip
    going = Review(id="r3", area="omnikrux", area_name="OmniKrux", reviewer="Ana", started_by="u-ada",
                   started_at=NOW - timedelta(days=1))  # fmt: skip
    assert a2([recent, old, going]) == {"omnikrux": "fail", "cluster:c1": "pass"}
    cancelled = Review(id="r4", area="omnikrux", area_name="OmniKrux", reviewer="Ana", started_by="u-ada",
                       started_at=NOW - timedelta(days=2), closed_at=NOW, cancelled=True)  # fmt: skip
    assert a2([cancelled])["omnikrux"] == "fail"  # a cancelled review is never one
    empty_but_cut = access.view(a_read(clusters={"c1": cluster(truncated=True)}), [], {}, NOW)
    statuses = {r["target"]: r["status"] for r in access.results(empty_but_cut, [], NOW)[1:]}
    assert statuses["cluster:c1"] == "unread"  # a cut list never shows "nobody to review"


def test_a_removal_counts_once_a_later_whole_read_shows_it_gone():
    key = "b:RoleBinding/dev/devs/User//eve@x.io"
    review = Review(id="r1", area="cluster:c1", area_name="prod", reviewer="Ana", started_by="u-ada",
                    started_at=NOW - timedelta(days=1))  # fmt: skip
    kept = ReviewItem(review_id="r1", key="b:RoleBinding/dev/devs/ServiceAccount/dev/builder", row={},
                      decision="keep", decided_at=NOW - timedelta(hours=2))  # fmt: skip
    removed = ReviewItem(review_id="r1", key=key, row={}, decision="remove", reason="left the team",
                         decided_at=NOW - timedelta(hours=2))  # fmt: skip
    still = access.view(a_read(), [], {"c1": "oidc:"}, NOW)
    access.settle(still, [review], [kept, removed], NOW)
    assert removed.gone_at is None and review.closed_at is None
    without = cluster(binding("devs", ("ServiceAccount", "builder", "dev")))
    cut = access.view(a_read(clusters={"c1": without | {"truncated": True}}), [], {}, NOW)
    access.settle(cut, [review], [kept, removed], NOW)
    assert removed.gone_at is None  # a cut read shows nothing gone
    before = access.view(
        a_read(clusters={"c1": without}, at=(NOW - timedelta(hours=3)).isoformat()), [], {}, NOW
    )
    access.settle(before, [review], [kept, removed], NOW)
    assert removed.gone_at is None  # read before the decision
    back = access.view(a_read(), [], {"c1": "oidc:"}, NOW)
    removed.gone_at = NOW - timedelta(hours=1)
    access.settle(back, [review], [kept, removed], NOW)
    assert removed.gone_at is None and review.closed_at is None  # removed, then given back
    after = access.view(a_read(clusters={"c1": without}), [], {}, NOW)
    access.settle(after, [review], [kept, removed], NOW)
    assert removed.gone_at == NOW and review.closed_at == NOW


def test_a_group_member_is_seen_gone_only_on_a_whole_people_read():
    review = Review(id="r1", area="cluster:c1", area_name="prod", reviewer="Ana", started_by="u-ada",
                    started_at=NOW - timedelta(days=1))  # fmt: skip
    base = "m:b:RoleBinding/dev/devs/Group//oidc:Ops"

    def removed(person):
        return ReviewItem(review_id="r1", key=f"{base}:{person}", row={}, decision="remove",
                          reason="left the team", decided_at=NOW - timedelta(hours=2))  # fmt: skip

    down = access.view(a_read(hub(error="Not responding.")), [], {"c1": "oidc:"}, NOW)
    item = removed("d:oid-ana")
    access.settle(down, [review], [item], NOW)
    assert item.gone_at is None  # the people were not read: nobody left the group
    # Ana was decided on as a plain user, then the directory found her: the same member still
    item = removed("u:u-ana")
    access.settle(access.view(a_read(), [], {"c1": "oidc:"}, NOW), [review], [item], NOW)
    assert item.gone_at is None


def test_a_new_prefix_never_counts_as_a_removal_carried_out():
    review = Review(id="r1", area="cluster:c1", area_name="prod", reviewer="Ana", started_by="u-ada",
                    started_at=NOW - timedelta(days=1))  # fmt: skip
    found = access.view(a_read(), [], {"c1": "oidc:"}, NOW)["_rows"]
    items = [ReviewItem(review_id="r1", key=r["key"], row=r, decision="remove", reason="left the team",
                        decided_at=NOW - timedelta(hours=2)) for r in found if r["key"].startswith("m:") and r["area"] == "cluster:c1"]  # fmt: skip
    assert items
    for prefix in ({}, {"c1": "other:"}):
        access.settle(access.view(a_read(), [], prefix, NOW), [review], items, NOW)
        assert [i.gone_at for i in items] == [None] * len(items) and review.closed_at is None
    # the cluster moved to a new prefix, so its subjects read other names: nobody lost anything
    moved = json.loads(json.dumps(a_read()["clusters"]).replace("oidc:", "corp:"))
    access.settle(
        access.view(a_read(clusters=moved), [], {"c1": "corp:"}, NOW), [review], items, NOW
    )
    assert [i.gone_at for i in items] == [None] * len(items) and review.closed_at is None
    without = cluster(binding("devs", ("ServiceAccount", "builder", "dev")))
    access.settle(access.view(a_read(clusters={"c1": without}), [], {}, NOW), [review], items, NOW)
    assert [i.gone_at for i in items] == [NOW] * len(items)  # the binding itself is gone


# Through the app


def an_access(comp, **over):
    h = hub(**over)
    h["directory"]["read_at"] = datetime.now(UTC).isoformat()
    comp.hub.access = h
    comp.hub.clusters = [{"id": "c1", "name": "prod"}]
    comp.hub.bindings = {"c1": PROD | {"read_at": datetime.now(UTC).isoformat()}}


async def test_who_sees_the_access_area(comp, app_for):
    an_access(comp)
    assert (await (await app_for()).post("/api/compliance/scans")).status_code == 200
    for role, code in (
        ("viewer", 403),
        ("member", 403),
        ("operator", 403),
        ("auditor", 200),
        ("admin", 200),
    ):
        assert (await (await app_for(role)).get("/api/compliance/access")).status_code == code, role
    assert (
        await (await app_for("operator")).get("/api/compliance/access/reviews")
    ).status_code == 200
    assert (
        await (await app_for("viewer")).get("/api/compliance/access/reviews")
    ).status_code == 403
    body = {
        "area": "cluster:c1",
        "subject": "User:eve@x.io",
        "person": "d:oid-ana",
        "reason": "her login",
    }
    assert (
        await (await app_for("operator")).post("/api/compliance/access/links", json=body)
    ).status_code == 403
    assert (
        await (await app_for("auditor")).post("/api/compliance/access/links", json=body)
    ).status_code == 403
    view = (await (await app_for("auditor")).get("/api/compliance/access")).json()
    assert "_rows" not in view and {p["key"] for p in view["people"]} >= {"d:oid-ana", "u:u-dan"}
    # read only, as the app itself, through the relay
    assert ("/internal/relay/kubernetes/access/c1", False) in comp.hub.relayed


async def test_an_admin_links_a_subject_and_sets_the_prefix(comp, app_for):
    an_access(comp)
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    assert (
        await admin.put("/api/compliance/access/prefixes/c1", json={"prefix": "oidc:"})
    ).status_code == 204
    assert (
        await admin.put("/api/compliance/access/prefixes/nope", json={"prefix": "x"})
    ).status_code == 404
    found = (await admin.get("/api/compliance/access/people", params={"q": "ana"})).json()
    assert [p["key"] for p in found] == ["d:oid-ana"]
    body = {
        "area": "cluster:c1",
        "subject": "User:eve@x.io",
        "person": "d:oid-ana",
        "reason": "her login",
    }
    assert (await admin.post("/api/compliance/access/links", json=body)).status_code == 204
    bad = body | {"person": None}
    assert (await admin.post("/api/compliance/access/links", json=bad)).status_code == 422
    no_owner = body | {"person": None, "service": True}
    assert (await admin.post("/api/compliance/access/links", json=no_owner)).status_code == 422
    unknown = body | {"subject": "User:nobody"}
    assert (await admin.post("/api/compliance/access/links", json=unknown)).status_code == 404
    stranger = body | {"person": None, "service": True, "owner_id": "u-nobody"}
    assert (await admin.post("/api/compliance/access/links", json=stranger)).status_code == 422
    by_id = body | {"person": None, "service": True, "owner_id": "u-bob"}
    assert (await admin.post("/api/compliance/access/links", json=by_id)).status_code == 204
    view = (await admin.get("/api/compliance/access")).json()
    assert [r["owner"] for r in view["services"] if r["subject"]["name"] == "eve@x.io"] == [
        "Bob Builder"
    ]
    view = (await admin.get("/api/compliance/access")).json()
    assert view["unmatched"] == [] and "d:oid-bo" in view["leavers"]
    actions = [r["action"] for r in comp.hub.audit]
    assert actions.count("compliance_access_link") == 2 and "compliance_access_prefix" in actions


async def test_a_review_runs_from_start_to_evidence(comp, app_for):
    grants = [grant("g1", "u-ana"), grant("g3", "u-dan", "compliance", "viewer")]
    an_access(comp, grants=grants + [grant("g9", "u-zed", "compliance", "admin")], tokens=[])
    admin = await app_for()
    scanned = (await admin.post("/api/compliance/scans")).json()
    a1 = next(r for r in scanned["issues"] if r["check"] == "A1")
    assert a1["status"] == "fail" and "Dan" in a1["found"]
    operator = await app_for("operator")
    nobody = {"area": "omnikrux", "reviewer": "who@x.io"}
    assert (await operator.post("/api/compliance/access/reviews", json=nobody)).status_code == 422
    start = {"area": "omnikrux", "reviewer": "ANA@x.io"}
    review = (await operator.post("/api/compliance/access/reviews", json=start)).json()
    assert review["items"] == 4 and review["reviewer"] == "ana@x.io"  # Ana, Dan, Zed, break-glass
    assert (await operator.post("/api/compliance/access/reviews", json=start)).status_code == 409
    member = await app_for("member", "ana@x.io")
    mine = (await member.get("/api/compliance/me/reviews")).json()
    assert [r["id"] for r in mine] == [review["id"]]
    keys = {i["row"]["subject"]["name"]: i["key"] for i in mine[0]["rows"]}
    decide = f"/api/compliance/me/reviews/{review['id']}/decide"
    no_reason = {"key": keys["Dan"], "decision": "remove"}
    assert (await member.post(decide, json=no_reason)).status_code == 422
    always = {"key": keys["admin"], "decision": "remove", "reason": "nobody uses it"}
    assert (await member.post(decide, json=always)).status_code == 409
    # Ana's own grant: the starter has no email, so it goes to an Admin, never to her
    ana = next(i for i in mine[0]["rows"] if i["key"] == keys["Ana"])
    assert ana["decider"] == "admin" and not ana["mine"]
    own = await member.post(decide, json={"key": keys["Ana"], "decision": "keep"})
    assert (
        own.status_code == 403
        and "an Admin on Compliance decides it" in own.json()["detail"]["message"]
    )
    for name, decision in (("admin", "keep"), ("Dan", "remove"), ("Zed", "keep")):
        body = {"key": keys[name], "decision": decision, "reason": "left in June"}
        assert (await member.post(decide, json=body)).status_code == 204
    detail = f"/api/compliance/access/reviews/{review['id']}"
    auditor = await app_for("auditor")
    assert (await auditor.get(detail)).json()["closed_at"] is None  # Ana's grant is undecided
    routed = (await admin.get("/api/compliance/me/reviews")).json()
    assert [[i["key"] for i in r["rows"]] for r in routed] == [[keys["Ana"]]]
    body = {"key": keys["Ana"], "decision": "keep"}
    assert (await admin.post(decide, json=body)).status_code == 204
    assert (await operator.get(detail)).status_code == 403  # the items are for Auditors
    status = (await auditor.get(detail)).json()
    assert status["closed_at"] is None and status["removed"] == 1 and status["gone"] == 0
    # the grant is removed in the hub, then the next read shows it gone
    comp.hub.access["grants"] = [grant("g1", "u-ana"), grant("g9", "u-zed", "compliance", "admin")]
    again = (await admin.post("/api/compliance/scans")).json()
    status = (await auditor.get(detail)).json()
    assert status["closed_at"] and status["gone"] == 1
    a2 = next(
        r for r in again["passed"] if r["check"] == "A2" and r["title"].startswith("OmniKrux")
    )
    assert "Reviewed by ana@x.io" in a2["found"]
    assert (await member.get("/api/compliance/me/reviews")).json() == []
    actions = [r["action"] for r in comp.hub.audit]
    assert actions.count("compliance_review_decide") == 4 and "compliance_review_start" in actions
    kept = (await admin.get(f"/api/compliance/scans/{again['scan']['id']}")).json()["facts"][
        "access_area"
    ]
    assert kept["leavers"] == [] and {r["key"] for r in kept["rows"]} >= {"g:g1"}


async def test_an_item_about_the_reviewers_own_access_goes_to_the_starter(comp, app_for):
    an_access(comp)
    await (await app_for()).post("/api/compliance/scans")
    starter = await app_for("operator", "op@x.io", "u-op")
    start = {"area": "omnikrux", "reviewer": "ana@x.io"}
    review = (await starter.post("/api/compliance/access/reviews", json=start)).json()
    decide = f"/api/compliance/me/reviews/{review['id']}/decide"
    ana = await app_for("admin", "ana@x.io", "u-ana")  # an Admin, still never her own grants
    rows = {i["key"]: i for i in (await ana.get("/api/compliance/me/reviews")).json()[0]["rows"]}
    # her grant, the group grant she holds through g-ops and her membership row go to the starter
    own = {"g:g1", "g:g2", "m:g2:d:oid-ana"}
    assert {k for k, i in rows.items() if i["decider"]} == own
    assert rows["g:g1"]["decider"] == "op@x.io" and rows["g:g3"]["mine"]
    for key in ("g:g1", "g:g2"):
        refused = await ana.post(decide, json={"key": key, "decision": "keep"})
        assert (
            refused.status_code == 403
            and "op@x.io decides it" in refused.json()["detail"]["message"]
        )
    # an Admin may not take it either: it is routed to the starter by name
    admin = await app_for()
    assert (await admin.post(decide, json={"key": "g:g1", "decision": "keep"})).status_code == 404
    mine = (await starter.get("/api/compliance/me/reviews")).json()
    assert [{i["key"] for i in r["rows"]} for r in mine] == [own]
    assert (await starter.post(decide, json={"key": "g:g3", "decision": "keep"})).status_code == 404
    assert (await starter.post(decide, json={"key": "g:g1", "decision": "keep"})).status_code == 204
    audit = next(r for r in comp.hub.audit if r["action"] == "compliance_review_decide")
    assert audit["details"]["decider"] == "op@x.io"


async def test_a_starter_reviewing_themself_sends_their_items_to_an_admin(comp, app_for):
    an_access(comp)
    await (await app_for()).post("/api/compliance/scans")
    ana = await app_for("admin", "ana@x.io", "u-ana")
    start = {"area": "omnikrux", "reviewer": "ana@x.io"}
    review = (await ana.post("/api/compliance/access/reviews", json=start)).json()
    rows = {i["key"]: i for i in (await ana.get("/api/compliance/me/reviews")).json()[0]["rows"]}
    assert rows["g:g1"]["decider"] == "admin" and not rows["g:g1"]["mine"]
    decide = f"/api/compliance/me/reviews/{review['id']}/decide"
    assert (await ana.post(decide, json={"key": "g:g1", "decision": "keep"})).status_code == 403
    viewer = await app_for("viewer", "zed@x.io", "u-zed")  # not an Admin
    assert (await viewer.post(decide, json={"key": "g:g1", "decision": "keep"})).status_code == 404
    other = await app_for("admin", "zed@x.io", "u-zed")
    assert (await other.post(decide, json={"key": "g:g1", "decision": "keep"})).status_code == 204


async def test_owned_access_counts_as_own_break_glass_never_decides_old_reviews_refuse(
    comp, app_for
):
    from omnikrux.security.identity import HEADER, Grant, Identity

    tokens = [{"id": "t1", "name": "ci", "created_by": "ana@x.io", "revoked_at": None,
               "grants": [{"app": "kubernetes", "role": "operator", "scope": None}]}]  # fmt: skip
    an_access(comp, tokens=tokens)
    await (await app_for()).post("/api/compliance/scans")
    ana = await app_for("admin", "ana@x.io", "u-ana")
    start = {"area": "omnikrux", "reviewer": "ana@x.io"}
    review = (await ana.post("/api/compliance/access/reviews", json=start)).json()
    decide = f"/api/compliance/me/reviews/{review['id']}/decide"
    rows = {i["key"]: i for i in (await ana.get("/api/compliance/me/reviews")).json()[0]["rows"]}
    token = next(k for k in rows if k.startswith("t:t1:"))
    assert rows[token]["decider"] == "admin"  # the token she made is her own access
    assert (await ana.post(decide, json={"key": token, "decision": "keep"})).status_code == 403
    glass = await app_for()
    glass.headers[HEADER] = Identity(
        "user", "u-bg", "admin", "admin", "break_glass", (Grant("admin", "compliance"),), None
    ).encode()
    assert (await glass.post(decide, json={"key": token, "decision": "keep"})).status_code == 404
    async with comp.app.state.sessionmaker() as session:  # as if started before g0005
        item = await session.get(ReviewItem, (review["id"], "g:g3"))
        item.not_by = None
        await session.commit()
    old = await ana.post(decide, json={"key": "g:g3", "decision": "keep"})
    assert old.status_code == 409 and "start it again" in old.json()["detail"]["message"]


async def test_a1_and_a2_pass_only_from_the_read_never_by_hand(comp, app_for):
    an_access(comp)
    admin = await app_for()
    scanned = (await admin.post("/api/compliance/scans")).json()
    for check in ("A1", "A2"):
        found = next(r for r in scanned["issues"] if r["check"] == check)
        body = {"check": check, "target": found.get("target")}
        task = (await admin.post("/api/compliance/tasks", json=body)).json()
        refused = await admin.post(
            f"/api/compliance/tasks/{task['id']}/attest", json={"note": "done"}
        )
        assert refused.status_code == 409 and refused.json()["detail"]["code"] == "not_attestable"
    again = (await admin.post("/api/compliance/scans")).json()
    assert {"A1", "A2"} <= {r["check"] for r in again["issues"]}
    assert not {"A1", "A2"} & {r["check"] for r in again["passed"]}


async def test_a_reviewer_sees_only_their_own_reviews(comp, app_for):
    an_access(comp)
    await (await app_for()).post("/api/compliance/scans")
    operator = await app_for("operator")
    review = (
        await operator.post(
            "/api/compliance/access/reviews", json={"area": "omnikrux", "reviewer": "ana@x.io"}
        )
    ).json()
    for member in (await app_for("member"), await app_for("member", "dan@x.io")):
        assert (await member.get("/api/compliance/me/reviews")).json() == []
        body = {"key": "g:g1", "decision": "keep"}
        assert (
            await member.post(f"/api/compliance/me/reviews/{review['id']}/decide", json=body)
        ).status_code == 404


async def test_an_operator_cancels_a_review_that_cannot_finish(comp, app_for):
    an_access(comp)
    await (await app_for()).post("/api/compliance/scans")
    operator = await app_for("operator")
    start = {"area": "omnikrux", "reviewer": "ana@x.io"}
    review = (await operator.post("/api/compliance/access/reviews", json=start)).json()
    cancel = f"/api/compliance/access/reviews/{review['id']}/cancel"
    assert (
        await (await app_for("auditor")).post(cancel, json={"reason": "she left"})
    ).status_code == 403
    assert (await operator.post(cancel, json={"reason": ""})).status_code == 422
    assert (await operator.post(cancel, json={"reason": "she left"})).status_code == 204
    listed = (await operator.get("/api/compliance/access/reviews")).json()["reviews"]
    assert listed[0]["cancelled"] and listed[0]["closed_at"]
    assert (
        await (await app_for("member", "ana@x.io")).get("/api/compliance/me/reviews")
    ).json() == []
    # a new review of the area may start, and the cancelled one never counts
    assert (await operator.post("/api/compliance/access/reviews", json=start)).status_code == 201
    assert "compliance_review_cancel" in [r["action"] for r in comp.hub.audit]


async def test_a_review_nobody_may_decide_is_refused(comp, app_for):
    # Ana is the reviewer and the only Admin on Compliance: nobody may decide her own grant
    an_access(comp, grants=[grant("g1", "u-ana"), grant("g8", "u-ana", "compliance", "admin")])
    await (await app_for()).post("/api/compliance/scans")
    operator = await app_for("operator")  # no email: her items go to an Admin
    start = {"area": "omnikrux", "reviewer": "ana@x.io"}
    refused = await operator.post("/api/compliance/access/reviews", json=start)
    assert refused.status_code == 409 and refused.json()["detail"]["code"] == "nobody_decides"
    assert "Give Admin on Compliance to someone" in refused.json()["detail"]["message"]
    assert (await operator.get("/api/compliance/access/reviews")).json()["reviews"] == []


async def test_linking_an_unmatched_subject_mid_review_reroutes_it_and_undo_restores(comp, app_for):
    an_access(comp)
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    start = {"area": "cluster:c1", "reviewer": "ana@x.io"}
    review = (
        await (await app_for("operator")).post("/api/compliance/access/reviews", json=start)
    ).json()
    key = "b:RoleBinding/dev/devs/User//eve@x.io"
    ana = await app_for("member", "ana@x.io", "u-ana")
    decide = f"/api/compliance/me/reviews/{review['id']}/decide"
    item = lambda rows: next(i for i in rows[0]["rows"] if i["key"] == key)
    eve = item((await ana.get("/api/compliance/me/reviews")).json())
    assert eve["decider"] is None and eve["row"]["person"] is None  # not matched: the reviewer's
    assert (await ana.post(decide, json={"key": key, "decision": "keep"})).status_code == 204

    link = {
        "area": "cluster:c1",
        "subject": "User:eve@x.io",
        "person": "d:oid-ana",
        "reason": "hers",
    }
    assert (await admin.post("/api/compliance/access/links", json=link)).status_code == 204
    audit = [r for r in comp.hub.audit if r["action"] == "compliance_access_link"][-1]
    assert audit["details"]["reviews"] == [f"{review['id']}/{key}"]
    eve = item((await ana.get("/api/compliance/me/reviews")).json())
    # now her own access: her decision is cleared and an Admin it is not about decides
    assert eve["decider"] == "admin" and eve["decision"] is None and eve["row"]["person"]
    refused = await ana.post(decide, json={"key": key, "decision": "keep"})
    assert refused.status_code == 403

    gone = "/api/compliance/access/links?area=cluster:c1&subject=User:eve@x.io"
    assert (await (await app_for("operator")).delete(gone)).status_code == 403
    assert (await admin.delete(gone)).status_code == 204
    assert (await admin.delete(gone)).status_code == 404
    undo = [r for r in comp.hub.audit if r["action"] == "compliance_access_unlink"]
    assert len(undo) == 1 and undo[0]["details"]["person"] == "d:oid-ana"
    assert undo[0]["details"]["reviews"] == [f"{review['id']}/{key}"]
    eve = item((await ana.get("/api/compliance/me/reviews")).json())
    assert eve["decider"] is None and eve["row"]["person"] is None
    assert (await ana.post(decide, json={"key": key, "decision": "keep"})).status_code == 204


async def test_only_an_auditor_or_admin_reviews_an_area_themself(comp, app_for):
    an_access(comp)
    await (await app_for()).post("/api/compliance/scans")
    start = {"area": "omnikrux", "reviewer": "ANA@x.io"}
    ana = await app_for("operator", "ana@x.io", "u-ana")
    refused = await ana.post("/api/compliance/access/reviews", json=start)
    assert refused.status_code == 403
    assert "review an area themself" in refused.json()["detail"]["message"]
    other = await app_for("operator", "op@x.io", "u-op")
    review = await other.post("/api/compliance/access/reviews", json=start)
    assert review.status_code == 201
    cancel = f"/api/compliance/access/reviews/{review.json()['id']}/cancel"
    assert (await other.post(cancel, json={"reason": "again"})).status_code == 204
    admin = await app_for("admin", "ana@x.io", "u-ana")
    assert (await admin.post("/api/compliance/access/reviews", json=start)).status_code == 201


async def test_a_new_prefix_reroutes_the_open_items_of_its_cluster(comp, app_for):
    an_access(comp)
    named = comp.hub.bindings["c1"]["items"]
    comp.hub.bindings["c1"]["items"] = [*named, binding("sso", ("User", "oidc:ana@x.io", None))]
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    start = {"area": "cluster:c1", "reviewer": "ana@x.io"}
    review = (
        await (await app_for("operator")).post("/api/compliance/access/reviews", json=start)
    ).json()
    ana = await app_for("member", "ana@x.io", "u-ana")
    key = next(
        i["key"]
        for i in (await ana.get("/api/compliance/me/reviews")).json()[0]["rows"]
        if i["row"]["subject"]["name"] == "oidc:ana@x.io"
    )
    decide = f"/api/compliance/me/reviews/{review['id']}/decide"
    assert (await ana.post(decide, json={"key": key, "decision": "keep"})).status_code == 204

    prefix = "/api/compliance/access/prefixes/c1"
    assert (await admin.put(prefix, json={"prefix": "oidc:"})).status_code == 204
    audit = [r for r in comp.hub.audit if r["action"] == "compliance_access_prefix"][-1]
    moved = audit["details"]["reviews"]  # only the prefixed subjects, nothing that stayed as it was
    assert f"{review['id']}/{key}" in moved and all("//oidc:" in m for m in moved)
    rows = (await ana.get("/api/compliance/me/reviews")).json()[0]["rows"]
    item = next(i for i in rows if i["key"] == key)
    assert item["decider"] == "admin" and item["decision"] is None
    refused = await ana.post(decide, json={"key": key, "decision": "keep"})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "own_access"


async def test_a_prefix_waits_for_a_whole_read_and_records_a_short_list(comp, app_for):
    an_access(comp)
    c1 = comp.hub.bindings["c1"]
    many = [binding(f"sso-{n}", ("User", "oidc:ana@x.io", None)) for n in range(60)]
    comp.hub.bindings["c1"] = c1 | {"items": many}
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    start = {"area": "cluster:c1", "reviewer": "ana@x.io"}
    operator = await app_for("operator")
    assert (await operator.post("/api/compliance/access/reviews", json=start)).status_code == 201
    prefix = "/api/compliance/access/prefixes/c1"
    for bad in ({"error": "not reachable"}, c1 | {"items": many[:1], "truncated": True}):
        comp.hub.bindings["c1"] = bad
        await admin.post("/api/compliance/scans")
        refused = await admin.put(prefix, json={"prefix": "oidc:"})
        assert refused.status_code == 409 and refused.json()["detail"]["code"] == "not_whole"
    comp.hub.bindings["c1"] = c1 | {"items": many}
    await admin.post("/api/compliance/scans")
    assert (await admin.put(prefix, json={"prefix": "oidc:"})).status_code == 204
    details = [r for r in comp.hub.audit if r["action"] == "compliance_access_prefix"][-1][
        "details"
    ]
    assert len(details["reviews"]) == 50 and details["moved"] == 60


async def test_a_starter_who_left_hands_their_items_to_an_admin(comp, app_for):
    an_access(comp)
    comp.hub.access["users"].append({"id": "u-op", "kind": "sso", "name": "Op", "email": "op@x.io", "groups": []})  # fmt: skip
    comp.hub.access["grants"].append(grant("g7", "u-op", "compliance", "operator"))
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    starter = await app_for("operator", "op@x.io", "u-op")
    start = {"area": "omnikrux", "reviewer": "ana@x.io"}
    review = (await starter.post("/api/compliance/access/reviews", json=start)).json()

    async def deciders():
        rows = (await (await app_for("admin", "ana@x.io", "u-ana")).get("/api/compliance/me/reviews")).json()  # fmt: skip
        return {i["key"]: i["decider"] for i in rows[0]["rows"] if i["decider"]}

    assert set((await deciders()).values()) == {"op@x.io"}
    comp.hub.access["grants"].pop()  # no longer an Operator on Compliance
    comp.hub.access["directory"]["read_at"] = "2026-01-01T00:00:00+00:00"  # stale: moves nothing
    await admin.post("/api/compliance/scans")
    assert set((await deciders()).values()) == {"op@x.io"}

    comp.hub.access["directory"]["read_at"] = datetime.now(UTC).isoformat()
    await admin.post("/api/compliance/scans")
    moved = await deciders()
    assert set(moved.values()) == {"admin"}
    scan = [r for r in comp.hub.audit if r["action"] == "compliance_scan"][-1]
    assert sorted(scan["details"]["rerouted"]) == sorted(f"{review['id']}/{k}" for k in moved)
    zed = await app_for("admin", "zed@x.io", "u-zed")
    assert (await zed.post(f"/api/compliance/me/reviews/{review['id']}/decide",
                           json={"key": "g:g1", "decision": "keep"})).status_code == 204  # fmt: skip


async def test_an_admins_decision_on_what_turns_out_their_own_access_is_cleared(comp, app_for):
    an_access(comp)
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    review = (await (await app_for("operator")).post(
        "/api/compliance/access/reviews", json={"area": "omnikrux", "reviewer": "ana@x.io"})).json()  # fmt: skip
    zed = await app_for("admin", "zed@x.io", "u-zed")
    decide = f"/api/compliance/me/reviews/{review['id']}/decide"
    assert (await zed.post(decide, json={"key": "g:g1", "decision": "keep"})).status_code == 204
    # the cluster binding eve@x.io is not Ana's: Zed may keep it as Ana's reviewer would
    key = "b:RoleBinding/dev/devs/User//eve@x.io"
    cluster = (await (await app_for("operator")).post(
        "/api/compliance/access/reviews", json={"area": "cluster:c1", "reviewer": "ana@x.io"})).json()  # fmt: skip
    ana = await app_for("member", "ana@x.io", "u-ana")
    to = f"/api/compliance/me/reviews/{cluster['id']}/decide"
    assert (await ana.post(to, json={"key": key, "decision": "keep"})).status_code == 204
    link = {
        "area": "cluster:c1",
        "subject": "User:eve@x.io",
        "person": "d:oid-ana",
        "reason": "hers",
    }
    assert (await admin.post("/api/compliance/access/links", json=link)).status_code == 204
    # now an Admin keeps it; then a link shows it is Zed's: his decision is cleared
    assert (await zed.post(to, json={"key": key, "decision": "keep"})).status_code == 204
    again = link | {"person": "d:oid-zed", "reason": "his after all"}
    assert (await admin.post("/api/compliance/access/links", json=again)).status_code == 204
    rows = (await zed.get("/api/compliance/me/reviews")).json()
    mine = {r["id"]: r for r in rows}.get(cluster["id"])
    item = next(i for i in (await ana.get("/api/compliance/me/reviews")).json()
                if i["id"] == cluster["id"])["rows"]  # fmt: skip
    eve = next(i for i in item if i["key"] == key)
    assert eve["decision"] is None and eve["decider"] is None  # Zed's, so Ana decides it again
    assert mine is None or all(i["key"] != key for i in mine["rows"])


async def test_a_starter_marked_kept_keeps_their_items_and_counts_as_an_admin(comp, app_for):
    an_access(comp)
    comp.hub.access["users"].append({"id": "u-op", "kind": "sso", "name": "Op", "email": "op@x.io", "groups": []})  # fmt: skip
    comp.hub.access["grants"].append(grant("g7", "u-op", "compliance", "operator"))
    admin = await app_for()
    await admin.post("/api/compliance/scans")
    kept = {"area": "people", "subject": "u:u-op", "reason": "contractor, no directory account"}
    assert (await admin.post("/api/compliance/access/links", json=kept)).status_code == 204
    starter = await app_for("operator", "op@x.io", "u-op")
    start = {"area": "omnikrux", "reviewer": "ana@x.io"}
    review = (await starter.post("/api/compliance/access/reviews", json=start)).json()
    await admin.post("/api/compliance/scans")
    rows = (await starter.get("/api/compliance/me/reviews")).json()
    assert [r["id"] for r in rows] == [review["id"]] and rows[0]["rows"]
    scan = [r for r in comp.hub.audit if r["action"] == "compliance_scan"][-1]
    assert "rerouted" not in scan["details"]


def test_azure_principals_take_their_names_from_the_directory_and_match_by_object_id():
    def entra(pid, type_, person):
        return {"id": f"r-{pid}", "native_id": pid, "name": pid, "type": f"entra:{type_}",
                "person": person, "email": None}  # fmt: skip

    shop = {"id": "az1", "name": "Shop", "provider": "azure", "updated_at": JUST, "error": None,
            "iam": True, "principals": [entra("oid-ana", "user", True), entra("g-ops", "group", False),
                                        entra("oid-new", "user", True), entra("sp-1", "serviceprincipal", False)]}  # fmt: skip
    v = access.view(a_read() | {"cloud": {"accounts": [shop]}}, [], {"c1": "oidc:"}, NOW)
    rows = {r["key"]: r for r in v["_rows"] if r["area"] == "cloud:az1"}
    assert rows["p:r-oid-ana"]["subject"]["name"] == "Ana"
    assert (rows["p:r-oid-ana"]["person"], rows["p:r-oid-ana"]["match"]) == (
        "d:oid-ana",
        "directory id",
    )
    assert rows["p:r-g-ops"]["subject"]["name"] == "Ops"
    # Not in the directory: shown by id, unmatched, never guessed
    assert (
        rows["p:r-oid-new"]["subject"]["name"] == "oid-new"
        and rows["p:r-oid-new"]["person"] is None
    )
    assert rows["p:r-sp-1"]["subject"]["name"] == "sp-1" and rows["p:r-sp-1"]["service"]
