"""Monitoring's assistant pack: it is valid, every path in it is a real route, and every change's
plan step is a dry run that stores, audits and reviews nothing."""

from datetime import UTC, datetime, timedelta

from omnikrux.monitoring.assistant_pack import PACK
from omnikrux.monitoring.router import router
from omnikrux.security.identity import assistant_may
from tests.monitoring.test_dashboards_api import DASHBOARDS, create, doc, monitoring_records

API = "/api/monitoring"


def _rule(project_id, expr="up", name="Up check"):
    return {
        "name": name,
        "scope": {"kind": "project", "id": project_id},
        "source": {"type": "prometheus", "id": None},
        "expr": expr,
        "condition": {"op": "above", "threshold": 0.3, "for": "5m", "every": "1m"},
    }


def _silence():
    ends = (datetime.now(UTC) + timedelta(hours=2)).isoformat()
    return {
        "where": {"kind": "omnikrux"},
        "matchers": 'alertname="HighErrors"',
        "ends_at": ends,
        "comment": "deploy",
    }


async def _state(http, app) -> dict:
    """Everything a plan must leave alone."""
    return {
        "dashboards": (await http.get(DASHBOARDS)).json(),
        "rules": (await http.get(f"{API}/alerts/rules")).json(),
        "silences": (await http.get(f"{API}/alerts/silences")).json(),
        "audit": len(await monitoring_records(http)),
        "plans": len(app.state.plans._plans) if hasattr(app.state.plans, "_plans") else 0,
    }


def test_every_path_in_the_pack_is_a_real_route():
    routes = {(m, r.path) for r in router.routes for m in r.methods}
    for tool in PACK["tools"]:
        assert ("GET", tool["path"]) in routes, tool["name"]
    for change in PACK["changes"]:
        assert ("POST", change["plan"]["path"]) in routes, change["kind"]


async def test_the_pack_is_served_and_the_assistant_may_reach_each_plan(monitoring_app):
    http, app = monitoring_app
    served = await http.get(f"{API}/assistant/pack")
    assert served.status_code == 200 and served.json()["app"] == "monitoring"
    for change in PACK["changes"]:
        path = change["plan"]["path"].replace("{id}", "x")
        assert assistant_may(app, "POST", path), change["kind"]
    assert not assistant_may(app, "POST", f"{DASHBOARDS}")
    assert not assistant_may(app, "PUT", f"{DASHBOARDS}/x")


async def test_every_plan_is_a_dry_run(monitoring_app, linked_project):
    http, app = monitoring_app
    pid = linked_project.project_id
    made = await create(http, pid, doc("Latency"))
    rule = (await http.post(f"{API}/alerts/rules", json=_rule(pid))).json()["rule"]
    before = await _state(http, app)

    new = await http.post(
        f"{DASHBOARDS}/plan",
        json={"owner_kind": "project", "owner_id": pid, "spec": doc("Errors", panels=2)},
    )
    assert new.status_code == 200, new.text
    assert new.json()["before"] is None and new.json()["target"]["id"] is None

    saved = await http.post(
        f"{DASHBOARDS}/{made['id']}/plan",
        json={"base_version": 1, "spec": doc("Latency", panels=2)},
    )
    assert saved.status_code == 200, saved.text
    paths = {c["path"] for c in saved.json()["changes"]}
    assert any(p.startswith("panels[p-2]") for p in paths)
    assert saved.json()["base_version"] == 1

    rnew = await http.post(f"{API}/alerts/rules/plan", json=_rule(pid, name="Another"))
    assert rnew.status_code == 200, rnew.text
    body = _rule(pid, expr="up == 0") | {"base_version": rule["version"]}
    rsave = await http.post(f"{API}/alerts/rules/{rule['id']}/plan", json=body)
    assert rsave.status_code == 200, rsave.text
    assert [c["path"] for c in rsave.json()["changes"]] == ["expr"]

    sil = await http.post(f"{API}/alerts/silences/plan", json=_silence())
    assert sil.status_code == 200, sil.text
    assert sil.json()["affects"] == {"alerts": 0, "rules": []}

    assert await _state(http, app) == before


async def test_a_plan_refuses_what_the_write_refuses_and_still_stores_nothing(
    monitoring_app, linked_project
):
    http, app = monitoring_app
    pid = linked_project.project_id
    made = await create(http, pid, doc("Latency"))
    before = await _state(http, app)

    twin = await http.post(
        f"{DASHBOARDS}/plan",
        json={"owner_kind": "project", "owner_id": pid, "spec": doc("latency")},
    )
    assert twin.status_code == 409 and twin.json()["detail"]["code"] == "name_taken"
    stale = await http.post(
        f"{DASHBOARDS}/{made['id']}/plan", json={"base_version": 7, "spec": doc("Latency")}
    )
    assert stale.status_code == 409 and stale.json()["detail"]["code"] == "version_conflict"
    bad = await http.post(f"{API}/alerts/rules/plan", json=_rule(pid, name=""))
    assert bad.status_code == 422
    assert await _state(http, app) == before


async def test_the_query_tool_is_always_filtered_by_a_project(monitoring_app, linked_project):
    http, _ = monitoring_app
    args = {
        "project_id": linked_project.project_id,
        "source_id": linked_project.source_id,
        "kind": "instant",
        "query": "up",
    }
    ok = await http.get(f"{API}/assistant/query", params=args)
    assert ok.status_code == 200, ok.text
    assert 'cluster="a"' in ok.json()["applied_filter"]
    without = await http.get(
        f"{API}/assistant/query", params={k: v for k, v in args.items() if k != "project_id"}
    )
    assert without.status_code == 422
    nan = await http.get(
        f"{API}/assistant/query",
        params={**args, "kind": "range", "start": "nan", "end": "1", "step": "1"},
    )
    assert nan.status_code == 422


async def test_rule_save_plan_keeps_unsent_fields(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid = linked_project.project_id
    mine = _rule(pid) | {"message": "CPU is high", "severity": "critical"}
    rule = (await http.post(f"{API}/alerts/rules", json=mine)).json()["rule"]
    patch = {"base_version": rule["version"], "condition": {"threshold": 0.9}}
    got = await http.post(f"{API}/alerts/rules/{rule['id']}/plan", json=patch)
    assert got.status_code == 200, got.text
    assert [c["path"] for c in got.json()["changes"]] == ["condition.threshold"]
    after = got.json()["after"]
    assert after["message"] == "CPU is high" and after["severity"] == "critical"

    # the plan carries the whole body, and the real PUT accepts it unchanged
    put = await http.put(f"{API}/alerts/rules/{rule['id']}", json=got.json()["apply"])
    assert put.status_code == 200, put.text
    assert put.json()["rule"]["condition"]["threshold"] == 0.9
