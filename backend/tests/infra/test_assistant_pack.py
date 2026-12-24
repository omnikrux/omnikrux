import re

from omnikrux.appkit_assistant import pack_path, validate_pack
from omnikrux.infra.assistant_pack import PACK
from tests.infra.conftest import NOW, found


def _get_paths(app) -> set[str]:
    return {
        re.sub(r"\{[^}]+\}", "{}", p) for p, ops in app.openapi()["paths"].items() if "get" in ops
    }


def test_the_pack_is_valid_and_every_tool_is_a_get_route_of_the_app(infra):
    pack = validate_pack(PACK)
    served = _get_paths(infra.app)
    for tool in pack.tools:
        assert re.sub(r"\{[^}]+\}", "{}", tool.path) in served, tool.path
        assert tool.shape.coverage or tool.name not in {
            "cloud_overview",
            "cloud_inventory",
            "cloud_search",
        }


def test_every_change_is_a_plan_step_and_never_reaches_a_cloud_account(infra):
    pack = validate_pack(PACK)
    posts = {
        re.sub(r"\{[^}]+\}", "{}", p)
        for p, ops in infra.app.openapi()["paths"].items()
        if "post" in ops
    }
    assert {c.kind for c in pack.changes} == {
        "cloud_refresh",
        "cloud_drift_check",
        "cloud_drift_decision",
        "cloud_finding_dismiss",
        "cloud_finding_reopen",
        "cloud_plan_start",
    }
    for change in pack.changes:
        assert re.sub(r"\{[^}]+\}", "{}", change.plan.path) in posts, change.plan.path
        assert re.sub(r"\{[^}]+\}", "{}", change.apply.path) in posts, change.apply.path
        assert change.destructive == (
            change.kind in {"cloud_finding_dismiss", "cloud_drift_decision"}
        )
        # a plan is started, never applied, approved, rejected or cancelled
        assert not re.search(r"apply|approve|reject|cancel|reveal", change.apply.path)
    decision = next(c for c in pack.changes if c.kind == "cloud_drift_decision")
    assert decision.args_schema.properties["choice"]["enum"] == ["accept", "expect"]


async def test_the_pack_is_served_and_cross_account_answers_carry_partial(infra):
    assert (await infra.client.get(pack_path("infra"))).json() == PACK
    gap = [{"name": "Contoso", "why": "Not read recently."}]
    for path in ("overview", "inventory", "search"):  # never read: said, not shown as empty
        assert (await infra.client.get(f"/api/infra/{path}")).json()["partial"] == gap, path
    infra.readers["azure"].resources = [found("/vm/web-1")]
    await infra.synced()
    for path in ("overview", "inventory", "search"):
        assert (await infra.client.get(f"/api/infra/{path}")).json()["partial"] == [], path
    infra.app.state.clock = lambda: NOW.replace(year=NOW.year + 1)  # a year on: out of date
    for path in ("overview", "inventory", "search"):
        assert (await infra.client.get(f"/api/infra/{path}")).json()["partial"] == gap, path


def test_the_changes_that_hide_a_warning_are_destructive():
    destructive = {c.kind for c in validate_pack(PACK).changes if c.destructive}
    assert destructive == {"cloud_finding_dismiss", "cloud_drift_decision"}
