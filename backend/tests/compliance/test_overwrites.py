"""A save never silently replaces what someone else saved (X150a): records, policies, publish, grants."""

import asyncio

from omnikrux.compliance import documents
from tests.compliance.test_access import an_access, grant
from tests.compliance.test_isms import RISK, facts

PATH = "/api/compliance/records/risk"
POLICY = "/api/compliance/policies/access-control"


async def test_a_stale_record_save_is_refused_and_the_first_work_stays(comp, app_for):
    admin = await app_for("admin")
    made = (await admin.post(PATH, json={"fields": RISK})).json()
    one = f"{PATH}/{made['id']}"
    first = await admin.put(
        one, json={"fields": RISK | {"status": "closed"}, "version": made["version"]}
    )
    assert first.status_code == 200 and first.json()["version"] != made["version"]
    late = await admin.put(one, json={"fields": RISK | {"owner": "Bo"}, "version": made["version"]})
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "changed")
    [kept] = (await admin.get(PATH)).json()
    assert kept["fields"]["status"] == "closed" and kept["fields"]["owner"] == "Ada"
    saved = [a for a in comp.hub.audit if a["action"] == "compliance_record_save"]
    assert len(saved) == 2  # the add and the first change, none for the refused one
    # the same content with an old stamp is fine, and scripts without a version still work
    same = await admin.put(one, json={"fields": kept["fields"], "version": kept["version"]})
    assert same.status_code == 200
    assert (await admin.put(one, json={"fields": RISK})).status_code == 200


async def test_two_record_saves_at_once_one_wins(comp, app_for):
    admin = await app_for("admin")
    made = (await admin.post(PATH, json={"fields": RISK})).json()
    one = f"{PATH}/{made['id']}"
    a, b = await asyncio.gather(
        admin.put(one, json={"fields": RISK | {"owner": "A"}, "version": made["version"]}),
        admin.put(one, json={"fields": RISK | {"owner": "B"}, "version": made["version"]}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


async def test_a_stale_policy_save_and_publish_are_refused(comp, app_for):
    facts(comp)
    admin = await app_for("admin")
    read = lambda: admin.get("/api/compliance/policies")

    async def mine():
        return next(p for p in (await read()).json()["policies"] if p["id"] == "access-control")

    opened = (await mine())["stamp"]
    ok = await admin.put(POLICY, json={"draft": "Acme gives the least access.", "stamp": opened})
    assert ok.status_code == 200
    late = await admin.put(POLICY, json={"draft": "Other text", "stamp": opened})
    assert (late.status_code, late.json()["detail"]["code"]) == (409, "changed")
    assert (await mine())["draft"] == "Acme gives the least access."
    # a stale tab must not publish a draft its person never saw
    stale = await admin.post(f"{POLICY}/publish", json={"stamp": opened})
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "changed"
    fresh = (await mine())["stamp"]
    assert (await admin.post(f"{POLICY}/publish", json={"stamp": fresh})).json()["version"] == 1
    # a refresh of the list moves nothing: the stamp is of stored values only
    assert (await mine())["stamp"] == fresh
    assert documents.POLICIES  # the library policy had no row before the first save


async def test_two_policy_saves_at_once_one_wins(comp, app_for):
    facts(comp)
    admin = await app_for("admin")
    out = (await admin.get("/api/compliance/policies")).json()["policies"]
    stamp = next(p for p in out if p["id"] == "access-control")["stamp"]
    a, b = await asyncio.gather(
        admin.put(POLICY, json={"draft": "A", "stamp": stamp}),
        admin.put(POLICY, json={"draft": "B", "stamp": stamp}),
    )
    assert sorted([a.status_code, b.status_code]) == [200, 409]


async def test_a_grant_removed_since_the_read_is_listed_as_removed(comp, app_for):
    an_access(
        comp, grants=[grant("g1", "u-ana"), grant("g2", "u-dan", "compliance", "viewer")], tokens=[]
    )
    admin = await app_for("admin")
    await admin.post("/api/compliance/scans")
    comp.hub.access["grants"] = [grant("g2", "u-dan", "compliance", "viewer")]

    def rows(view):
        found = [r for p in view["people"] for r in p["rows"]] + view.get("loose", [])
        return {r["key"]: r.get("removed", False) for r in found if r["revoke"].get("grant")}

    view = (await admin.get("/api/compliance/access")).json()
    assert rows(view) == {"g:g1": True, "g:g2": False}
