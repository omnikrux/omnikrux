"""What Security tells the hub's Today view: the Fix first list, for people who may open Security."""

import datetime as dt
import re

from omnikrux.hub.across import AttentionAnswer
from omnikrux.secops import evidence
from omnikrux.secops.models import ClusterSummary
from tests.secops.test_evidence import finding


async def seed(sec, *rows):
    async with sec.state.sessionmaker() as session:
        session.add_all(rows)
        await session.commit()


async def ask(app_for, role):
    return await (await app_for(role)).get("/internal/hub/attention")


async def test_a_viewer_gets_open_findings_with_severity_and_link(sec, app_for):
    await seed(
        sec, finding(1, "code", "high"), finding(2, "code", "medium"), finding(3, "code", "low")
    )
    got = await ask(app_for, "viewer")
    assert got.status_code == 200
    body = got.json()
    AttentionAnswer.model_validate(body)
    by = {i["id"]: i for i in body["items"]}
    assert by["finding:f1"]["severity"] == "critical" and by["finding:f1"]["label"] == "Finding"
    assert by["finding:f2"]["severity"] == "warning" and by["finding:f3"]["severity"] == "info"
    assert by["finding:f1"]["link"] == "#/secops/finding/f1"
    assert [i["severity"] for i in body["items"]] == ["critical", "warning", "info"]


async def test_a_cluster_finding_names_its_cluster(sec, app_for):
    live = finding(1, "clusters", "high")
    live.place = "c1/ns/Deployment/web"
    named = ClusterSummary(cluster_id="c1", name="prod-eu", read_at=dt.datetime(2026, 12, 1))
    await seed(sec, live, named)
    (item,) = (await ask(app_for, "viewer")).json()["items"]
    assert item["detail"] == "prod-eu/ns/Deployment/web"


async def test_a_person_without_access_gets_nothing(sec, app_for):
    await seed(sec, finding(1, "code", "critical"))
    got = await ask(app_for, None)
    assert got.status_code == 200 and got.json() == {"items": [], "partial": []}


async def test_related_lists_a_clusters_workloads_and_repositories_findings(sec, app_for):
    from omnikrux.hub.across import RelatedAnswer
    from tests.secops.test_evidence import repo

    live = finding(1, "clusters", "high")
    live.repo_id, live.place, live.title = "cluster:c1", "shop/Deployment/web", "Runs as root"
    other = finding(2, "clusters", "high")
    other.repo_id, other.place = "cluster:c1", "kube-system/Pod/dns"
    elsewhere = finding(3, "clusters", "high")
    elsewhere.repo_id, elsewhere.place = "cluster:c2", "shop/Deployment/web"
    await seed(sec, live, other, elsewhere, finding(4, "code", "high"), repo("r1", "conn", 1))

    async def related(role, **q):
        got = await (await app_for(role)).get("/internal/hub/related", params=q)
        assert got.status_code == 200
        RelatedAnswer.model_validate(got.json())
        return got.json()["items"]

    assert {i["id"] for i in await related("viewer", kind="cluster", cluster="c1")} == {
        "finding:f1",
        "finding:f2",
    }
    [one] = await related(
        "viewer",
        kind="workload",
        cluster="c1",
        namespace="shop",
        name="web",
        workload_kind="Deployment",
    )
    assert (
        one["title"] == "Runs as root"
        and one["link"] == "#/secops/finding/f1"
        and one["group"] == "Findings"
    )
    assert [
        i["id"]
        for i in await related("viewer", kind="namespace", cluster="c1", namespace="kube-system")
    ] == ["finding:f2"]
    assert [i["id"] for i in await related("viewer", kind="repository", url="u")] == ["finding:f4"]
    assert await related(None, kind="cluster", cluster="c1") == []


async def test_search_finds_findings_by_title_or_place(sec, app_for):
    row = finding(1, "code", "high")
    row.title, row.path = "Hardcoded token", "src/Deploy.py"
    await seed(sec, row)
    for q in ("TOKEN", "deploy.py"):
        (item,) = (
            await (await app_for("viewer")).get("/internal/hub/search", params={"q": q})
        ).json()["items"]
        assert item["link"] == "#/secops/finding/f1" and item["group"] == "Findings"
        assert re.fullmatch(r"^#(/|kind=)\S{1,500}$", item["link"])
    nobody = await (await app_for(None)).get("/internal/hub/search", params={"q": "token"})
    assert nobody.json() == {"items": [], "partial": []}


async def test_search_keeps_people_names_from_viewers_but_not_operators(sec, app_for):
    row = finding(1, "identity", "high")
    row.title = "alice@example.com has no MFA"
    await seed(sec, row)
    seen = {}
    for role in ("viewer", "operator"):
        got = await (await app_for(role)).get("/internal/hub/search", params={"q": "alice"})
        seen[role] = len(got.json()["items"])
    assert seen == {"viewer": 0, "operator": 1}


async def test_work_holds_findings_given_to_people_by_role(sec, app_for):
    from omnikrux.hub.across import WorkAnswer

    mine, theirs, none = (
        finding(11, "code", "high"),
        finding(12, "code", "low"),
        finding(13, "code", "low"),
    )
    mine.owner_id, mine.owner = "u-ada", "Ada Admin"
    theirs.owner_id, theirs.owner = "u-bob", "Bob Builder"
    mine.due = dt.date(2030, 1, 3)
    gone = finding(14, "code", "low", status="fixed")
    gone.owner_id, gone.owner, gone.closed_at = "u-ada", "Ada Admin", dt.datetime(2000, 1, 1)
    await seed(sec, mine, theirs, none, gone)
    got = await (await app_for("operator", "u-ada")).get("/internal/hub/work")
    WorkAnswer.model_validate(got.json())
    by = {i["id"]: i for i in got.json()["items"]}
    assert set(by) == {"finding:f11", "finding:f12"}  # no owner: not work; closed long ago: gone
    assert by["finding:f11"]["mine"] and not by["finding:f12"]["mine"]
    assert (
        by["finding:f11"]["due"] == "2030-01-03"
        and by["finding:f11"]["link"] == "#/secops/finding/f11"
    )
    own = (await (await app_for("viewer", "u-bob")).get("/internal/hub/work")).json()["items"]
    assert [i["id"] for i in own] == ["finding:f12"]


async def test_work_matches_an_old_typed_owner_and_names_the_cluster(sec, app_for):
    old = finding(21, "clusters", "high")
    old.owner, old.place = "bob@example.com", "c1/ns/Deployment/web"  # no owner_id yet
    stranger = finding(22, "code", "low")
    stranger.owner = "Platform"
    named = ClusterSummary(cluster_id="c1", name="prod-eu", read_at=dt.datetime(2026, 12, 1))
    await seed(sec, old, stranger, named)
    items = (await (await app_for("operator", "u-ada")).get("/internal/hub/work")).json()["items"]
    (item,) = items  # the one nobody matches is not work for a person
    assert item["owner"] == {"id": "u-bob", "name": "Bob Builder"}
    assert item["detail"] == "prod-eu/ns/Deployment/web"


async def test_work_scrubs_names_in_an_identity_finding_for_a_viewer(sec, app_for):
    f = finding(31, "identity", "high")
    f.owner_id, f.owner = "u-bob", "Bob Builder"
    f.title, f.place = "Admin role for ann@example.com", "ann@example.com"
    await seed(sec, f)
    viewer = (await (await app_for("viewer", "u-bob")).get("/internal/hub/work")).json()["items"]
    assert "@" not in viewer[0]["title"] + viewer[0]["detail"]
    operator = (await (await app_for("operator", "u-bob")).get("/internal/hub/work")).json()
    assert "ann@example.com" in operator["items"][0]["title"]


async def test_related_names_the_cluster(sec, app_for):
    live = finding(1, "clusters", "high")
    live.repo_id, live.place = "cluster:c1", "c1/shop/Deployment/web"
    named = ClusterSummary(cluster_id="c1", name="prod-eu", read_at=dt.datetime(2026, 12, 1))
    await seed(sec, live, named)
    got = await (await app_for("viewer")).get(
        "/internal/hub/related", params={"kind": "cluster", "cluster": "c1"}
    )
    (item,) = got.json()["items"]
    assert item["detail"] == "prod-eu/shop/Deployment/web"


async def test_today_gets_every_critical_beyond_the_fix_first_list(sec, app_for):
    await seed(sec, *[finding(i, "code", "critical") for i in range(1, 9)])
    got = await ask(app_for, "viewer")
    items = got.json()["items"]
    assert [i["severity"] for i in items] == ["critical"] * 8


async def test_the_cap_keeps_the_top_of_fix_first_however_old(sec, app_for, monkeypatch):
    real = evidence.ranked

    async def oldest_first(request):
        rows = list((await real(request))[0])
        top = min(rows, key=lambda r: r["first_seen"])
        return ([top, *[r for r in rows if r is not top]], None)

    monkeypatch.setattr(evidence, "ranked", oldest_first)
    await seed(sec, *[finding(i, "code", "critical", days=i) for i in range(1, 56)])
    got = (await ask(app_for, "viewer")).json()
    assert len(got["items"]) == 50
    assert "#/secops/finding/f55" in [i["link"] for i in got["items"]]
    assert got["partial"] == [{"name": "Security", "why": "Only the first 50 of 55 are shown."}]


async def test_attention_says_who_has_a_finding_only_to_who_may_see_the_name(sec, app_for):
    mine, theirs, free, typed = (finding(n, "code", "critical") for n in (31, 32, 33, 34))
    mine.owner_id, mine.owner = "u-ada", "Ada Admin"
    theirs.owner_id, theirs.owner = "u-bob", "Bob Builder"
    typed.owner = "Platform team"
    await seed(sec, mine, theirs, free, typed)

    async def rows(role, **params):
        client = await app_for(role, "u-ada")
        got = (await client.get("/internal/hub/attention", params=params)).json()
        AttentionAnswer.model_validate(got)
        return {
            i["id"][8:]: (i.get("can_own"), (i.get("owner") or {}).get("name"))
            for i in got["items"]
        }

    assert set((await rows("operator")).values()) == {(None, None)}  # an older hub
    assert await rows("operator", owners="1") == {
        "f31": (True, "Ada Admin"),
        "f32": (True, "Bob Builder"),
        "f33": (True, None),
        "f34": (None, None),
    }
    # a Viewer sees their own name and "nobody", never someone else's
    assert await rows("viewer", owners="1") == {
        "f31": (True, "Ada Admin"),
        "f32": (None, None),
        "f33": (True, None),
        "f34": (None, None),
    }
