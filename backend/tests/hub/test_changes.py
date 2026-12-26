"""X244: the hub's store of seen changes, who may read which, and never a gap shown as quiet."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import func, select

from omnikrux.audit.models import AuditRecord
from omnikrux.clusters.registry import SOURCE_UPLOAD
from omnikrux.hub import changes as store
from omnikrux.hub.models import SeenChange, WatchSpan
from omnikrux.security.identity import Grant
from tests.clusters.test_kubeconfig import kc
from tests.hub.test_my_tokens import person
from tests.hub.test_read_tokens import bearer, read_token, refused

NOW = datetime.now(UTC)


@pytest.fixture(autouse=True)
def _now(monkeypatch):
    """Now for each test: the module can be read long before it, in a full run."""
    monkeypatch.setitem(globals(), "NOW", datetime.now(UTC).replace(microsecond=123456))


def ago(**delta) -> datetime:
    return NOW - timedelta(**delta)


def when(text: str) -> datetime:
    return datetime.fromisoformat(text)


def change(key="k1", at=None, **extra) -> dict:
    return {
        "key": key,
        "at": (at or ago(minutes=1)).isoformat(),
        "action": "changed",
        "kind": "Deployment",
        "namespace": "shop",
        "name": "web",
        "by": "kubectl",
        "what": [{"field": "image of web", "before": "web:1.4", "after": "web:1.5"}],
    } | extra


def send(hub, *changes, app="kubernetes", place="c1", kind="cluster", **watch):
    """A report as an app sends it; `watch` overrides its times and state."""
    watch = {"state": "watching", "since": ago(hours=1), "at": NOW} | watch
    return hub.internal(
        "POST",
        "/internal/changes",
        app=app,
        json={
            "place": {"kind": kind, "id": place, "name": f"name of {place}"},
            "watch": {k: v.isoformat() if isinstance(v, datetime) else v for k, v in watch.items()},
            "changes": list(changes),
        },
    )


def stored(hub, *changes, **options) -> int:
    answer = send(hub, *changes, **options)
    assert answer.status_code == 200, answer.text
    return answer.json()["stored"]


def read(hub, **params) -> dict:
    answer = hub.get("/api/changes", params=params)
    assert answer.status_code == 200, answer.text
    return answer.json()


def names(answer: dict) -> list[str]:
    return [c["name"] for c in answer["changes"]]


def add(hub, *rows) -> None:
    async def work():
        async with hub.app.state.sessionmaker() as session:
            session.add_all(rows)
            await session.commit()

    hub.run(work())


def count(hub, model=SeenChange) -> int:
    async def work():
        async with hub.app.state.sessionmaker() as session:
            return await session.scalar(select(func.count()).select_from(model))

    return hub.run(work())


def record(hub, started=None, finished=None, **extra) -> int:
    """An audit record as the action pipeline leaves it; its id."""
    started = started or ago(minutes=1)
    row = AuditRecord(
        **{
            "started_at": started,
            "finished_at": finished or started,
            "actor": "ada",
            "action": "edit",
            "app": "kubernetes",
            "cluster_id": "c1",
            "cluster_name": "prod",
            "provider": "kind",
            "namespace": "shop",
            "kind": "deployments.apps",
            "name": "web",
            "outcome": "succeeded",
        }
        | extra
    )
    add(hub, row)
    return row.id


@pytest.fixture
def clusters(hub) -> list[str]:
    """Two clusters the hub knows."""
    servers = [
        ("one", "https://203.0.113.10:6443", None),
        ("two", "https://203.0.113.11:6443", None),
    ]
    infos = hub.run(
        hub.app.state.registry.upsert_from_kubeconfig(
            kc(servers), rewrite_loopback=False, source=SOURCE_UPLOAD
        )
    )
    return [c.id for c in sorted(infos, key=lambda c: c.name)]


# The store


def test_a_report_is_stored_once_and_read_back(hub, clusters):
    here, there = clusters
    assert stored(hub, change(), change(), change("k2", name="api"), place=here) == 2
    assert stored(hub, change(), place=here) == 0
    assert stored(hub, change(), place=there) == 1  # a key counts per place

    answer = read(hub, place=here)
    assert (answer["audit"], answer["keep_days"], answer["next_before"]) == ("included", 90, None)
    seen = next(c for c in answer["changes"] if c["name"] == "web")
    assert seen.pop("id").startswith("s") and when(seen.pop("at")) == ago(minutes=1)
    assert seen == {
        "source": "seen",
        "after": None,
        "action": "changed",
        "place": {"kind": "cluster", "id": here, "name": f"name of {here}"},
        "kind": "Deployment",
        "namespace": "shop",
        "name": "web",
        "by": "kubectl",
        "what": [{"field": "image of web", "before": "web:1.4", "after": "web:1.5"}],
        "record": None,
    }
    (place,) = answer["places"]
    assert place["state"] == "watching" and place["gaps"] == []
    assert when(place["first"]) == ago(hours=1)


@pytest.mark.parametrize(
    ("app", "kind", "status"),
    [
        ("kubernetes", "cluster", 200),
        ("infra", "environment", 200),
        ("monitoring", "server", 200),
        ("kubernetes", "environment", 403),
        ("infra", "cluster", 403),
        ("monitoring", "cluster", 403),
        ("email", "cluster", 403),
    ],
)
def test_an_app_reports_only_its_own_kind_of_place(hub, app, kind, status):
    answer = send(hub, change(), app=app, kind=kind)
    assert answer.status_code == status
    assert count(hub) == count(hub, WatchSpan) == (1 if status == 200 else 0)
    if status == 403:
        assert answer.json()["detail"]["code"] == "not_your_app"


def test_every_limit_is_refused_just_above_it(hub):
    entry = {"field": "image", "before": None, "after": None}

    def taken(*changes, **watch) -> bool:
        status = send(hub, *changes, **watch).status_code
        assert status in (200, 422)
        return status == 200

    for field, limit in (("key", 200), ("by", 100)):
        assert taken(change(**{field: "x" * limit}))
        assert not taken(change(**{field: "x" * (limit + 1)}))
    for field, limit in (("field", 200), ("before", 300), ("after", 300)):
        assert taken(change(what=[entry | {field: "x" * limit}]))
        assert not taken(change(what=[entry | {field: "x" * (limit + 1)}]))
    assert taken(change(what=[entry] * 20)) and not taken(change(what=[entry] * 21))
    assert taken(*(change(f"n{i}") for i in range(500)))
    assert not taken(*(change(f"n{i}") for i in range(501)))
    assert taken(blind=["Secrets"] * 30) and not taken(blind=["Secrets"] * 31)
    assert taken(state="not_watching", why="x" * 300)
    assert not taken(state="not_watching", why="x" * 301)


@pytest.mark.parametrize(
    "watch",
    [
        {"state": "resting"},
        {"state": "not_watching"},  # no reason
        {"at": NOW + timedelta(hours=1)},  # time nobody watched yet
        {"since": NOW, "at": ago(minutes=1)},
        {"at": "2026-12-26T10:00:00"},  # no zone
        {"since": "0001-01-01T00:00:00+14:00"},  # no such time in UTC
    ],
)
def test_a_watch_that_cannot_be_true_is_refused(hub, watch):
    assert send(hub, **watch).status_code == 422


def test_a_change_that_cannot_be_true_is_refused(hub):
    assert send(hub, change(action="moved")).status_code == 422
    assert send(hub, change(at=NOW + timedelta(hours=1))).status_code == 422
    assert send(hub, change(after=NOW.isoformat())).status_code == 422


# Where the knowledge ends


def test_a_new_watch_makes_a_gap_of_the_time_between(hub, clusters):
    """Review Focus 1: the app was down for ten minutes, so those minutes are not quiet."""
    here = clusters[0]
    stored(hub, place=here, since=ago(hours=3), at=ago(hours=2))
    stored(hub, place=here, since=ago(hours=3), at=ago(hours=1))  # the same one, longer
    stored(hub, place=here, since=ago(minutes=50))
    (place,) = read(hub, place=here)["places"]
    (gap,) = place["gaps"]
    assert (when(gap["from"]), when(gap["to"])) == (ago(hours=1), ago(minutes=50))
    assert gap["why"] is None and place["state"] == "watching"
    # Only a gap that touches the asked window is told, and a window may start inside one.
    assert read(hub, place=here, since=ago(minutes=40).isoformat())["places"][0]["gaps"] == []
    inside = read(hub, place=here, since=ago(minutes=55).isoformat())["places"][0]
    assert inside["gaps"] == [gap]


def test_an_outage_says_why_and_one_still_open_ends_now(hub, clusters):
    here = clusters[0]
    stored(hub, place=here, since=ago(hours=2), at=ago(hours=1))
    stored(hub, place=here, state="not_watching", why="It does not answer.", since=ago(minutes=59))
    (place,) = read(hub, place=here)["places"]
    assert (place["state"], place["why"]) == ("not_watching", "It does not answer.")
    (gap,) = place["gaps"]
    assert when(gap["from"]) == ago(hours=1) and gap["why"] == "It does not answer."
    assert when(gap["to"]) >= NOW


def test_a_place_nobody_reports_on_any_more_is_a_gap_up_to_now(hub, clusters):
    """The hub was down, or the app is: known is only what the last report covered."""
    here = clusters[0]
    stored(hub, place=here, at=ago(minutes=20))
    (place,) = read(hub, place=here)["places"]
    assert (place["state"], place["why"]) == ("not_watching", store.NOT_HEARD)
    assert when(place["gaps"][0]["from"]) == ago(minutes=20)
    stored(hub, place=here)  # the same watch went on meanwhile, so nothing was missed
    (place,) = read(hub, place=here)["places"]
    assert place["state"] == "watching" and place["gaps"] == []


def test_a_cluster_without_a_report_is_said_and_never_looks_quiet(hub, clusters):
    places = read(hub)["places"]
    assert [(p["name"], p["state"], p["why"]) for p in places] == [
        ("one", "not_watching", store.NOT_REPORTED),
        ("two", "not_watching", store.NOT_REPORTED),
    ]


def test_a_kind_unreadable_for_part_of_the_window_is_named(hub, clusters):
    here = clusters[0]
    middle = ago(minutes=30).isoformat()
    stored(hub, place=here, since=ago(hours=1).isoformat(), at=middle, blind=["Secrets"])
    stored(hub, place=here, since=middle, at=ago().isoformat(), blind=["Nodes"])
    assert read(hub, place=here)["places"][0]["blind"] == ["Nodes", "Secrets"]
    since = ago(minutes=10).isoformat()
    assert read(hub, place=here, since=since)["places"][0]["blind"] == ["Nodes"]


def test_at_most_20_gaps_the_newest(hub, clusters):
    for hours in range(25, 0, -1):
        start = ago(hours=hours)
        stored(hub, place=clusters[0], since=start, at=start + timedelta(minutes=30))
    gaps = read(hub, place=clusters[0])["places"][0]["gaps"]
    assert len(gaps) == 20 and when(gaps[-1]["from"]) == ago(minutes=30)


def test_a_removed_place_keeps_its_changes_and_has_no_endless_gap(hub, clusters):
    here = clusters[0]
    stored(hub, change(at=ago(hours=2)), place=here, since=ago(hours=3), at=ago(hours=1))
    stored(hub, change(at=ago(hours=2)), app="infra", kind="environment", place="e1")
    stored(
        hub,
        app="infra",
        kind="environment",
        place="e1",
        state="not_watching",
        why="It was removed from OmniKrux.",
        since=NOW,
    )
    hub.run(hub.app.state.registry.delete(here))
    answer = read(hub)
    assert len(answer["changes"]) == 2
    gone = {p["id"]: p for p in answer["places"] if p["why"] == store.REMOVED}
    assert set(gone) == {here, "e1"}
    assert all(p["state"] == "not_watching" and p["gaps"] == [] for p in gone.values())
    # A window after it was removed does not speak of it any more.
    assert here not in [p["id"] for p in read(hub, since=ago(minutes=30).isoformat())["places"]]
    person(hub, "ada", Grant("viewer", "kubernetes", cluster="another"))
    assert read(hub)["changes"] == []


# Keeping


def row(key: str, at: datetime, place="c1") -> SeenChange:
    return SeenChange(
        app="kubernetes",
        place_kind="cluster",
        place_id=place,
        key=key,
        at=at,
        action="changed",
        kind="Deployment",
        namespace="shop",
        name=key,
        what=[],
    )


def test_changes_and_watches_go_after_90_days(hub, clusters):
    here = clusters[0]
    stored(hub, place=here, since=ago(days=200), at=ago(days=100))
    stored(hub, place=here, since=ago(days=99))
    add(hub, row("old", ago(days=90, minutes=1), here), row("kept", ago(days=89), here))
    hub.run(store.clean_changes(hub.app.state.sessionmaker))
    assert count(hub) == count(hub, WatchSpan) == 1
    answer = read(hub, place=here)
    assert names(answer) == ["kept"]
    assert when(answer["places"][0]["first"]) >= ago(days=90)  # never more than is kept


def test_a_noisy_place_loses_its_oldest_and_says_so(hub, clusters, monkeypatch):
    noisy, quiet = clusters
    monkeypatch.setattr(store, "KEEP_ROWS_PER_PLACE", 3)
    for place in clusters:
        stored(hub, place=place, since=ago(days=2))
    add(hub, *(row(f"n{i}", ago(hours=i), noisy) for i in range(1, 7)))
    add(hub, row("calm", ago(days=1), quiet))
    hub.run(store.clean_changes(hub.app.state.sessionmaker))
    answer = read(hub)
    assert names(answer) == ["n1", "n2", "n3", "calm"]
    first = {p["id"]: when(p["first"]) for p in answer["places"]}
    assert first == {noisy: ago(hours=3), quiet: ago(days=2)}
    stored(hub, place=noisy, since=ago(minutes=5))  # a new watch does not forget it
    assert when(read(hub, place=noisy)["places"][0]["first"]) == ago(hours=3)


def test_long_changes_and_very_many_watches_do_not_fill_the_disk(hub, clusters, monkeypatch):
    here, there = clusters
    monkeypatch.setattr(store, "KEEP_BYTES_PER_PLACE", 1_400)
    monkeypatch.setattr(store, "KEEP_SPANS_PER_PLACE", 2)
    for place in clusters:
        for days in (4, 3, 2):
            stored(hub, place=place, since=ago(days=days), at=ago(days=days, hours=-1))
    long = [row(f"n{i}", ago(hours=i), here) for i in range(1, 5)]
    for one in long:
        one.what = [{"field": "image", "before": "x" * 300, "after": "y" * 300}]
    add(hub, *long, *(row(f"s{i}", ago(hours=i), there) for i in range(1, 5)))
    hub.run(store.clean_changes(hub.app.state.sessionmaker))
    assert names(read(hub, place=here)) == ["n1", "n2"]
    assert len(names(read(hub, place=there))) == 4
    assert count(hub, WatchSpan) == 4
    first = {p["id"]: when(p["first"]) for p in read(hub)["places"]}
    assert first == {here: ago(hours=2), there: ago(days=3)}


def test_the_whole_store_has_a_limit(hub, clusters, monkeypatch):
    here, there = clusters
    monkeypatch.setattr(store, "KEEP_ROWS", 2)
    for place in clusters:
        stored(hub, place=place, since=ago(days=2))
    add(hub, row("a", ago(hours=1), here), row("b", ago(hours=2), here))
    add(hub, row("gone", ago(hours=3), there))
    hub.run(store.clean_changes(hub.app.state.sessionmaker))
    answer = read(hub)
    assert names(answer) == ["a", "b"]
    first = {p["id"]: when(p["first"]) for p in answer["places"]}
    assert first == {here: ago(days=2), there: ago(hours=3)}


# Who sees what


@pytest.fixture
def everywhere(hub, clusters):
    """One change in each kind of place, and an audit record."""
    here, there = clusters
    stored(
        hub,
        change("1", name="shop-web"),
        change("2", name="pay-web", namespace="pay"),
        change("3", name="node-1", namespace=None, kind="Node"),
        place=here,
        blind=["Secret"],
    )
    stored(hub, change("4", name="other-web"), place=there)
    for app, kind, place in (
        ("infra", "environment", "e1"),
        ("infra", "environment", "e2"),
        ("monitoring", "server", "srv-1"),
    ):
        stored(
            hub, change("5", name=f"in-{place}", namespace=None), app=app, kind=kind, place=place
        )
    record(hub, cluster_id=here, name="audited")
    return clusters


ALL = {"shop-web", "pay-web", "node-1", "other-web", "in-e1", "in-e2", "in-srv-1"}


@pytest.mark.parametrize(
    ("grants", "changes", "places"),
    [
        ([("viewer", "kubernetes", {"cluster": 0, "namespace": "shop"})], {"shop-web"}, [0]),
        ([("viewer", "kubernetes", {"cluster": 0})], {"shop-web", "pay-web", "node-1"}, [0]),
        (
            [("admin", "kubernetes", {})],
            {"shop-web", "pay-web", "node-1", "other-web"},
            [0, 1],
        ),
        ([("viewer", "infra", {"environment": "e1"})], {"in-e1"}, ["e1"]),
        ([("viewer", "infra", {})], {"in-e1", "in-e2"}, ["e1", "e2"]),
        ([("viewer", "monitoring", {})], {"in-srv-1"}, ["srv-1"]),
        ([("viewer", "email", {})], set(), []),
        ([("auditor", "omnikrux", {})], {"audited"}, []),
        (
            [
                ("auditor", "omnikrux", {}),
                ("viewer", "kubernetes", {"cluster": 0, "namespace": "shop"}),
            ],
            {"audited", "shop-web"},
            [0],
        ),
    ],
)
def test_a_person_learns_only_of_the_places_they_may_see(hub, everywhere, grants, changes, places):
    """Review Focus 3: nothing in the whole answer names another namespace or place."""
    held = [
        Grant(role, app, **{k: everywhere[v] if k == "cluster" else v for k, v in scope.items()})
        for role, app, scope in grants
    ]
    person(hub, "ada", *held)
    text = hub.get("/api/changes").text
    answer = read(hub)
    ids = [everywhere[p] if isinstance(p, int) else p for p in places]
    assert set(names(answer)) == changes
    assert sorted(p["id"] for p in answer["places"]) == sorted(ids)
    assert answer["audit"] == ("included" if "audited" in changes else "not_allowed")
    assert not [name for name in ALL - changes if name in text]
    assert "pay" not in text or "pay-web" in changes
    others = [p for p in [*everywhere, "e1", "e2", "srv-1"] if p not in ids]
    if "audited" not in changes:  # the record itself names its cluster
        assert not [p for p in others if f'"{p}"' in text]
    for place in [*others, "nowhere"]:
        hidden = read(hub, place=place)
        assert hidden["places"] == [] and set(names(hidden)) <= {"audited"}


def test_a_page_is_full_while_there_are_more_the_person_may_see(hub, clusters):
    here = clusters[0]
    for i in range(30):
        stored(
            hub,
            change(f"h{i}", at=ago(minutes=2 * i), namespace="pay", name=f"hidden-{i}"),
            change(f"s{i}", at=ago(minutes=2 * i + 1), name=f"shop-{i}"),
            place=here,
        )
    person(hub, "ada", Grant("viewer", "kubernetes", cluster=here, namespace="shop"))
    answer = read(hub, limit=20)
    assert names(answer) == [f"shop-{i}" for i in range(20)]
    answer = read(hub, limit=20, before=answer["next_before"])
    assert names(answer) == [f"shop-{i}" for i in range(20, 30)] and answer["next_before"] is None


def test_signed_out_and_read_tokens_get_nothing(hub, everywhere):
    _, made = read_token(hub, Grant("viewer", "monitoring"), Grant("viewer", "kubernetes"))
    assert hub.get("/api/changes").status_code == 401
    assert refused(hub.get("/api/changes", headers=bearer(made)))


def test_the_window_is_at_most_90_days_and_a_cursor_is_checked(hub):
    def status(**params) -> int:
        return hub.get("/api/changes", params=params).status_code

    assert status(since=ago(days=90).isoformat()) == 200
    assert status(since=ago(days=91).isoformat()) == 422
    assert status(since=NOW.isoformat(), until=ago(days=1).isoformat()) == 422
    assert status(until="0001-01-01T00:00:00Z") == 200  # the ends of time do not crash it
    assert status(since="9999-12-31T00:00:00Z") == 422
    assert status(since="2026-12-26T10:00:00") == 422
    assert status(limit=200) == 200 and status(limit=201) == status(limit=0) == 422
    for bad in ("x", "2026-13-01T00:00:00.000000_s1", "2026-12-01T00:00:00.000000_x1"):
        assert status(before=bad) == 422


# Folding a seen change into the record of the same change


def test_a_seen_change_becomes_the_what_of_its_record(hub, clusters):
    here = clusters[0]
    started, finished = ago(minutes=30), ago(minutes=29)
    made = record(hub, started, finished, cluster_id=here)
    near = {
        "early": started - timedelta(seconds=5, milliseconds=1),
        "start": started - timedelta(seconds=5),
        "during": started + timedelta(seconds=10),
        "end": finished + timedelta(seconds=60),
        "late": finished + timedelta(seconds=60, milliseconds=1),
    }
    seen = [
        change(key, at=at, what=[{"field": key, "before": None, "after": None}])
        for key, at in near.items()
    ]
    others = [
        change("other name", at=started, name="api"),
        change("other namespace", at=started, namespace="pay"),
        change("other kind", at=started, kind="Service"),
    ]
    stored(hub, *seen, *others, place=here)

    def shown(**params) -> list[tuple[str, list[str]]]:
        return [
            (c["source"], [w["field"] for w in c["what"]]) for c in read(hub, **params)["changes"]
        ]

    everything = shown()
    assert ("omnikrux", ["start", "during", "end"]) in everything
    assert sorted(what for source, what in everything if source == "seen") == [
        ["early"],
        ["image of web"],
        ["image of web"],
        ["image of web"],
        ["late"],
    ]
    one = next(c for c in read(hub)["changes"] if c["source"] == "omnikrux")
    assert (one["id"], one["action"], one["kind"]) == (f"a{made}", "changed", "Deployment")
    assert one["record"] in hub.get("/api/audit").json()["records"]
    # A window without the record shows what was seen in it by itself.
    assert ("seen", ["end"]) in shown(since=(finished + timedelta(seconds=1)).isoformat())

    person(hub, "ada", Grant("viewer", "kubernetes"))
    without = shown()
    assert len(without) == 8 and all(source == "seen" for source, _ in without)


def test_a_record_does_not_hint_at_what_the_auditor_may_not_see(hub, clusters):
    record(hub, cluster_id=clusters[0])
    stored(hub, change(), place=clusters[0])
    person(hub, "ada", Grant("auditor", "omnikrux"))
    (only,) = read(hub)["changes"]
    assert only["source"] == "omnikrux" and only["what"] == []


def test_pages_with_equal_times_lose_and_repeat_nothing(hub, clusters):
    here, at = clusters[0], ago(minutes=10)
    stored(hub, *(change(f"k{i}", at=at, name=f"seen-{i}") for i in range(7)), place=here)
    for i in range(6):
        record(hub, at, cluster_id=here, name=f"made-{i}")
    whole = [c["id"] for c in read(hub, place=here)["changes"]]
    assert len(set(whole)) == 13
    paged, before = [], None
    while True:
        answer = read(hub, place=here, limit=2, **({"before": before} if before else {}))
        paged += [c["id"] for c in answer["changes"]]
        before = answer["next_before"]
        if before is None:
            break
    assert paged == whole


def test_a_cloud_record_is_found_by_its_environment(hub):
    stored(hub, app="infra", kind="environment", place="e1")
    record(
        hub, app="infra", action="infra_apply", kind="environment", cluster_id="", cluster_name="",
        namespace=None, name="name of e1",
    )  # fmt: skip
    (found,) = read(hub, place="e1")["changes"]
    assert found["place"] == {"kind": "environment", "id": "e1", "name": "name of e1"}
    assert read(hub, place="e2")["changes"] == []


def test_a_failed_action_does_not_take_over_somebody_elses_change(hub, clusters):
    here = clusters[0]
    record(hub, ago(minutes=2), cluster_id=here, action="scale", outcome="failed")
    stored(hub, change(at=ago(minutes=2)), place=here)
    failed, seen = sorted(read(hub)["changes"], key=lambda c: c["source"])
    assert (failed["source"], failed["what"]) == ("omnikrux", [])
    assert (seen["source"], seen["by"]) == ("seen", "kubectl")


def test_a_failed_drain_still_owns_the_cordon_it_made(hub, clusters):
    here = clusters[0]
    node = {"cluster_id": here, "kind": "nodes", "namespace": None, "name": "n1"}
    record(hub, ago(minutes=2), action="drain", outcome="failed", **node)
    seen = change(at=ago(minutes=2), kind="Node", namespace=None, name="n1")
    stored(hub, seen, place=here)
    assert [c["source"] for c in read(hub)["changes"]] == ["omnikrux"]
