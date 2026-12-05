"""A saved copy of a ready-made view offers its newer version: a new copy remembers its view, an
old copy is matched only when it is unambiguous, the update keeps what the user changed, and no
update is offered while the view is unchanged or couldn't be checked."""

import copy
import time
from dataclasses import replace
from urllib.parse import quote

from omnikrux.monitoring.dashboards.loki_labels import LokiFacts
from omnikrux.monitoring.dashboards.ready_history import EARLIER
from omnikrux.monitoring.dashboards.ready_made import (
    CPU_BUSY,
    CPU_REQUESTED,
    FULLEST_DISK,
    build_ready_made,
)
from omnikrux.monitoring.dashboards.ready_update import view_digest
from omnikrux.monitoring.dashboards.schema import validate_dashboard
from tests.monitoring.test_dashboards_api import (
    DEAD,
    NODE_METRICS,
    _nulled,
    _project,
    _prometheus,
    _prometheus_ids,
)
from tests.monitoring.test_ready_made import add_loki, kube_project, link_loki

API = "/api/monitoring"
DASHBOARDS = f"{API}/dashboards"
# Cluster health's CPU requested before M7 (it counted finished and unscheduled Pods: 273 %).
ALPHA1_CPU_REQUESTED = (
    'sum(kube_pod_container_resource_requests{resource="cpu"})'
    ' / sum(kube_node_status_allocatable{resource="cpu"})'
)
OTEL_LINE = {
    "cluster": "a",
    "k8s_namespace_name": "shop",
    "k8s_pod_name": "api-1",
    "detected_level": "info",
}


def services(app):
    return app.state.monitoring


def url(id: str) -> str:
    return f"{DASHBOARDS}/{quote(id, safe='')}"


async def view_of(http, pid: str, key: str) -> dict:
    response = await http.get(url(f"ready:{pid}:{key}"))
    assert response.status_code == 200, response.text
    return response.json()["spec"]


async def ready_update(http, id: str):
    response = await http.get(f"{url(id)}/ready-update")
    assert response.status_code == 200, response.text
    return response.json()


async def copy_ready(http, pid: str, key: str, owner_id: str | None = None) -> dict:
    response = await http.post(
        f"{DASHBOARDS}/copy",
        json={
            "from_id": f"ready:{pid}:{key}",
            "owner_kind": "project",
            "owner_id": owner_id or pid,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def old_copy(app, owner_id: str, spec: dict, copied_from: str, owner_kind="project"):
    """A copy made before copies remembered their view: version 1 says only where it came from."""
    doc = validate_dashboard(spec, owner_kind=owner_kind)
    return await services(app).dashboards.create(
        owner_kind, owner_id, doc, origin="copied", copied_from=copied_from
    )


async def stale(app, dashboard_id: str) -> None:
    """The copy's view as remembered is an older one."""
    store = services(app).dashboards
    origin = await store.ready_origin(dashboard_id)
    assert origin is not None
    async with services(app).sessionmaker.begin() as session:
        await store.put_ready_origin(session, dashboard_id, replace(origin, digest="0" * 64))


def by_id(doc: dict) -> dict:
    return {p["id"]: p for p in doc["panels"]}


def with_expr(spec: dict, panel_id: str, expr: str, title: str | None = None) -> dict:
    out = copy.deepcopy(spec)
    panel = by_id(out)[panel_id]
    panel["queries"][0]["expr"] = expr
    if title is not None:
        panel["title"] = title
    return out


def old_cluster(view: dict) -> dict:
    return with_expr(view, "p-5", ALPHA1_CPU_REQUESTED)


# --- New copies ---------------------------------------------------------------------------------


async def test_a_new_copy_remembers_its_view(monitoring_app, kube_cluster, fake_prometheus):
    http, app = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    view = await view_of(http, pid, "cluster")
    made = await copy_ready(http, pid, "cluster")
    assert made["ready_copy_of"] == "Cluster health"

    origin = await services(app).dashboards.ready_origin(made["id"])
    assert origin is not None
    assert (origin.project_id, origin.key) == (pid, "cluster")
    assert origin.digest == view_digest(view)
    assert origin.panels == {p["id"]: p["id"] for p in view["panels"]}
    assert origin.copied_at is not None and origin.updated_at is None

    got = (await http.get(url(made["id"]))).json()
    assert got["ready_copy_of"] == "Cluster health"
    # A saved dashboard that isn't a copy of a view, and the view itself, say nothing.
    other = await http.post(
        DASHBOARDS,
        json={"owner_kind": "project", "owner_id": pid, "spec": {"schemaVersion": 1, "title": "x"}},
    )
    assert other.json()["ready_copy_of"] is None
    assert (await http.get(url(f"ready:{pid}:cluster"))).json()["ready_copy_of"] is None


def test_view_digest_ignores_the_prometheus_pick():
    a = build_ready_made("nodes", kind="kubernetes", has_loki=False, prometheus_id="a")
    b = build_ready_made("nodes", kind="kubernetes", has_loki=False, prometheus_id="b")
    none = build_ready_made("nodes", kind="kubernetes", has_loki=False)
    assert view_digest(a) == view_digest(b) == view_digest(none)
    assert len(view_digest(a)) == 64
    # The document's own title, description, time and refresh aren't the view's panels.
    assert view_digest(a | {"title": "Mine", "description": "x", "refresh": "1m"}) == view_digest(a)
    # A query, a layout, an option, a legend or a variable's match is a change.
    assert view_digest(with_expr(a, "p-1", "up")) != view_digest(a)
    moved = copy.deepcopy(a)
    by_id(moved)["p-1"]["layout"]["y"] = 40
    assert view_digest(moved) != view_digest(a)
    unit = copy.deepcopy(a)
    by_id(unit)["p-1"]["options"]["unit"] = "short"
    assert view_digest(unit) != view_digest(a)
    legend = copy.deepcopy(a)
    by_id(legend)["p-1"]["queries"][0]["legend"] = "{{instance}}"
    assert view_digest(legend) != view_digest(a)
    match = copy.deepcopy(a)
    match["variables"][0]["match"] = "up"
    assert view_digest(match) != view_digest(a)


async def test_no_update_while_the_view_is_unchanged(monitoring_app, kube_cluster, fake_prometheus):
    http, _ = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    made = await copy_ready(http, pid, "cluster")
    assert await ready_update(http, made["id"]) is None
    # The user's own changes aren't the view's.
    spec = made["spec"] | {"title": "My cluster"}
    by_id(spec)["p-1"]["layout"] = {"x": 0, "y": 40, "w": 6, "h": 4}
    saved = await http.put(url(made["id"]), json={"base_version": 1, "spec": spec})
    assert saved.status_code == 200, saved.text
    assert saved.json()["ready_copy_of"] == "Cluster health"
    assert await ready_update(http, made["id"]) is None


# --- The merge ----------------------------------------------------------------------------------


async def test_the_update_replaces_view_panels_and_keeps_the_rest(
    monitoring_app, kube_cluster, fake_prometheus
):
    http, app = monitoring_app
    project = await kube_project(http, kube_cluster, fake_prometheus)
    pid, linked = project["id"], project["links"][0]["source_id"]
    made = await copy_ready(http, pid, "nodes")
    spec = copy.deepcopy(made["spec"]) | {"title": "My nodes"}
    panels = by_id(spec)
    # A view panel moved, given an old query and re-pointed at the project's Prometheus.
    panels["p-1"]["layout"] = {"x": 0, "y": 60, "w": 12, "h": 8}
    panels["p-1"]["queries"][0]["expr"] = "1 - avg(rate(node_cpu_seconds_total[5m]))"
    panels["p-1"]["queries"][0]["source"]["id"] = linked
    # An alert on a view panel.
    panels["p-2"]["alert"] = {"name": "Memory high", "query": "A", "op": "above", "threshold": 0.9}
    # A view panel removed, and one of the user's own.
    spec["panels"] = [p for p in spec["panels"] if p["id"] != "p-3"]
    mine = copy.deepcopy(panels["p-5"]) | {"id": "p-20", "title": "My panel"}
    mine["layout"] = {"x": 0, "y": 70, "w": 12, "h": 8}
    mine["queries"][0]["expr"] = "up"
    spec["panels"].append(mine)
    spec["variables"][0]["default"] = ["n1"]
    saved = await http.put(url(made["id"]), json={"base_version": 1, "spec": spec})
    assert saved.status_code == 200, saved.text
    await stale(app, made["id"])

    update = await ready_update(http, made["id"])
    assert update is not None
    assert (update["key"], update["title"]) == ("nodes", "Node health")
    assert update["digest"] == view_digest(await view_of(http, pid, "nodes"))
    doc = update["document"]
    assert validate_dashboard(doc, owner_kind="project") == doc
    out = by_id(doc)
    assert doc["title"] == "My nodes"
    assert doc["variables"] == saved.json()["spec"]["variables"]
    assert doc["variables"][0]["default"] == ["n1"]
    # Replaced: the view's query; kept: the copy's layout and its Prometheus (still linked).
    assert out["p-1"]["queries"][0]["expr"] == CPU_BUSY
    assert out["p-1"]["layout"] == {"x": 0, "y": 60, "w": 12, "h": 8}
    assert out["p-1"]["queries"][0]["source"]["id"] == linked
    assert out["p-2"]["alert"]["name"] == "Memory high"
    # The removed view panel stays removed; the user's panel stays as it was.
    assert "p-3" not in out
    assert out["p-20"] == by_id(saved.json()["spec"])["p-20"]
    # The map still knows the removed panel, so a later update doesn't bring it back.
    assert update["panels"]["p-3"] == "-" and update["panels"]["p-1"] == "p-1"
    assert "p-20" not in update["panels"].values()
    # Reading the update changes nothing.
    assert (await http.get(url(made["id"]))).json()["version"] == 2


async def test_the_update_adds_new_panels_and_their_variables(
    monitoring_app, linked_project, fake_loki
):
    http, app = monitoring_app
    pid = linked_project.project_id
    await link_loki(http, pid, await add_loki(http, fake_loki.url))
    fake_loki.stream_lines = [(OTEL_LINE, [(int(time.time() * 1e9) - 10**9, "hello")])]
    g = "k8s_namespace_name"
    sel = f'{{{g}=~".+"}}'
    # The Logs overview as copied before Recent lines and the Namespace variable came.
    old = {
        "schemaVersion": 1,
        "title": "Logs overview",
        "panels": [
            _logs_panel(
                "p-1",
                "timeseries",
                "Log lines per second",
                (0, 0, 24, 8),
                f"sum by ({g}) (rate({sel}[$__rate_interval]))",
            ),
            _logs_panel(
                "p-2",
                "timeseries",
                "Errors and warnings",
                (0, 8, 12, 8),
                f'sum(count_over_time({sel} |~ "(?i)(error|fatal|panic)" [$__interval]))',
            ),
            _logs_panel(
                "p-3",
                "bar",
                "Noisiest streams",
                (12, 8, 12, 8),
                f"topk(10, sum by ({g}) (count_over_time({sel}[$__range])))",
            ),
            _logs_panel(
                "p-4",
                "logs",
                "Recent error lines",
                (0, 16, 24, 10),
                f'{sel} |~ "(?i)(error|fatal|panic)"',
            ),
        ],
    }
    made = await old_copy(app, pid, old, "Logs overview")
    assert (await http.get(url(made.id))).json()["ready_copy_of"] == "Logs overview"

    update = await ready_update(http, made.id)
    assert update is not None and update["key"] == "logs"
    view = await view_of(http, pid, "logs")
    doc = update["document"]
    out, theirs = by_id(doc), by_id(view)
    assert [v["name"] for v in doc["variables"]] == ["namespace"]
    assert doc["variables"][0] == view["variables"][0]
    for pid_ in ("p-1", "p-2", "p-3", "p-4"):
        assert out[pid_]["queries"] == theirs[pid_]["queries"]
        assert out[pid_]["layout"] == by_id(made.spec)[pid_]["layout"]
    # Recent lines is new: added below the others, at the view's size.
    assert out["p-5"]["title"] == "Recent lines"
    assert out["p-5"]["layout"] == {"x": 0, "y": 26, "w": 24, "h": 12}
    assert out["p-5"]["queries"] == theirs["p-5"]["queries"]
    assert update["panels"] == {f"p-{n}": f"p-{n}" for n in range(1, 6)}


def _logs_panel(id: str, kind: str, title: str, at: tuple, expr: str) -> dict:
    x, y, w, h = at
    return {
        "id": id,
        "type": kind,
        "title": title,
        "layout": {"x": x, "y": y, "w": w, "h": h},
        "queries": [{"ref": "A", "source": {"type": "loki", "id": None}, "expr": expr}],
    }


# --- Old copies ---------------------------------------------------------------------------------


async def test_an_old_copy_matches_only_when_unambiguous(monitoring_app, linked_project):
    http, app = monitoring_app
    pid = linked_project.project_id
    view = await view_of(http, pid, "nodes")
    alpha1_disk = next(q for q in EARLIER["nodes"]["p-4"].queries if q != FULLEST_DISK)
    old = with_expr(_nulled(view), "p-4", alpha1_disk, title="Root disk used")
    # Node health at alpha.1 chose nodes by their address.
    old["variables"].append(
        old["variables"][0] | {"name": "instance", "labelName": "instance", "default": "all"}
    )

    # The title it was copied from and an earlier query text: a match.
    matched = await old_copy(app, pid, old, "Node health")
    assert (await http.get(url(matched.id))).json()["ready_copy_of"] == "Node health"
    update = await ready_update(http, matched.id)
    assert update is not None
    disk = by_id(update["document"])["p-4"]
    assert disk["title"] == "Fullest disk" and disk["queries"][0]["expr"] == FULLEST_DISK
    assert set(update["panels"]) == {p["id"] for p in view["panels"]}

    # Every view query rewritten by hand: nothing is the view's any more.
    mine = copy.deepcopy(old) | {"title": "Rewritten"}
    for panel in mine["panels"]:
        panel["queries"][0]["expr"] = f"up{{panel={panel['id']!r}}}".replace("'", '"')
    rewritten = await old_copy(app, pid, mine, "Node health")
    assert (await http.get(url(rewritten.id))).json()["ready_copy_of"] is None
    assert await ready_update(http, rewritten.id) is None

    # Copied from something that isn't a view's title.
    elsewhere = await old_copy(app, pid, old | {"title": "Elsewhere"}, "Hosts")
    assert (await http.get(url(elsewhere.id))).json()["ready_copy_of"] is None
    assert await ready_update(http, elsewhere.id) is None

    # A group's copy: no project tells which view it is.
    group = await http.post(f"{API}/groups", json={"name": "Ops", "project_ids": [pid]})
    assert group.status_code == 201, group.text
    in_group = await old_copy(app, group.json()["id"], old, "Node health", owner_kind="group")
    assert (await http.get(url(in_group.id))).json()["ready_copy_of"] is None
    assert await ready_update(http, in_group.id) is None

    # A dashboard created (not copied) with the same panels.
    created = await http.post(
        DASHBOARDS,
        json={"owner_kind": "project", "owner_id": pid, "spec": old | {"title": "Made"}},
    )
    assert created.json()["ready_copy_of"] is None


# Node health at alpha.1 chose nodes by their address, in a variable named `instance`.
ALPHA1_NODE = {
    "name": "instance",
    "label": "Node",
    "type": "labelValues",
    "source": {"type": "prometheus", "id": None},
    "labelName": "instance",
    "match": "node_uname_info",
    "multi": True,
    "includeAll": True,
    "default": "all",
}


def alpha1_nodes(view: dict) -> dict:
    """Node health as copied at alpha.1: its panels read `$instance`, its one variable."""
    old = _nulled(view)
    earlier = EARLIER["nodes"]
    old["panels"] = [
        p
        for p in old["panels"]
        if p["id"] in earlier and any("$instance" in q for q in earlier[p["id"]].queries)
    ]
    for panel in old["panels"]:
        panel["queries"][0]["expr"] = min(
            q for q in earlier[panel["id"]].queries if "$instance" in q
        )
    old["variables"] = [copy.deepcopy(ALPHA1_NODE)]
    return old


def exprs(doc: dict) -> list[str]:
    return [q["expr"] for p in doc["panels"] for q in p["queries"]]


async def test_an_old_node_health_copy_gets_one_node_picker(monitoring_app, linked_project):
    http, app = monitoring_app
    pid = linked_project.project_id
    view = await view_of(http, pid, "nodes")
    made = await old_copy(app, pid, alpha1_nodes(view), "Node health")
    update = await ready_update(http, made.id)
    assert update is not None
    doc = update["document"]
    # The view's own variable, renamed since, is replaced by the view's current one.
    assert [(v["name"], v["label"], v["labelName"]) for v in doc["variables"]] == [
        ("node", "Node", "nodename")
    ]
    assert not any("$instance" in e for e in exprs(doc))
    assert all("$node" in e for e in exprs(doc) if "node_" in e)


async def test_the_old_variable_stays_while_a_panel_of_the_users_reads_it(
    monitoring_app, linked_project
):
    http, app = monitoring_app
    pid = linked_project.project_id
    view = await view_of(http, pid, "nodes")
    old = alpha1_nodes(view)
    mine = copy.deepcopy(old["panels"][0]) | {
        "id": "p-20",
        "title": "Load (5 min)",
        "layout": {"x": 0, "y": 60, "w": 12, "h": 8},
    }
    mine["queries"][0]["expr"] = 'node_load5{instance=~"$instance"}'
    old["panels"].append(mine)
    made = await old_copy(app, pid, old, "Node health")
    update = await ready_update(http, made.id)
    assert update is not None
    doc = update["document"]
    # Its values are addresses, not node names: the user's panel keeps reading it, untouched.
    assert [v["name"] for v in doc["variables"]] == ["instance", "node"]
    assert by_id(doc)["p-20"]["queries"][0]["expr"] == 'node_load5{instance=~"$instance"}'


async def test_a_variable_the_user_changed_stays(monitoring_app, linked_project):
    http, app = monitoring_app
    pid = linked_project.project_id
    view = await view_of(http, pid, "nodes")
    old = alpha1_nodes(view)
    old["variables"][0]["match"] = 'node_uname_info{job="node"}'
    made = await old_copy(app, pid, old, "Node health")
    update = await ready_update(http, made.id)
    assert update is not None
    doc = update["document"]
    assert [(v["name"], v["match"]) for v in doc["variables"]] == [
        ("instance", 'node_uname_info{job="node"}'),
        ("node", "node_uname_info"),
    ]


async def test_an_old_copy_keeps_what_the_user_removed_or_rewrote(monitoring_app, linked_project):
    http, app = monitoring_app
    pid = linked_project.project_id
    view = await view_of(http, pid, "nodes")
    alpha1_disk = next(q for q in EARLIER["nodes"]["p-4"].queries if q != FULLEST_DISK)
    old = with_expr(_nulled(view), "p-4", alpha1_disk, title="Root disk used")
    old["variables"].append(
        old["variables"][0] | {"name": "instance", "labelName": "instance", "default": "all"}
    )
    # Load (p-3) deleted; Memory used (p-2) keeps its id and title with a query of the user's.
    old["panels"] = [p for p in old["panels"] if p["id"] != "p-3"]
    old = with_expr(old, "p-2", "my_memory_query")
    made = await old_copy(app, pid, old, "Node health")
    update = await ready_update(http, made.id)
    assert update is not None
    out = by_id(update["document"])
    # Neither comes back or doubles: the deleted one stays deleted, the rewritten one the user's.
    assert "p-3" not in out
    assert out["p-2"] == by_id(made.spec)["p-2"]
    titles = [p["title"] for p in update["document"]["panels"]]
    assert titles.count("Memory used") == 1 and "Load (1 min)" not in titles
    assert len(update["document"]["panels"]) == len(made.spec["panels"])
    assert update["panels"]["p-3"] == "-" and update["panels"]["p-2"] == "-"
    assert out["p-4"]["queries"][0]["expr"] == FULLEST_DISK


async def test_a_panel_that_takes_a_removed_view_panels_id_stays_the_users(
    monitoring_app, kube_cluster, fake_prometheus
):
    http, app = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    made = await copy_ready(http, pid, "nodes")
    # Load (p-3) removed and saved: the copy's map says the view panel is gone here.
    spec = copy.deepcopy(made["spec"])
    spec["panels"] = [p for p in spec["panels"] if p["id"] != "p-3"]
    saved = await http.put(url(made["id"]), json={"base_version": 1, "spec": spec})
    assert saved.status_code == 200, saved.text
    origin = await services(app).dashboards.ready_origin(made["id"])
    assert origin.panels["p-3"] == "-"
    # Later the user adds a panel of their own that takes the free id p-3.
    mine = copy.deepcopy(by_id(made["spec"])["p-5"]) | {"id": "p-3", "title": "Mine"}
    mine["layout"] = {"x": 0, "y": 70, "w": 12, "h": 8}
    mine["queries"][0]["expr"] = "up"
    spec["panels"].append(mine)
    spec = with_expr(spec, "p-1", "1 - avg(rate(node_cpu_seconds_total[5m]))")
    saved = await http.put(url(made["id"]), json={"base_version": 2, "spec": spec})
    assert saved.status_code == 200, saved.text
    await stale(app, made["id"])
    update = await ready_update(http, made["id"])
    assert update is not None
    out = by_id(update["document"])
    assert out["p-3"] == by_id(saved.json()["spec"])["p-3"]
    assert "Load (1 min)" not in [p["title"] for p in update["document"]["panels"]]
    assert out["p-1"]["queries"][0]["expr"] == CPU_BUSY


async def test_restoring_an_earlier_version_offers_the_update_again(
    monitoring_app, kube_cluster, fake_prometheus
):
    http, app = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    made = await old_copy(
        app, pid, old_cluster(await view_of(http, pid, "cluster")), "Cluster health"
    )
    update = await ready_update(http, made.id)
    saved = await http.put(
        url(made.id),
        json={
            "base_version": 1,
            "spec": update["document"],
            "ready_digest": update["digest"],
            "ready_panels": update["panels"],
        },
    )
    assert saved.status_code == 200, saved.text
    assert await ready_update(http, made.id) is None
    # Back to the version from before the update: the 273 % query again, so the update again.
    restored = await http.post(f"{url(made.id)}/versions/1/restore", json={"base_version": 2})
    assert restored.status_code == 200, restored.text
    assert restored.json()["ready_copy_of"] == "Cluster health"
    again = await ready_update(http, made.id)
    assert again is not None
    assert by_id(again["document"])["p-5"]["queries"][0]["expr"] == CPU_REQUESTED


async def test_a_restore_keeps_what_the_user_removed(monitoring_app, kube_cluster, fake_prometheus):
    http, app = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    made = await copy_ready(http, pid, "nodes")
    store = services(app).dashboards
    # v2: the user deletes Load (p-3); Network sent (p-6) isn't there either, because the view
    # as copied didn't have it yet (so the row's map doesn't name it).
    v2 = copy.deepcopy(made["spec"])
    v2["panels"] = [p for p in v2["panels"] if p["id"] not in ("p-3", "p-6")]
    saved = await http.put(url(made["id"]), json={"base_version": 1, "spec": v2})
    assert saved.status_code == 200, saved.text
    origin = await store.ready_origin(made["id"])
    panels = {v: c for v, c in origin.panels.items() if v != "p-6"}
    async with services(app).sessionmaker.begin() as session:
        await store.put_ready_origin(
            session, made["id"], replace(origin, digest="0" * 64, panels=panels)
        )
    # v3: the update adds Network sent and is saved; v4: saved again.
    update = await ready_update(http, made["id"])
    assert update is not None and "p-6" in by_id(update["document"])
    assert "p-3" not in by_id(update["document"])
    saved = await http.put(
        url(made["id"]),
        json={
            "base_version": 2,
            "spec": update["document"],
            "ready_digest": update["digest"],
            "ready_panels": update["panels"],
        },
    )
    assert saved.status_code == 200, saved.text
    v4 = saved.json()["spec"] | {"title": "My nodes"}
    saved = await http.put(url(made["id"]), json={"base_version": 3, "spec": v4})
    assert saved.status_code == 200, saved.text
    # Back to v2, the version right after the delete.
    restored = await http.post(f"{url(made['id'])}/versions/2/restore", json={"base_version": 4})
    assert restored.status_code == 200, restored.text
    again = await ready_update(http, made["id"])
    assert again is not None
    out = by_id(again["document"])
    # Load stays deleted; Network sent, which only the update had added, is offered again.
    assert "p-3" not in out and again["panels"]["p-3"] == "-"
    assert out["p-6"]["title"] == "Network sent"


async def test_a_failing_ready_check_never_fails_a_write(
    monitoring_app, kube_cluster, fake_prometheus, monkeypatch
):
    from omnikrux.monitoring.dashboards import api

    http, _ = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    made = await copy_ready(http, pid, "cluster")

    async def broken(*args, **kwargs):
        raise ValueError("a damaged row")

    monkeypatch.setattr(api, "ready_copy_title", broken)
    saved = await http.put(
        url(made["id"]), json={"base_version": 1, "spec": made["spec"] | {"title": "Mine"}}
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == 2 and saved.json()["ready_copy_of"] is None


async def test_an_old_cluster_health_copy_gets_the_scheduled_cpu_query(
    monitoring_app, kube_cluster, fake_prometheus
):
    http, app = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    view = await view_of(http, pid, "cluster")
    assert ALPHA1_CPU_REQUESTED in EARLIER["cluster"]["p-5"].queries
    made = await old_copy(app, pid, old_cluster(_nulled(view)), "Cluster health")
    update = await ready_update(http, made.id)
    assert update is not None
    assert by_id(update["document"])["p-5"]["queries"][0]["expr"] == CPU_REQUESTED
    # Everything else was the view's already.
    rest = [p for p in update["document"]["panels"] if p["id"] != "p-5"]
    assert rest == [p for p in made.spec["panels"] if p["id"] != "p-5"]


async def test_an_unchanged_old_copy_gets_no_update(monitoring_app, kube_cluster, fake_prometheus):
    http, app = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    view = await view_of(http, pid, "cluster")
    # Saved before M8: the same view, its tables without `valueColumn` (stored as it was sent).
    old = copy.deepcopy(view)
    tables = [p for p in old["panels"] if p["type"] == "table"]
    assert tables
    for panel in tables:
        del panel["options"]["valueColumn"]
    made = await services(app).dashboards.create(
        "project", pid, old, origin="copied", copied_from="Cluster health"
    )
    assert "valueColumn" not in by_id(made.spec)[tables[0]["id"]]["options"]
    assert (await http.get(url(made.id))).json()["ready_copy_of"] == "Cluster health"
    assert await ready_update(http, made.id) is None


async def test_the_update_fills_a_null_prometheus_from_the_proved_pick(
    monitoring_app, fake_prometheus
):
    from tests.monitoring.fakes import serve_fake_prometheus

    http, app = monitoring_app
    async with serve_fake_prometheus() as second:
        for fake in (fake_prometheus, second):
            fake.label_values_from_series = True
        # The operator's Prometheus comes first and has no node-exporter; the second has it.
        fake_prometheus.series = [{"__name__": "container_cpu_usage_seconds_total"}]
        second.series = [{"__name__": n} for n in NODE_METRICS]
        operator = await _prometheus(http, fake_prometheus.url, "Operator Prometheus")
        plain = await _prometheus(http, second.url, "Prometheus")
        dev = await _project(http, "Dev", [operator, plain])
        # The user's saved Node health: every id null (P1), so it read the operator's.
        view = await view_of(http, dev, "nodes")
        made = await old_copy(app, dev, _nulled(view), "Node health")
        assert _prometheus_ids(made.spec) == {None}
        update = await ready_update(http, made.id)
        assert update is not None
        assert _prometheus_ids(update["document"]) == {plain}


async def test_a_copy_in_another_project_updates_from_its_own_projects_view(
    monitoring_app, kube_cluster, fake_prometheus, linked_project
):
    http, app = monitoring_app
    kube = (await kube_project(http, kube_cluster, fake_prometheus, name="Kube"))["id"]
    # Copied from a Kubernetes project (it has Node conditions) into a custom one (it doesn't).
    made = await copy_ready(http, kube, "nodes", owner_id=linked_project.project_id)
    assert "p-7" in by_id(made["spec"])
    origin = await services(app).dashboards.ready_origin(made["id"])
    assert origin.project_id == kube
    await stale(app, made["id"])
    update = await ready_update(http, made["id"])
    assert update is not None
    assert "p-7" not in by_id(update["document"])
    assert update["digest"] == view_digest(await view_of(http, linked_project.project_id, "nodes"))


# --- Honesty ------------------------------------------------------------------------------------


async def test_no_update_when_the_view_could_not_be_checked(
    monitoring_app, kube_cluster, fake_prometheus, linked_project
):
    http, app = monitoring_app

    class Dead:
        url = DEAD

    # The Prometheus can't be read: an old copy still says where it comes from, but no update.
    pid = (await kube_project(http, kube_cluster, Dead(), name="Down"))["id"]
    view = build_ready_made("cluster", kind="kubernetes", has_loki=False)
    made = await old_copy(app, pid, old_cluster(view), "Cluster health")
    assert (await http.get(url(made.id))).json()["ready_copy_of"] == "Cluster health"
    assert await ready_update(http, made.id) is None

    # The Loki's labels can't be read: the Logs overview would look changed.
    shop = linked_project.project_id
    await link_loki(http, shop, await add_loki(http, DEAD))
    logs = build_ready_made("logs", kind="custom", has_loki=True)
    old_logs = with_expr(logs, "p-1", next(iter(EARLIER["logs"]["p-1"].queries)))
    made = await old_copy(app, shop, old_logs, "Logs overview")
    assert await ready_update(http, made.id) is None


async def test_no_update_when_the_level_sample_failed(monitoring_app, linked_project, fake_loki):
    http, app = monitoring_app
    pid = linked_project.project_id
    await link_loki(http, pid, await add_loki(http, fake_loki.url))
    fake_loki.stream_lines = [(OTEL_LINE, [(int(time.time() * 1e9) - 10**9, "hello")])]
    made = await copy_ready(http, pid, "logs")
    # An older view's query in the copy, and an older view remembered: an update is offered.
    spec = with_expr(made["spec"], "p-1", 'sum(rate({k8s_namespace_name=~".+"}[1m]))')
    saved = await http.put(url(made["id"]), json={"base_version": 1, "spec": spec})
    assert saved.status_code == 200, saved.text
    await stale(app, made["id"])
    assert await ready_update(http, made["id"]) is not None
    # The level sample fails: the view would fall back to the level words of the lines.
    fake_loki.fail_paths["/loki/api/v1/query_range"] = 500
    services(app).dashboards.ready_cache.clear()  # an answer is kept 30 s
    assert await ready_update(http, made["id"]) is None


# --- Saving the update --------------------------------------------------------------------------


async def test_saving_with_the_digest_records_it(monitoring_app, kube_cluster, fake_prometheus):
    http, app = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    made = await old_copy(
        app, pid, old_cluster(await view_of(http, pid, "cluster")), "Cluster health"
    )
    assert await services(app).dashboards.ready_origin(made.id) is None
    update = await ready_update(http, made.id)
    saved = await http.put(
        url(made.id),
        json={
            "base_version": 1,
            "spec": update["document"],
            "ready_digest": update["digest"],
            "ready_panels": update["panels"],
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["ready_copy_of"] == "Cluster health"
    origin = await services(app).dashboards.ready_origin(made.id)
    assert origin is not None
    assert (origin.project_id, origin.key, origin.digest) == (pid, "cluster", update["digest"])
    assert origin.panels == update["panels"] and origin.updated_at is not None
    assert await ready_update(http, made.id) is None


async def test_a_wrong_digest_is_ignored(monitoring_app, kube_cluster, fake_prometheus):
    http, app = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    made = await old_copy(
        app, pid, old_cluster(await view_of(http, pid, "cluster")), "Cluster health"
    )
    update = await ready_update(http, made.id)
    # A panel map that names a panel the view doesn't have: saved, nothing remembered.
    unknown = update["panels"] | {"p-99": "p-99"}
    saved = await http.put(
        url(made.id),
        json={
            "base_version": 1,
            "spec": made.spec,
            "ready_digest": update["digest"],
            "ready_panels": unknown,
        },
    )
    assert saved.status_code == 200, saved.text
    assert await services(app).dashboards.ready_origin(made.id) is None
    # A digest that isn't the view's: saved, nothing remembered.
    saved = await http.put(
        url(made.id),
        json={
            "base_version": 2,
            "spec": update["document"],
            "ready_digest": "0" * 64,
            "ready_panels": update["panels"],
        },
    )
    assert saved.status_code == 200, saved.text
    assert saved.json()["version"] == 3
    assert await services(app).dashboards.ready_origin(made.id) is None


def test_the_logs_overview_digest_ignores_the_sampled_level_field():
    def logs(level):
        facts = LokiFacts(frozenset({"namespace"}), None, level, True)
        return build_ready_made("logs", kind="kubernetes", has_loki=True, loki=facts)

    a, b, none = logs("level"), logs("detected_level"), logs(None)
    assert view_digest(a) == view_digest(b) == view_digest(none)
    # A change in a panel that doesn't read the level still counts.
    assert view_digest(with_expr(a, "p-3", "{x}")) != view_digest(a)


async def test_opening_an_ordinary_dashboard_reads_no_version_list(
    monitoring_app, linked_project, monkeypatch
):
    from omnikrux.monitoring.dashboards.store import DashboardStore

    http, _ = monitoring_app
    made = (
        await http.post(
            DASHBOARDS,
            json={
                "owner_kind": "project",
                "owner_id": linked_project.project_id,
                "spec": {"schemaVersion": 1, "title": "Plain"},
            },
        )
    ).json()
    calls: list[str] = []
    real = DashboardStore.versions

    async def counting(self, id):
        calls.append(id)
        return await real(self, id)

    monkeypatch.setattr(DashboardStore, "versions", counting)
    assert (await http.get(url(made["id"]))).json()["ready_copy_of"] is None
    assert calls == []


async def test_invalid_merge_reports_reason(
    monitoring_app, kube_cluster, fake_prometheus, monkeypatch
):
    from omnikrux.monitoring.dashboards import ready_update as module
    from omnikrux.monitoring.dashboards.schema import DashboardInvalid, Problem

    http, app = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    made = await copy_ready(http, pid, "cluster")
    await stale(app, made["id"])

    def refuse(*args, **kwargs):
        raise DashboardInvalid((Problem("panels[0].id", "clashes"),))

    monkeypatch.setattr(module, "validate_dashboard", refuse)
    update = await ready_update(http, made["id"])
    assert update["blocked"] == "Update blocked: panels[0].id: clashes"
    assert update["document"] == made["spec"] and update["panels"] == {}


async def test_the_update_answer_is_kept_until_the_copy_is_saved(
    monitoring_app, kube_cluster, fake_prometheus, monkeypatch
):
    from omnikrux.monitoring.dashboards import api as dashboards_api

    http, _ = monitoring_app
    pid = (await kube_project(http, kube_cluster, fake_prometheus))["id"]
    made = await copy_ready(http, pid, "cluster")
    real, calls = dashboards_api.ready_update_for, []

    async def counted(services, record):
        calls.append(record.version)
        return await real(services, record)

    monkeypatch.setattr(dashboards_api, "ready_update_for", counted)
    for _ in range(3):
        assert await ready_update(http, made["id"]) is None
    assert calls == [1]
    # A save moves the version on: the next read asks again.
    spec = made["spec"] | {"title": "My cluster"}
    saved = await http.put(url(made["id"]), json={"base_version": 1, "spec": spec})
    assert saved.status_code == 200, saved.text
    assert await ready_update(http, made["id"]) is None
    assert calls == [1, 2]
