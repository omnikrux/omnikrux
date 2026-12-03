"""The dashboards API: create, save, versions, restore, copy and delete, each audited before the
change; refusals answer `{code, message}` in plain words; dashboards appear in the tree."""

from omnikrux.audit.store import AuditUnavailable

API = "/api/monitoring"
DASHBOARDS = f"{API}/dashboards"
CONFLICT = (
    "This dashboard was saved somewhere else since you started (version {}). "
    "Review the differences before saving."
)
DASHBOARD_GONE = "That dashboard no longer exists."
OWNER_GONE = "That project or group no longer exists."
GROUP_ID = 'In a group dashboard each project uses its own source, so "id" must be null.'
QUERY_TEXT = 'rate(http_requests_total{job="api-SECRET-7"}[5m])'


def doc(title: str, panels: int = 1, source_id: str | None = None) -> dict:
    """A dashboard document with `panels` stat panels stacked down the left."""
    return {
        "schemaVersion": 1,
        "title": title,
        "panels": [
            {
                "id": f"p-{i + 1}",
                "type": "stat",
                "title": f"Panel {i + 1}",
                "layout": {"x": 0, "y": 4 * i, "w": 6, "h": 4},
                "queries": [
                    {
                        "ref": "A",
                        "source": {"type": "prometheus", "id": source_id},
                        "expr": QUERY_TEXT,
                    }
                ],
            }
            for i in range(panels)
        ],
    }


async def monitoring_records(http) -> list[dict]:
    """Monitoring's audit records, oldest first."""
    records = (await http.get("/api/audit")).json()["records"]
    return [r for r in reversed(records) if r["app"] == "monitoring"]


async def create(http, owner_id: str, spec: dict, owner_kind: str = "project") -> dict:
    response = await http.post(
        DASHBOARDS, json={"owner_kind": owner_kind, "owner_id": owner_id, "spec": spec}
    )
    assert response.status_code == 201, response.text
    return response.json()


async def add_group(http, name: str, project_ids: list[str]) -> dict:
    response = await http.post(f"{API}/groups", json={"name": name, "project_ids": project_ids})
    assert response.status_code == 201, response.text
    return response.json()


async def test_create_save_and_versions_through_the_api(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid = linked_project.project_id
    r = await http.post(
        DASHBOARDS, json={"owner_kind": "project", "owner_id": pid, "spec": doc("API latency")}
    )
    assert r.status_code == 201, r.text
    d = r.json()
    assert d["version"] == 1 and d["owner_name"] == linked_project.project_name
    assert d["owner_kind"] == "project" and d["owner_id"] == pid and d["ready_made"] is False
    assert d["title"] == "API latency" and d["spec"]["panels"][0]["id"] == "p-1"
    assert d["created_at"] and d["updated_at"]

    r = await http.put(
        f"{DASHBOARDS}/{d['id']}", json={"base_version": 1, "spec": doc("API latency", panels=2)}
    )
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 2 and len(r.json()["spec"]["panels"]) == 2
    versions = (await http.get(f"{DASHBOARDS}/{d['id']}/versions")).json()
    assert [v["version"] for v in versions] == [2, 1]
    assert [(v["origin"], v["panel_count"], v["title"]) for v in versions] == [
        ("saved", 2, "API latency"),
        ("created", 1, "API latency"),
    ]
    one = (await http.get(f"{DASHBOARDS}/{d['id']}/versions/1")).json()
    assert one["version"] == 1 and len(one["spec"]["panels"]) == 1 and one["saved_at"]

    got = (await http.get(f"{DASHBOARDS}/{d['id']}")).json()
    assert got["version"] == 2 and got["owner_name"] == "Shop"
    listed = (await http.get(DASHBOARDS, params={"owner_kind": "project", "owner_id": pid})).json()
    assert [(s["title"], s["version"], s["panel_count"], s["ready_made"]) for s in listed] == [
        ("API latency", 2, 2, False)
    ]


async def test_unknown_dashboard_owner_and_version_say_so(monitoring_app, linked_project):
    http, _ = monitoring_app
    gone = await http.get(f"{DASHBOARDS}/nope")
    assert gone.status_code == 404
    assert gone.json() == {"detail": {"code": "not_found", "message": DASHBOARD_GONE}}
    for method, path, body in (
        ("PUT", f"{DASHBOARDS}/nope", {"base_version": 1, "spec": doc("A")}),
        ("GET", f"{DASHBOARDS}/nope/versions", None),
        ("POST", f"{DASHBOARDS}/nope/versions/1/restore", {"base_version": 1}),
        ("DELETE", f"{DASHBOARDS}/nope?version=1", None),
    ):
        r = await http.request(method, path, json=body)
        assert r.status_code == 404, (method, path)
        assert r.json()["detail"]["code"] == "not_found", (method, path)

    no_owner = await http.post(
        DASHBOARDS, json={"owner_kind": "group", "owner_id": "nope", "spec": doc("A")}
    )
    assert no_owner.status_code == 404
    assert no_owner.json() == {"detail": {"code": "unknown_owner", "message": OWNER_GONE}}

    d = await create(http, linked_project.project_id, doc("A"))
    for path in (f"{DASHBOARDS}/{d['id']}/versions/9", f"{DASHBOARDS}/{d['id']}/versions/x"):
        r = await http.get(path)
        assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found"
    assert (await monitoring_records(http))[-1]["action"] == "dashboard_add"


async def test_invalid_document_lists_problems(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid = linked_project.project_id
    spec = doc("API latency")
    spec["panels"][0]["layout"]["w"] = 30
    r = await http.post(DASHBOARDS, json={"owner_kind": "project", "owner_id": pid, "spec": spec})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["code"] == "invalid_dashboard"
    assert detail["message"] == "panels[0].layout.w: Use a whole number from 2 to 24."
    assert detail["problems"][0] == {
        "path": "panels[0].layout.w",
        "message": "Use a whole number from 2 to 24.",
    }

    async def refused(body) -> dict:
        response = await http.post(DASHBOARDS, json=body)
        assert response.status_code == 422, response.text
        assert set(response.json()["detail"]) >= {"code", "message"}
        return response.json()["detail"]

    not_object = await refused({"owner_kind": "project", "owner_id": pid, "spec": [1]})
    assert not_object["code"] == "invalid_dashboard"
    assert not_object["problems"] == [{"path": "", "message": "Expected an object."}]
    for body in (
        {"owner_kind": "project", "spec": doc("A")},
        {"owner_kind": "team", "owner_id": pid, "spec": doc("A")},
        {"owner_kind": "project", "owner_id": pid, "spec": doc("A"), "extra": 1},
        [1, 2],
    ):
        assert (await refused(body))["code"] == "bad_request"
    not_json = await http.post(
        DASHBOARDS, content=b"{nope", headers={"content-type": "application/json"}
    )
    assert not_json.status_code == 422 and not_json.json()["detail"]["code"] == "bad_request"
    stale = await http.request("DELETE", f"{DASHBOARDS}/x?version=one")
    assert stale.status_code == 422 and stale.json()["detail"]["code"] == "bad_request"
    owner = await http.get(DASHBOARDS, params={"owner_kind": "team"})
    assert owner.status_code == 422 and owner.json()["detail"]["code"] == "bad_request"
    assert (await http.get(DASHBOARDS)).json() == []
    assert not [r for r in await monitoring_records(http) if r["kind"] == "dashboard"]


async def test_save_with_old_base_version_is_refused(monitoring_app, linked_project):
    http, _ = monitoring_app
    d = await create(http, linked_project.project_id, doc("API latency"))
    url = f"{DASHBOARDS}/{d['id']}"
    first = await http.put(url, json={"base_version": 1, "spec": doc("API latency", panels=2)})
    assert first.status_code == 200
    second = await http.put(url, json={"base_version": 1, "spec": doc("API latency", panels=3)})
    assert second.status_code == 409
    assert second.json() == {
        "detail": {
            "code": "version_conflict",
            "message": CONFLICT.format(2),
            "current_version": 2,
        }
    }
    assert (await http.get(url)).json()["version"] == 2
    stale_delete = await http.delete(url, params={"version": 1})
    assert stale_delete.status_code == 409
    assert stale_delete.json()["detail"]["current_version"] == 2
    saves = [r for r in await monitoring_records(http) if r["action"] == "dashboard_save"]
    assert [(r["outcome"], r["message"]) for r in saves] == [
        ("succeeded", None),
        ("failed", CONFLICT.format(2)),
    ]


async def test_titles_are_unique_per_owner(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid = linked_project.project_id
    await create(http, pid, doc("API latency"))
    other = await create(http, pid, doc("Errors"))
    taken = 'A dashboard named "API latency" already exists. Pick another name.'
    again = await http.post(
        DASHBOARDS, json={"owner_kind": "project", "owner_id": pid, "spec": doc("API latency")}
    )
    assert again.status_code == 409
    assert again.json() == {"detail": {"code": "name_taken", "message": taken}}
    rename = await http.put(
        f"{DASHBOARDS}/{other['id']}", json={"base_version": 1, "spec": doc("API latency")}
    )
    assert rename.status_code == 409 and rename.json()["detail"]["code"] == "name_taken"


async def test_unlinked_source_is_refused_for_a_project(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid = linked_project.project_id
    spec = doc("API latency", source_id="nope")
    r = await http.post(DASHBOARDS, json={"owner_kind": "project", "owner_id": pid, "spec": spec})
    assert r.status_code == 422
    detail = r.json()["detail"]
    assert detail["code"] == "invalid_dashboard"
    assert detail["problems"] == [
        {"path": "panels[0].queries[0].source.id", "message": "This source isn't linked to Shop."}
    ]
    assert detail["message"] == "panels[0].queries[0].source.id: This source isn't linked to Shop."

    d = await create(http, pid, doc("API latency", source_id=linked_project.source_id))
    assert d["spec"]["panels"][0]["queries"][0]["source"]["id"] == linked_project.source_id
    with_variable = doc("API latency", source_id=linked_project.source_id)
    with_variable["variables"] = [
        {
            "name": "job",
            "type": "labelValues",
            "source": {"type": "prometheus", "id": "gone"},
            "labelName": "job",
        }
    ]
    saved = await http.put(
        f"{DASHBOARDS}/{d['id']}", json={"base_version": 1, "spec": with_variable}
    )
    assert saved.status_code == 422, saved.text
    assert [p["path"] for p in saved.json()["detail"]["problems"]] == ["variables[0].source.id"]


async def test_group_dashboard_refuses_source_ids(monitoring_app, linked_project):
    http, _ = monitoring_app
    group = await add_group(http, "Ops", [linked_project.project_id])
    spec = doc("Overview", source_id=linked_project.source_id)
    r = await http.post(
        DASHBOARDS, json={"owner_kind": "group", "owner_id": group["id"], "spec": spec}
    )
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "invalid_dashboard"
    assert r.json()["detail"]["problems"] == [
        {"path": "panels[0].queries[0].source.id", "message": GROUP_ID}
    ]
    d = await create(http, group["id"], doc("Overview"), owner_kind="group")
    assert d["owner_name"] == "Ops" and d["owner_kind"] == "group"


async def test_copy_adapts_sources_and_names_the_copy(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid = linked_project.project_id
    group = await add_group(http, "Ops", [pid])
    source = await create(http, pid, doc("API latency", source_id=linked_project.source_id))

    r = await http.post(
        f"{DASHBOARDS}/copy",
        json={"from_id": source["id"], "owner_kind": "group", "owner_id": group["id"]},
    )
    assert r.status_code == 201, r.text
    copy = r.json()
    assert copy["title"] == "API latency (copy)" and copy["spec"]["title"] == "API latency (copy)"
    assert copy["owner_name"] == "Ops" and copy["version"] == 1
    assert copy["spec"]["panels"][0]["queries"][0]["source"] == {"type": "prometheus", "id": None}
    versions = (await http.get(f"{DASHBOARDS}/{copy['id']}/versions")).json()
    assert [(v["version"], v["origin"], v["copied_from"]) for v in versions] == [
        (1, "copied", "API latency")
    ]

    again = await http.post(
        f"{DASHBOARDS}/copy",
        json={"from_id": source["id"], "owner_kind": "group", "owner_id": group["id"]},
    )
    assert again.json()["title"] == "API latency (copy) (2)"
    same_project = await http.post(
        f"{DASHBOARDS}/copy",
        json={"from_id": source["id"], "owner_kind": "project", "owner_id": pid},
    )
    kept = same_project.json()["spec"]["panels"][0]["queries"][0]["source"]["id"]
    assert kept == linked_project.source_id

    named = await http.post(
        f"{DASHBOARDS}/copy",
        json={
            "from_id": source["id"],
            "owner_kind": "project",
            "owner_id": pid,
            "title": "API latency",
        },
    )
    assert named.status_code == 409 and named.json()["detail"]["code"] == "name_taken"
    missing = await http.post(
        f"{DASHBOARDS}/copy", json={"from_id": "nope", "owner_kind": "project", "owner_id": pid}
    )
    assert missing.status_code == 404 and missing.json()["detail"]["code"] == "not_found"
    no_owner = await http.post(
        f"{DASHBOARDS}/copy",
        json={"from_id": source["id"], "owner_kind": "group", "owner_id": "nope"},
    )
    assert no_owner.status_code == 404 and no_owner.json()["detail"]["code"] == "unknown_owner"

    adds = [r for r in await monitoring_records(http) if r["action"] == "dashboard_add"]
    assert adds[1]["details"] == {
        "owner": "group",
        "owner_name": "Ops",
        "version": 1,
        "panels": 1,
        "copied_from": "API latency",
    }


async def test_restore_through_the_api(monitoring_app, linked_project):
    http, _ = monitoring_app
    d = await create(http, linked_project.project_id, doc("API latency"))
    url = f"{DASHBOARDS}/{d['id']}"
    await http.put(url, json={"base_version": 1, "spec": doc("Renamed", panels=3)})

    r = await http.post(f"{url}/versions/1/restore", json={"base_version": 2})
    assert r.status_code == 200, r.text
    assert r.json()["version"] == 3 and r.json()["title"] == "API latency"
    assert len(r.json()["spec"]["panels"]) == 1
    versions = (await http.get(f"{url}/versions")).json()
    assert [(v["version"], v["origin"], v["restored_from"]) for v in versions] == [
        (3, "restored", 1),
        (2, "saved", None),
        (1, "created", None),
    ]
    stale = await http.post(f"{url}/versions/1/restore", json={"base_version": 2})
    assert stale.status_code == 409 and stale.json()["detail"]["current_version"] == 3


async def test_every_dashboard_write_is_audited(monitoring_app, linked_project):
    http, _ = monitoring_app
    d = await create(http, linked_project.project_id, doc("API latency"))
    url = f"{DASHBOARDS}/{d['id']}"
    assert (await http.put(url, json={"base_version": 1, "spec": doc("API latency", 2)})).is_success
    assert (await http.post(f"{url}/versions/1/restore", json={"base_version": 2})).is_success
    assert (await http.delete(url, params={"version": 3})).status_code == 204
    assert (await http.get(url)).status_code == 404

    records = [r for r in await monitoring_records(http) if r["kind"] == "dashboard"]
    assert [(r["action"], r["name"], r["outcome"]) for r in records] == [
        ("dashboard_add", "API latency", "succeeded"),
        ("dashboard_save", "API latency", "succeeded"),
        ("dashboard_restore", "API latency", "succeeded"),
        ("dashboard_remove", "API latency", "succeeded"),
    ]
    assert [r["details"] for r in records] == [
        {"owner": "project", "owner_name": "Shop", "version": 1, "panels": 1},
        {
            "owner": "project",
            "owner_name": "Shop",
            "version": 2,
            "previous_version": 1,
            "panels": 2,
        },
        {"from_version": 1, "version": 3},
        {"owner": "project", "owner_name": "Shop", "versions": 3},
    ]
    assert all(r["app"] == "monitoring" for r in records)
    assert "SECRET-7" not in (await http.get("/api/audit")).text


async def test_no_audit_no_dashboard(monitoring_app, linked_project, monkeypatch):
    http, app = monitoring_app

    async def broken(entry):
        raise AuditUnavailable("disk I/O error")

    monkeypatch.setattr(app.state.audit, "begin_app", broken)
    r = await http.post(
        DASHBOARDS,
        json={"owner_kind": "project", "owner_id": linked_project.project_id, "spec": doc("A")},
    )
    assert r.status_code == 503
    assert (await http.get(DASHBOARDS)).json() == []


async def test_tree_lists_dashboards_under_their_owner(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid = linked_project.project_id
    group = await add_group(http, "Ops", [pid])
    zeta = await create(http, pid, doc("zeta"))
    alpha = await create(http, pid, doc("Alpha"))
    mid = await create(http, pid, doc("beta"))
    overview = await create(http, group["id"], doc("Overview"), owner_kind="group")

    tree = (await http.get(f"{API}/tree")).json()
    [project] = tree["projects"]
    assert project["dashboards"] == [
        {"id": alpha["id"], "title": "Alpha", "ready_made": False},
        {"id": mid["id"], "title": "beta", "ready_made": False},
        {"id": zeta["id"], "title": "zeta", "ready_made": False},
        # After the saved ones: the ready-made view a project with Prometheus always has.
        {"id": f"ready:{pid}:nodes", "title": "Node health", "ready_made": True},
    ]
    [ops] = tree["groups"]
    assert ops["dashboards"] == [{"id": overview["id"], "title": "Overview", "ready_made": False}]


async def test_dashboard_routes_refuse_cross_origin(monitoring_app, linked_project):
    http, _ = monitoring_app
    d = await create(http, linked_project.project_id, doc("API latency"))
    url = f"{DASHBOARDS}/{d['id']}"
    evil = {"Origin": "http://evil.example"}
    for method, path, body in (
        ("GET", DASHBOARDS, None),
        ("POST", DASHBOARDS, {"owner_kind": "project", "owner_id": "x", "spec": doc("B")}),
        ("GET", url, None),
        ("PUT", url, {"base_version": 1, "spec": doc("B")}),
        ("DELETE", f"{url}?version=1", None),
        ("GET", f"{url}/versions", None),
        ("GET", f"{url}/versions/1", None),
        ("POST", f"{url}/versions/1/restore", {"base_version": 1}),
        ("POST", f"{DASHBOARDS}/copy", {"from_id": d["id"], "owner_kind": "project"}),
    ):
        r = await http.request(method, path, json=body, headers=evil)
        assert r.status_code == 403, (method, path)
        assert r.json() == {"detail": "Cross-origin request refused"}
    assert (await http.get(url)).json()["version"] == 1
    assert len((await http.get(DASHBOARDS)).json()) == 1


async def test_ready_update_route_is_read_only_and_refuses_cross_origin(
    monitoring_app, linked_project
):
    http, _ = monitoring_app
    pid = linked_project.project_id
    d = await create(http, pid, doc("API latency"))
    route = f"{DASHBOARDS}/{d['id']}/ready-update"
    before = len(await monitoring_records(http))
    # Not a copy of a ready-made view: nothing to offer.
    got = await http.get(route)
    assert got.status_code == 200, got.text
    assert got.json() is None
    for method in ("POST", "PUT", "DELETE"):
        assert (await http.request(method, route)).status_code == 405, method
    r = await http.get(route, headers={"Origin": "http://evil.example"})
    assert r.status_code == 403
    assert r.json() == {"detail": "Cross-origin request refused"}
    for gone in ("nope", f"ready%3A{pid}%3Anodes"):
        r = await http.get(f"{DASHBOARDS}/{gone}/ready-update")
        assert r.status_code == 404 and r.json()["detail"]["code"] == "not_found", gone
    # Reading it changes nothing and writes no audit record.
    assert len(await monitoring_records(http)) == before
    assert (await http.get(f"{DASHBOARDS}/{d['id']}")).json()["version"] == 1


async def test_explore_save_is_noted_in_audit(monitoring_app, linked_project):
    http, _ = monitoring_app
    d = await create(http, linked_project.project_id, doc("API latency"))
    spec = doc("API latency", panels=2)
    spec["panels"][1]["title"] = "CPU"
    saved = await http.put(
        f"{DASHBOARDS}/{d['id']}", json={"base_version": 1, "spec": spec, "origin": "explore"}
    )
    assert saved.status_code == 200, saved.text
    # A save that adds nothing new lists no panels.
    again = await http.put(
        f"{DASHBOARDS}/{d['id']}", json={"base_version": 2, "spec": spec, "origin": "explore"}
    )
    assert again.status_code == 200, again.text
    saves = [r for r in await monitoring_records(http) if r["action"] == "dashboard_save"]
    assert [r["details"] for r in saves] == [
        {
            "owner": "project",
            "owner_name": "Shop",
            "version": 2,
            "previous_version": 1,
            "panels": 2,
            "from": "explore",
            "added_panels": ["CPU"],
        },
        {
            "owner": "project",
            "owner_name": "Shop",
            "version": 3,
            "previous_version": 2,
            "panels": 2,
            "from": "explore",
            "added_panels": [],
        },
    ]


async def test_editor_save_details_are_unchanged(monitoring_app, linked_project):
    http, _ = monitoring_app
    d = await create(http, linked_project.project_id, doc("API latency"))
    url = f"{DASHBOARDS}/{d['id']}"
    assert (await http.put(url, json={"base_version": 1, "spec": doc("API latency", 2)})).is_success
    assert (
        await http.put(
            url, json={"base_version": 2, "spec": doc("API latency", 3), "origin": "editor"}
        )
    ).is_success
    refused = await http.put(
        url, json={"base_version": 3, "spec": doc("API latency", 3), "origin": "other"}
    )
    assert refused.status_code == 422
    saves = [r for r in await monitoring_records(http) if r["action"] == "dashboard_save"]
    assert [r["details"] for r in saves] == [
        {
            "owner": "project",
            "owner_name": "Shop",
            "version": v,
            "previous_version": v - 1,
            "panels": v,
        }
        for v in (2, 3)
    ]


async def test_explore_save_over_a_guessed_version_is_refused_without_added_panels(
    monitoring_app, linked_project
):
    http, _ = monitoring_app
    d = await create(http, linked_project.project_id, doc("API latency"))
    spec = doc("API latency", panels=2)
    refused = await http.put(
        f"{DASHBOARDS}/{d['id']}", json={"base_version": 7, "spec": spec, "origin": "explore"}
    )
    assert refused.status_code == 409
    assert refused.json()["detail"]["current_version"] == 1
    saves = [r for r in await monitoring_records(http) if r["action"] == "dashboard_save"]
    assert saves == []
    assert (await http.get(f"{DASHBOARDS}/{d['id']}")).json()["version"] == 1


async def test_copy_title_fits_with_its_suffix(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid = linked_project.project_id
    source = await create(http, pid, doc("x" * 120))
    r = await http.post(
        f"{DASHBOARDS}/copy",
        json={"from_id": source["id"], "owner_kind": "project", "owner_id": pid},
    )
    assert r.status_code == 201, r.text
    title = r.json()["title"]
    assert title == "x" * 113 + " (copy)" and len(title) == 120


def _with_variables(title: str) -> dict:
    prom = {"type": "prometheus", "id": None}
    base = {"type": "labelValues", "source": prom, "match": "up"}

    def var(name: str, **extra) -> dict:
        return {"name": name, "label": name.title(), "labelName": name, **base, **extra}

    spec = doc(title)
    spec["variables"] = [
        var("namespace", multi=True, includeAll=True, default="all"),
        var("pod", multi=False, includeAll=False, default=[]),
        var("node", multi=False, includeAll=False, default=["n1"]),
    ]
    return spec


async def test_copy_starts_at_the_given_variable_values(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid = linked_project.project_id
    source = await create(http, pid, _with_variables("Pods"))
    r = await http.post(
        f"{DASHBOARDS}/copy",
        json={
            "from_id": source["id"],
            "owner_kind": "project",
            "owner_id": pid,
            "defaults": {
                "namespace": ["demo", "kube-system"],
                "pod": "all",  # not valid: no includeAll
                "node": ["a", "b"],  # not valid: one value only
                "gone": ["x"],  # unknown name
            },
        },
    )
    assert r.status_code == 201, r.text
    by_name = {v["name"]: v["default"] for v in r.json()["spec"]["variables"]}
    assert by_name == {"namespace": ["demo", "kube-system"], "pod": [], "node": ["n1"]}
    again = await http.post(
        f"{DASHBOARDS}/copy",
        json={
            "from_id": source["id"],
            "owner_kind": "project",
            "owner_id": pid,
            "defaults": {"namespace": "all", "pod": ["p1"]},
        },
    )
    by_name = {v["name"]: v["default"] for v in again.json()["spec"]["variables"]}
    assert by_name["namespace"] == "all" and by_name["pod"] == ["p1"]


# --- A copy into a project with several Prometheus sources (P1, G13) ---------------------------

NODE_METRICS = ("node_cpu_seconds_total", "node_uname_info")
DEAD = "http://127.0.0.1:1"


async def _prometheus(http, url: str, name: str) -> str:
    made = await http.post(
        f"{API}/sources", json={"type": "prometheus", "reach": "url", "url": url, "name": name}
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


async def _project(http, name: str, source_ids: list[str]) -> str:
    made = await http.post(
        f"{API}/setup",
        json={
            "name": name,
            "kind": "custom",
            "sources": [{"source_id": s, "filter": ""} for s in source_ids],
        },
    )
    assert made.status_code == 201, made.text
    return made.json()["id"]


def _prometheus_ids(spec: dict) -> set:
    found = {v["source"]["id"] for v in spec["variables"] if v["source"]["type"] == "prometheus"}
    for panel in spec["panels"]:
        found |= {
            q["source"]["id"] for q in panel["queries"] if q["source"]["type"] == "prometheus"
        }
    return found


async def _copy(http, from_id: str, owner_id: str) -> dict:
    r = await http.post(
        f"{DASHBOARDS}/copy",
        json={"from_id": from_id, "owner_kind": "project", "owner_id": owner_id},
    )
    assert r.status_code == 201, r.text
    return r.json()["spec"]


async def test_copying_node_health_into_a_two_prometheus_project_picks_node_exporter(
    monitoring_app, fake_prometheus
):
    from tests.monitoring.fakes import serve_fake_prometheus

    http, _ = monitoring_app
    async with serve_fake_prometheus() as second, serve_fake_prometheus() as elsewhere:
        for fake in (fake_prometheus, second, elsewhere):
            fake.label_values_from_series = True
        # The operator's Prometheus comes first and has no node-exporter; the second has it.
        fake_prometheus.series = [{"__name__": "container_cpu_usage_seconds_total"}]
        second.series = [{"__name__": n} for n in NODE_METRICS]
        elsewhere.series = [{"__name__": n} for n in NODE_METRICS]
        operator = await _prometheus(http, fake_prometheus.url, "Operator Prometheus")
        plain = await _prometheus(http, second.url, "Prometheus")
        other = await _prometheus(http, elsewhere.url, "Elsewhere")
        dev = await _project(http, "Dev", [operator, plain])
        home = await _project(http, "Home", [other])

        # Node health saved in another project (its source can't be used in Dev).
        node_health = (await http.get(f"{DASHBOARDS}/ready%3A{home}%3Anodes")).json()["spec"]
        saved = await create(http, home, node_health | {"title": "Node health"})
        assert _prometheus_ids(await _copy(http, saved["id"], dev)) == {plain}
        # A copy whose ids were left null (as P1 found them) copied again in Dev.
        stale = await create(http, dev, _nulled(node_health) | {"title": "Old node health"})
        assert _prometheus_ids(await _copy(http, stale["id"], dev)) == {plain}
        # The ready-made view itself.
        assert _prometheus_ids(await _copy(http, f"ready:{dev}:nodes", dev)) == {plain}


def _nulled(spec: dict) -> dict:
    out = {**spec, "variables": [], "panels": []}
    for v in spec["variables"]:
        out["variables"].append(v | {"source": v["source"] | {"id": None}})
    for p in spec["panels"]:
        queries = [q | {"source": q["source"] | {"id": None}} for q in p["queries"]]
        out["panels"].append(p | {"queries": queries})
    return out


async def test_copying_a_ready_view_never_stores_an_unproved_pick(monitoring_app, fake_prometheus):
    from tests.monitoring.fakes import serve_fake_prometheus

    http, _ = monitoring_app
    async with serve_fake_prometheus() as second:
        for fake in (fake_prometheus, second):
            fake.label_values_from_series = True
        fake_prometheus.series = [{"__name__": "container_cpu_usage_seconds_total"}]
        second.series = [{"__name__": "kube_pod_info"}]
        a = await _prometheus(http, fake_prometheus.url, "A prom")
        b = await _prometheus(http, second.url, "B prom")
        dead = await _prometheus(http, DEAD, "Gone prom")
        # Neither holds node-exporter's metrics: the view falls back to a link no read proved.
        neither = await _project(http, "Neither", [a, b])
        view = (await http.get(f"{DASHBOARDS}/ready%3A{neither}%3Anodes")).json()["spec"]
        assert _prometheus_ids(view) == {a}
        assert _prometheus_ids(await _copy(http, f"ready:{neither}:nodes", neither)) == {None}
        # The one that might hold them can't be read.
        unread = await _project(http, "Unread", [a, dead])
        assert _prometheus_ids(await _copy(http, f"ready:{unread}:nodes", unread)) == {None}
        # One link, which lacks them: the copy reads the project's default.
        single = await _project(http, "Single", [a])
        assert _prometheus_ids(await _copy(http, f"ready:{single}:nodes", single)) == {None}
        # Once the second holds them, a read proves it and the copy names it.
        second.series = [{"__name__": "node_cpu_seconds_total"}, {"__name__": "node_uname_info"}]
        assert _prometheus_ids(await _copy(http, f"ready:{neither}:nodes", neither)) == {b}


async def test_restore_refuses_a_version_naming_a_source_no_longer_linked(
    monitoring_app, linked_project
):
    http, app = monitoring_app
    pid = linked_project.project_id
    d = await create(http, pid, doc("API latency", source_id=linked_project.source_id))
    url = f"{DASHBOARDS}/{d['id']}"
    assert (await http.put(url, json={"base_version": 1, "spec": doc("Plain")})).is_success
    await app.state.monitoring.projects.unlink(pid, linked_project.source_id)
    r = await http.post(f"{url}/versions/1/restore", json={"base_version": 2})
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid_dashboard"
    assert (await http.get(url)).json()["version"] == 2


async def test_unlink_review_lists_what_stops_getting_data(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid, sid = linked_project.project_id, linked_project.source_id
    d = await create(http, pid, doc("API latency", source_id=sid))
    url = f"/api/monitoring/projects/{pid}/sources/{sid}/unlink-review"
    got = (await http.get(url)).json()
    assert [x["id"] for x in got["dashboards"]] == [d["id"]]
    assert (
        await http.get(f"/api/monitoring/projects/{pid}/sources/nope/unlink-review")
    ).status_code == 404


async def test_a_failed_alert_sync_is_told_on_the_save_answer(monitoring_app, linked_project):
    http, app = monitoring_app

    async def broken(*_a, **_k):
        raise RuntimeError("tool down")

    app.state.monitoring.alert_sync.reconcile_dashboard = broken
    d = await create(http, linked_project.project_id, doc("API latency"))
    assert d["alert_sync_failed"] is True
