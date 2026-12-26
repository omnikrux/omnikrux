"""X244: the watch behind the change timeline. What it reports, what it never says, and that a time
it did not watch is never covered by a report."""

import asyncio
import copy
import json
import logging
import time
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import httpx
import pytest

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.hub.changes import ReportIn
from omnikrux.kube.connections import ClusterConnections
from omnikrux.kube.tokens import ClusterUnavailable
from omnikrux.kubernetes import change_watch
from omnikrux.kubernetes.change_watch import ChangeWatch
from tests.fakekube import FakeResource, kubeconfig_for
from tests.hub.split import split
from tests.kubernetes.test_changes import NEW, OLD, argo, deployment, meta

DEPLOYMENTS = "deployments.apps"
WEB = ("shop", "web")


@pytest.fixture(autouse=True)
def fast(monkeypatch):
    for name in ("LOOK_SECONDS", "REPORT_SECONDS", "PROBE_SECONDS", "MAX_WAIT", "REFUSED_SECONDS"):
        monkeypatch.setattr(change_watch, name, 0.05)
    monkeypatch.setattr(change_watch, "GATHER_SECONDS", 0)
    monkeypatch.setattr(change_watch, "WATCH_SECONDS", 0.1)


async def until(done, seconds: float = 5):
    async with asyncio.timeout(seconds):
        while not (found := done()):
            await asyncio.sleep(0.01)
    return found


def when(text: str) -> datetime:
    return datetime.fromisoformat(text)


class Hub:
    """What arrives at the hub, checked against its own model of a report."""

    def __init__(self) -> None:
        self.reports: list[dict] = []
        self.tried = 0
        self.error: Exception | None = None

    async def __call__(self, body: dict) -> None:
        self.tried += 1
        if self.error is not None:
            raise self.error
        ReportIn.model_validate(body)
        self.reports.append(copy.deepcopy(body))

    @property
    def changes(self) -> list[dict]:
        return [c for r in self.reports for c in r["changes"]]

    @property
    def watch(self) -> dict:
        return self.reports[-1]["watch"] if self.reports else {"state": None, "blind": []}

    def named(self, name: str) -> list[dict]:
        return [c for c in self.changes if c["name"] == name]

    async def watching(self) -> dict:
        await until(lambda: self.watch["state"] == "watching")
        return self.watch


class World:
    """Clusters that are all the same fake API, and the connections made to it."""

    def __init__(self, server) -> None:
        self.server = server
        self.infos = [SimpleNamespace(id="c1", name="prod", source="file")]
        self.refusal: Exception | None = None
        self.opened: list = []
        self._connections = ClusterConnections(self)

    async def list(self):
        return list(self.infos)

    async def get_kubeconfig(self, cluster_id: str) -> dict:
        if self.refusal is not None:
            raise self.refusal
        return kubeconfig_for(self.server)

    async def open_api(self, cluster_id: str):
        self.opened.append(await self._connections.open_api(cluster_id))
        return self.opened[-1]


@pytest.fixture
def world(fake_api):
    fake_api.objects[DEPLOYMENTS][WEB] = deployment()
    return World(fake_api)


@pytest.fixture
def heard():
    return Hub()


@pytest.fixture
async def watch(world, heard):
    watch = ChangeWatch(world, world, heard)
    yield watch
    await watch.close()


@pytest.fixture
def clock(monkeypatch):
    """The flood guard's clock, moved by hand."""
    clock = SimpleNamespace(now=1000.0)
    clock.monotonic = lambda: clock.now
    monkeypatch.setattr(change_watch, "time", clock)
    return clock


def live(server, kind: str) -> asyncio.Queue:
    return server.live.setdefault(kind, asyncio.Queue())


async def arrived(events: asyncio.Queue, heard: Hub, name: str = "marker") -> None:
    """Everything put in `events` was looked at: a new object sent after it is at the hub."""
    marker = {"metadata": meta(name=name), "spec": {}}
    events.put_nowait(("ADDED", marker))
    await until(lambda: heard.named(name))


def image(change: dict) -> tuple:
    [what] = change["what"]
    return what["field"], what["before"], what["after"]


async def test_the_first_reading_is_a_baseline_and_live_changes_carry_their_exact_time(
    world, heard, watch
):
    events = live(world.server, DEPLOYMENTS)
    watch.start()
    await heard.watching()
    assert heard.changes == []
    new = deployment(image="web:1.5")
    new["metadata"]["managedFields"] = [{"manager": "kubectl", "time": "2026-12-01T00:00:00Z"}]
    events.put_nowait(("MODIFIED", new))
    events.put_nowait(("MODIFIED", new))  # the same again is no change
    [change] = await until(lambda: heard.changes)
    assert image(change) == ("image of web", "web:1.4", "web:1.5")
    assert (change["action"], change["kind"], change["by"]) == ("changed", "Deployment", "kubectl")
    assert change["after"] is None

    other = deployment() | {"metadata": meta(name="pay")}
    events.put_nowait(("ADDED", other))
    events.put_nowait(("DELETED", other))
    await until(lambda: len(heard.changes) == 3)
    assert [c["action"] for c in heard.named("pay")] == ["created", "deleted"]


# Review Focus 1


async def test_a_restart_is_a_gap_and_never_a_quiet_stretch(world, heard, watch):
    watch.start()
    first = await heard.watching()
    await watch.close()
    covered = max(when(r["watch"]["at"]) for r in heard.reports)
    world.server.objects[DEPLOYMENTS][WEB] = deployment(image="web:1.5")
    heard.reports.clear()

    again = ChangeWatch(world, world, heard)
    again.start()
    try:
        second = await heard.watching()
    finally:
        await again.close()
    assert when(second["since"]) > covered >= when(first["since"])
    assert heard.changes == []  # what it was before is not known, and is not guessed


# Review Focus 2


async def test_an_outage_is_a_gap_and_a_change_in_it_is_found_afterwards(world, heard, watch):
    watch.start()
    first = await heard.watching()
    world.server.mode = "unauthorized"
    await until(lambda: heard.watch["state"] == "not_watching")
    lost = heard.watch
    assert "rejected the console's credentials" in lost["why"]
    world.server.objects[DEPLOYMENTS][WEB] = deployment(image="web:1.5")
    world.server.mode = "ok"
    back = await heard.watching()

    [change] = await until(lambda: heard.changes)
    assert image(change) == ("image of web", "web:1.4", "web:1.5")
    assert when(change["after"]) <= when(lost["since"]) < when(change["at"])
    before = [
        w
        for r in heard.reports
        if (w := r["watch"])["state"] == "watching" and w["since"] < back["since"]
    ]
    assert when(before[-1]["at"]) == when(lost["since"]) < when(back["since"])
    # In an outage no kind can be read, but until then every one was.
    assert {w["since"] for w in before} == {first["since"]} and not any(w["blind"] for w in before)
    await asyncio.sleep(0.2)
    assert len(heard.changes) == 1


async def test_a_computer_that_slept_did_not_watch(world, heard, watch, monkeypatch):
    watch.start()
    first = await heard.watching()
    monkeypatch.setattr(change_watch, "ASLEEP", change_watch.timedelta(0))
    await until(lambda: heard.watch["state"] == "not_watching")
    assert "asleep" in heard.watch["why"]
    monkeypatch.undo()
    assert when(heard.watch["since"]) >= when(first["since"])


async def test_an_expired_watch_lists_again_and_says_between_when(world, heard, watch):
    events = live(world.server, DEPLOYMENTS)
    watch.start()
    since = (await heard.watching())["since"]
    world.server.objects[DEPLOYMENTS][WEB] = deployment(image="web:1.5")
    world.server.objects[DEPLOYMENTS]["shop", "new"] = deployment() | {"metadata": meta(name="new")}
    events.put_nowait(("ERROR", {"code": 410, "message": "too old", "metadata": {}}))
    await until(lambda: len(heard.changes) == 2)
    assert {(c["name"], c["action"]) for c in heard.changes} == {
        ("web", "changed"),
        ("new", "created"),
    }
    assert all(when(c["after"]) <= when(c["at"]) for c in heard.changes)
    del world.server.objects[DEPLOYMENTS][WEB]
    events.put_nowait(("ERROR", {"code": 410, "message": "too old", "metadata": {}}))
    await until(lambda: len(heard.changes) == 3)
    assert heard.changes[-1]["action"] == "deleted" and heard.changes[-1]["after"]
    assert heard.watch["since"] == since  # one kind catching up is not a gap


async def test_a_silent_watch_covers_nothing_although_the_cluster_answers(world, heard, watch):
    watch.start()
    first = await heard.watching()
    # A quiet cluster is covered on, also when it sends no bookmark.
    await until(lambda: heard.watch["at"] > first["at"])
    world.server.hanging_groups.add("apps")
    seen = []
    for _ in range(2):  # the first time, what was on its way still counts
        asked = world.server.paths.count("/api")
        await until(lambda asked=asked: world.server.paths.count("/api") > asked + 5)
        seen.append(heard.watch)
    assert seen[0]["at"] == seen[1]["at"] and seen[1]["state"] == "watching"


async def test_a_kind_not_heard_for_long_and_listed_again_is_named_for_that_time(
    world, heard, watch, monkeypatch
):
    """What was made and deleted meanwhile is in no list."""
    monkeypatch.setattr(change_watch, "HOLE", timedelta(0))
    events = live(world.server, DEPLOYMENTS)
    watch.start()
    first = await heard.watching()
    await until(lambda: heard.watch["at"] > first["at"])
    failed = datetime.now(UTC)
    events.put_nowait(("ERROR", {"code": 410, "message": "too old", "metadata": {}}))
    hole = await until(lambda: next((r["watch"] for r in heard.reports if r["watch"]["blind"]), 0))
    assert hole["blind"] == ["Deployments"] and when(hole["since"]) <= failed
    await until(lambda: heard.watch["blind"] == [])
    assert when(heard.watch["since"]) > failed
    assert {r["watch"]["state"] for r in heard.reports} == {"watching"}


# Review Focus 4


async def test_no_secret_value_is_read_reported_or_logged(world, heard, watch, caplog):
    caplog.set_level(logging.DEBUG)

    def objects(value: str, version: str) -> dict[str, dict]:
        at = meta(resourceVersion=version, annotations={"note": value})
        return {
            "secrets": {"metadata": at, "type": "Opaque", "data": {"password": value}},
            "configmaps": {"metadata": at, "data": {"password": value}},
            DEPLOYMENTS: deployment(env=[{"name": "PASSWORD", "value": value}]),
        }

    events = {kind: live(world.server, kind) for kind in objects(OLD, "1")}
    for kind, obj in objects(OLD, "1").items():
        world.server.objects[kind][WEB] = obj
    watch.start()
    await heard.watching()
    for kind, obj in objects(NEW, "2").items():
        events[kind].put_nowait(("MODIFIED", obj))
    await until(lambda: len(heard.changes) == 3)
    assert {c["what"][0]["field"] for c in heard.changes} == {
        "contents",
        "key password",
        "env PASSWORD of web",
    }
    world.server.mode = "forbidden"
    await until(lambda: heard.watch["state"] == "not_watching")
    said = json.dumps(heard.reports) + caplog.text
    assert OLD not in said and NEW not in said
    asked = [q for _, path, q in world.server.requests if path == "/api/v1/secrets"]
    assert len(asked) >= 2 and all(
        q["fieldSelector"] == "type!=helm.sh/release.v1,type!=kubernetes.io/service-account-token"
        for q in asked
    )


async def test_secrets_are_asked_for_without_their_data(world, heard, watch, monkeypatch):
    seen = []
    facts = change_watch.facts
    monkeypatch.setattr(
        change_watch, "facts", lambda kind, obj, key: seen.append(obj) or facts(kind, obj, key)
    )
    events = live(world.server, "secrets")
    secret = {"metadata": meta(), "type": "Opaque", "data": {"password": OLD}}
    world.server.objects["secrets"][WEB] = secret
    watch.start()
    await heard.watching()
    events.put_nowait(("MODIFIED", secret | {"metadata": meta(resourceVersion="2")}))
    await until(lambda: heard.changes)
    # The key name is dropped too: the answer never held the data.
    assert "password" not in json.dumps([o for o in seen if "spec" not in o])


# Review Focus 5


async def test_a_loop_and_an_autoscaler_do_not_push_out_the_rest(world, heard, watch, clock):
    events = live(world.server, DEPLOYMENTS)
    scaled = deployment() | {"metadata": meta(name="scaled")}
    world.server.objects[DEPLOYMENTS]["shop", "scaled"] = scaled
    watch.start()
    await heard.watching()
    for n in range(50):
        events.put_nowait(("MODIFIED", deployment(image=f"web:2.{n}")))
        more = copy.deepcopy(scaled)
        more["spec"]["replicas"] = 4 + n
        more["metadata"]["managedFields"] = [
            {"manager": "kube-controller-manager", "fieldsV1": {"f:spec": {"f:replicas": {}}}}
        ]
        events.put_nowait(("MODIFIED", more))
    await arrived(events, heard)
    assert image(heard.named("web")[0]) == ("image of web", "web:1.4", "web:2.0")
    assert len(heard.named("web")) == 1
    clock.now += 61
    await until(lambda: len(heard.named("web")) == 2)
    # The rest of the loop is one change: from the first to the last of it.
    assert image(heard.named("web")[1]) == ("image of web", "web:2.0", "web:2.49")
    clock.now += 601
    # The third time it has to be quiet for longer, and after ten minutes it starts again.
    events.put_nowait(("MODIFIED", deployment(image="web:3")))
    await until(lambda: len(heard.named("web")) == 3)
    for version, quiet in (("4", 61), ("5", 121)):
        events.put_nowait(("MODIFIED", deployment(image=f"web:{version}")))
        await arrived(events, heard, f"marker-{version}")
        tried = heard.tried
        clock.now += quiet - 2
        await until(lambda tried=tried: heard.tried > tried + 2)
        assert heard.named("web")[-1]["what"][0]["after"] != f"web:{version}"
        clock.now += 2
        await until(lambda v=version: heard.named("web")[-1]["what"][0]["after"] == f"web:{v}")
    assert not heard.named("scaled")


async def test_an_object_that_changes_other_fields_each_time_is_a_loop_too(
    world, heard, watch, clock, monkeypatch
):
    monkeypatch.setattr(change_watch, "MAX_SLOTS", 3)
    events = live(world.server, "configmaps")

    def config(count: int) -> dict:
        return {"metadata": meta(), "data": {f"k{n}": "v" for n in range(count)}}

    world.server.objects["configmaps"][WEB] = config(0)
    watch.start()
    await heard.watching()
    for count in range(1, 31):
        events.put_nowait(("MODIFIED", config(count)))
    await arrived(events, heard)
    assert len(heard.named("web")) == 4
    clock.now += 61
    await until(lambda: len(heard.named("web")) == 5)
    fields = [w["field"] for c in heard.named("web") for w in c["what"]]
    # One by one, then the rest together, as many as a report may name.
    assert fields == [f"key k{n} added" for n in range(23)] + ["more settings"]


async def test_a_value_that_went_back_and_forth_is_not_shown_as_unchanged(
    world, heard, watch, clock
):
    events = live(world.server, DEPLOYMENTS)
    watch.start()
    await heard.watching()
    for version, tool in (("1.5", "kubectl"), ("1.4", "kubectl"), ("1.5", "helm")):
        new = deployment(image=f"web:{version}")
        new["metadata"]["managedFields"] = [{"manager": tool, "time": "2026-12-01T00:00:00Z"}]
        events.put_nowait(("MODIFIED", new))
    await arrived(events, heard)
    clock.now += 61
    await until(lambda: len(heard.named("web")) == 2)
    assert image(heard.named("web")[1]) == ("image of web", None, None)
    assert [c["by"] for c in heard.named("web")] == ["kubectl", None]  # two tools: not a guess


async def test_clusters_come_and_go_while_it_runs(world, heard, watch, monkeypatch):
    monkeypatch.setattr(change_watch, "LOOK_SECONDS", 60)
    first, world.infos = world.infos, []
    watch.start()
    await asyncio.sleep(0.1)
    assert not world.opened and heard.tried == 0  # nothing runs without a cluster
    world.infos = first
    watch.clusters_changed()
    await heard.watching()
    await watch.forget("c1")
    assert [api.rest_client.pool_manager.closed for api in world.opened] == [True]
    heard.reports.clear()
    await asyncio.sleep(0.2)
    assert not heard.reports

    watch.clusters_changed()
    await heard.watching()
    world.infos = []
    watch.clusters_changed()
    await until(lambda: all(api.rest_client.pool_manager.closed for api in world.opened))


async def test_a_kind_that_cannot_be_read_is_named_and_that_time_stays_marked(world, heard, watch):
    world.server.forbidden_kinds.add("secrets")
    watch.start()
    before = await heard.watching()
    assert before["blind"] == ["Secrets"]  # and nothing about Argo CD, which is not installed
    world.server.forbidden_kinds.clear()
    await until(lambda: heard.watch["blind"] == [])
    after = heard.watch
    assert after["since"] > before["since"]
    old = [r["watch"] for r in heard.reports if r["watch"]["since"] == before["since"]]
    assert old[-1]["blind"] == ["Secrets"] and old[-1]["at"] == after["since"]  # no gap


async def test_a_kind_with_an_object_it_cannot_understand_is_named(world, heard, watch):
    events = live(world.server, DEPLOYMENTS)
    watch.start()
    assert (await heard.watching())["blind"] == []
    events.put_nowait(("MODIFIED", {"metadata": meta(), "spec": "text"}))
    await until(lambda: heard.watch["blind"] == ["Deployments"])
    assert heard.changes == []


async def test_big_objects_are_listed_a_few_at_a_time(world, heard, watch):
    watch.start()
    await heard.watching()
    limits = {p.rsplit("/", 1)[1]: q["limit"] for _, p, q in world.server.requests if "limit" in q}
    assert (limits["configmaps"], limits["deployments"]) == ("25", "500")


async def test_a_kind_installed_later_is_new(world, heard, watch):
    watch.start()
    await heard.watching()
    world.server.objects["applications.argoproj.io"][WEB] = argo("abc")
    world.server.resources.append(
        FakeResource("argoproj.io", "v1alpha1", "applications", "Application", True)
    )
    [change] = await until(lambda: heard.changes)
    assert (change["kind"], change["action"]) == ("Application", "created")


async def test_a_login_that_reads_nothing_is_not_watching(world, heard, watch):
    world.server.forbidden_kinds |= {r.key for r in world.server.resources}
    watch.start()
    await until(lambda: heard.reports)
    assert heard.watch["state"] == "not_watching" and "None of the resources" in heard.watch["why"]


async def test_a_login_that_can_read_nothing_any_more_says_so(world, heard, watch):
    watch.start()
    await heard.watching()
    world.server.forbidden_kinds |= {r.key for r in world.server.resources}
    await until(lambda: heard.watch["state"] == "not_watching")
    assert "None of the resources" in heard.watch["why"]


async def test_a_login_that_needs_a_person_says_so_in_the_app_s_words(world, heard, watch):
    words = "Sign in to this cluster again: its login has ended."
    world.refusal = ClusterUnavailable(words)
    watch.start()
    await until(lambda: heard.reports)
    assert (heard.watch["state"], heard.watch["why"]) == ("not_watching", words)


async def test_a_kind_with_too_many_objects_is_not_watched(world, heard, watch, monkeypatch):
    monkeypatch.setattr(change_watch, "MAX_OBJECTS", 2)
    events = live(world.server, DEPLOYMENTS)
    for n in range(3):
        world.server.objects["configmaps"]["shop", f"c{n}"] = {"metadata": meta(name=f"c{n}")}
    watch.start()
    assert (await heard.watching())["blind"] == ["ConfigMaps"]
    for n in range(2):
        obj = deployment() | {"metadata": meta(name=f"d{n}")}
        world.server.objects[DEPLOYMENTS]["shop", f"d{n}"] = obj
        events.put_nowait(("ADDED", obj))
    await until(lambda: heard.watch["blind"] == ["ConfigMaps", "Deployments"])


# The hub is away


@pytest.mark.parametrize("error", [HubUnreachable(), HubAnswered(404, None), HubAnswered(503, "")])
async def test_changes_wait_for_a_hub_that_is_away_or_older(world, heard, watch, error):
    events = live(world.server, DEPLOYMENTS)
    heard.error = error
    watch.start()
    await until(lambda: heard.tried)
    await until(lambda: len([p for p in world.server.paths if p.endswith("/deployments")]) >= 2)
    events.put_nowait(("MODIFIED", deployment(image="web:1.5")))
    tried = heard.tried
    await until(lambda tried=tried: heard.tried > tried + 2)
    heard.error = None
    await until(lambda: heard.changes)
    await asyncio.sleep(0.2)
    assert len(heard.changes) == 1
    assert len({r["watch"]["since"] for r in heard.reports}) == 1  # it watched all along


async def test_changes_that_did_not_fit_leave_a_gap(world, heard, watch, monkeypatch):
    monkeypatch.setattr(change_watch, "MAX_WAITING", 2)
    events = live(world.server, DEPLOYMENTS)
    watch.start()
    before = await heard.watching()
    heard.error = HubUnreachable()
    covered = max(when(r["watch"]["at"]) for r in heard.reports)
    for n in range(5):
        events.put_nowait(("ADDED", deployment() | {"metadata": meta(name=f"d{n}")}))
    await until(events.empty)
    await asyncio.sleep(0.1)
    heard.error = None
    await until(lambda: heard.changes)
    assert [c["name"] for c in heard.changes] == ["d3", "d4"]
    assert when(heard.watch["since"]) > covered >= when(before["since"])


async def test_no_time_is_claimed_before_its_changes_are_at_the_hub(
    world, heard, watch, monkeypatch
):
    """The app can be killed between two reports."""
    monkeypatch.setattr(change_watch, "BATCH", 2)
    events = live(world.server, DEPLOYMENTS)
    watch.start()
    await heard.watching()
    heard.error = HubUnreachable()
    for n in range(5):
        events.put_nowait(("ADDED", deployment() | {"metadata": meta(name=f"d{n}")}))
    await until(events.empty)
    tried = heard.tried
    await until(lambda: heard.tried > tried + 1)
    heard.reports.clear()
    heard.error = None
    await until(lambda: len(heard.changes) == 5)
    with_changes = [r["watch"] for r in heard.reports if r["changes"]]
    assert len(with_changes) == 3 and all(w["at"] == w["since"] for w in with_changes)
    await until(lambda: heard.watch["at"] >= heard.changes[-1]["at"])


async def test_a_refused_report_is_dropped_and_not_claimed(world, heard, watch, caplog):
    events = live(world.server, DEPLOYMENTS)
    watch.start()
    before = await heard.watching()
    heard.error = HubAnswered(422, "no")
    events.put_nowait(("MODIFIED", deployment(image="web:1.5")))
    await until(lambda: "refused 1 changes" in caplog.text)
    heard.error = None
    await until(lambda: heard.watch["since"] > before["since"])
    assert heard.changes == []


@pytest.mark.parametrize("hub_answers", [True, False])
async def test_close_is_quick_sends_the_rest_and_leaves_nothing(world, heard, watch, hub_answers):
    others = asyncio.all_tasks()
    events = live(world.server, DEPLOYMENTS)
    watch.start()
    await heard.watching()
    for version in ("1.5", "1.6"):  # the second waits in the flood guard
        events.put_nowait(("MODIFIED", deployment(image=f"web:{version}")))
    await until(lambda: heard.changes)
    await until(events.empty)
    await asyncio.sleep(0.05)
    if not hub_answers:
        watch._places["c1"]._report = lambda body: asyncio.sleep(60)
    started = time.monotonic()
    await watch.close()
    assert time.monotonic() - started < 2
    assert len(heard.changes) == (2 if hub_answers else 1)
    ours = {t for t in asyncio.all_tasks() - others if t.get_name().startswith("change")}
    assert not ours and all(a.rest_client.pool_manager.closed for a in world.opened)


async def test_at_most_two_clusters_are_read_at_once(world, heard, watch):
    world.infos = [SimpleNamespace(id=f"c{n}", name="x", source="file") for n in range(5)]
    world.server.hanging_groups.add("apps")
    watch.start()
    # All five were asked whether they are there, and two of them are being read.
    await until(lambda: world.server.paths.count("/api") == 5)
    await until(lambda: world.server.paths.count("/api/v1/nodes") == 2)
    await asyncio.sleep(0.2)
    assert world.server.paths.count("/api/v1/nodes") == 2


async def test_the_kubernetes_app_reports_to_the_hub(world, tmp_path):
    """The real app and hub: from the cluster to `GET /api/changes`."""
    events = live(world.server, DEPLOYMENTS)
    async with (
        split(tmp_path, kubeconfig_for(world.server), apps=("kubernetes",)) as s,
        httpx.AsyncClient(base_url=s.public) as http,
    ):

        async def answer(done) -> dict:
            async with asyncio.timeout(10):
                while not done(body := (await http.get("/api/changes")).json()):
                    await asyncio.sleep(0.05)
            return body

        def watched(body: dict) -> bool:
            return [p["state"] for p in body["places"]] == ["watching"]

        await answer(watched)
        events.put_nowait(("MODIFIED", deployment(image="web:1.5")))
        body = await answer(lambda body: body["changes"])
        assert [(c["name"], c["action"]) for c in body["changes"]] == [("web", "changed")]
        [cluster] = (await http.get("/api/clusters")).json()
        assert body["places"][0]["id"] == cluster["id"]
        world.server.mode = "unauthorized"
        await answer(lambda body: not watched(body))
        # Back at once, and not only after the next question to the cluster.
        change_watch.PROBE_SECONDS = 60  # `fast` puts it back
        world.server.mode = "ok"
        body = await answer(watched)
        assert len(body["places"][0]["gaps"]) == 1
