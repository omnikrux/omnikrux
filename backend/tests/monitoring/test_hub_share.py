"""What Monitoring tells the hub's Today: the firing alerts that are not muted."""

from types import SimpleNamespace

from omnikrux.hub.across import AttentionAnswer
from omnikrux.monitoring.alerts.evaluate import fingerprint
from omnikrux.monitoring.alerts.store import InstanceRecord
from omnikrux.monitoring.app import create_app
from omnikrux.monitoring.hub_share import attention
from omnikrux.monitoring.models import now
from omnikrux.security.identity import SCOPE_KEY, Grant, Identity
from tests.monitoring.test_rules_api import add_rule, rule_body


def person(*grants: Grant) -> Identity:
    return Identity("user", "u", "Tester", "tester", "sso", grants)


def asked(app, who: Identity) -> SimpleNamespace:
    return SimpleNamespace(app=app, scope={SCOPE_KEY: who})


async def fire(app, rule: dict, *, silenced: bool = False, state: str = "firing") -> None:
    alerts = app.state.monitoring.alerts
    target_id = rule["targets"][0]["id"]
    moment = now()
    labels = {"alertname": "API latency high", "route": "/a"}
    await alerts.replace_instances(
        target_id,
        [
            InstanceRecord(
                target_id=target_id,
                fingerprint=fingerprint(labels),
                labels=labels,
                state="firing",
                active_since=moment,
                fired_at=moment,
                value=1.0,
                last_notified_at=None,
                silenced=silenced,
            )
        ],
    )
    await alerts.set_eval(
        target_id, state=state, message=None, at=moment, next_eval_at=None, failures=0
    )


async def test_a_firing_alert_is_shared_and_a_muted_one_is_not(monitoring_app, linked_project):
    http, app = monitoring_app
    rule = (await add_rule(http, rule_body(linked_project.project_id)))["rule"]
    await fire(app, rule)
    viewer = person(Grant("viewer", "monitoring"))
    body = await attention(asked(app, viewer))
    AttentionAnswer.model_validate(body)
    [item] = body["items"]
    assert (item["label"], item["title"]) == ("Alert", "API latency high")
    assert item["link"] == f"#/monitoring/alerts/{rule['id']}"
    assert "Shop" in item["detail"]
    assert [p["name"] for p in body["partial"]] == [
        "Alert checks"
    ]  # the test app runs with checks off

    await fire(app, rule, silenced=True)
    assert (await attention(asked(app, viewer)))["items"] == []


async def test_nothing_for_a_person_without_monitoring(monitoring_app, linked_project):
    http, app = monitoring_app
    rule = (await add_rule(http, rule_body(linked_project.project_id)))["rule"]
    await fire(app, rule)
    other = person(Grant("viewer", "kubernetes"))
    assert await attention(asked(app, other)) == {"items": [], "partial": []}


async def test_a_rule_that_cannot_be_checked_is_a_gap(monitoring_app, linked_project):
    http, app = monitoring_app
    rule = (await add_rule(http, rule_body(linked_project.project_id)))["rule"]
    target_id = rule["targets"][0]["id"]
    await app.state.monitoring.alerts.set_eval(
        target_id, state="unreachable", message="down", at=now(), next_eval_at=None, failures=1
    )
    body = await attention(asked(app, person(Grant("viewer", "monitoring"))))
    AttentionAnswer.model_validate(body)
    assert body["items"] == [] and body["partial"][0]["name"] == "Alert rules"


async def test_no_sources_adds_the_setup_item_and_a_source_removes_it(
    monitoring_app, fake_prometheus
):
    http, app = monitoring_app
    viewer = person(Grant("viewer", "monitoring"))
    body = await attention(asked(app, viewer))
    AttentionAnswer.model_validate(body)
    [item] = body["items"]
    assert (item["id"], item["severity"], item["label"], item["link"], item["at"]) == (
        "setup",
        "info",
        "Setup",
        "#/monitoring/sources",
        None,
    )
    made = await http.post(
        "/api/monitoring/sources",
        json={"type": "prometheus", "reach": "url", "url": fake_prometheus.url, "name": "Main"},
    )
    assert made.status_code == 201, made.text
    assert (await attention(asked(app, viewer)))["items"] == []


def test_the_route_is_served_on_the_internal_router(tmp_path):
    from omnikrux.config import Settings
    from tests.hub.split import KEY

    app = create_app(
        Settings(
            data_dir=tmp_path,
            kubeconfig="",
            in_container=False,
            join_key=KEY,
            hub_url="http://127.0.0.1:1",
            app_url="http://127.0.0.1:2",
        )
    )
    assert "/internal/hub/attention" in app.openapi()["paths"]


async def test_related_has_the_dashboards_and_alerts_that_name_a_workload(
    monitoring_app, linked_project
):
    from omnikrux.hub.across import RelatedAnswer
    from omnikrux.monitoring.hub_share import related
    from tests.monitoring.test_dashboard_store import doc

    http, app = monitoring_app
    # the firing alert's instance carries route="/a": a workload named "a" shows it
    rule = (await add_rule(http, rule_body(linked_project.project_id)))["rule"]
    await fire(app, rule)
    spec = doc("checkout latency")
    board = await app.state.monitoring.dashboards.create("project", linked_project.project_id, spec)
    viewer = person(Grant("viewer", "monitoring"))

    def ask(**q):
        request = asked(app, viewer)
        request.query_params = q
        return related(request)

    body = await ask(
        kind="workload", name="checkout", namespace="shop", cluster="c1", workload_kind="Pod"
    )
    RelatedAnswer.model_validate(body)
    assert [i["link"] for i in body["items"]] == [f"#/monitoring/dashboard/{board.id}"]
    assert body["items"][0]["group"] == "Dashboards"
    nothing = await ask(
        kind="workload",
        name="nothing-by-this-name",
        namespace="x",
        cluster="c1",
        workload_kind="Pod",
    )
    assert nothing == {"items": [], "partial": []}
    blind = person(Grant("viewer", "kubernetes"))
    request = asked(app, blind)
    request.query_params = {"kind": "workload", "name": "checkout"}
    assert await related(request) == {"items": [], "partial": []}


async def test_attention_says_checks_off(monitoring_app):
    _, app = monitoring_app
    body = await attention(asked(app, person(Grant("viewer", "monitoring"))))
    assert [p["name"] for p in body["partial"]] == ["Alert checks"]
