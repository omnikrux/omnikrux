"""The read-only summary Compliance takes through the hub relay."""

import json
from datetime import timedelta
from types import SimpleNamespace

from sqlalchemy import delete

from omnikrux.config import Settings
from omnikrux.monitoring import evidence as module
from omnikrux.monitoring.app import create_app
from omnikrux.monitoring.evidence import evidence
from omnikrux.monitoring.models import (
    AlertHistoryRow,
    AlertOwedRow,
    AlertRuleRow,
    AlertTargetRow,
    DeliveryRow,
    now,
)
from tests.hub.split import KEY
from tests.monitoring.test_rules_api import add_rule, rule_body

API = "/api/monitoring"


async def test_evidence_lists_rules_contacts_owed_firings_and_silences(
    monitoring_app, linked_project, monkeypatch
):
    http, app = monitoring_app
    services = app.state.monitoring
    point = await services.contact_points.create(
        "Ops", "webhook", {}, {"url": "http://hooks.test/x"}
    )
    body = rule_body(linked_project.project_id, contact_point_ids=[point.id])
    rule = (await add_rule(http, body))["rule"]
    target = (await services.alerts.targets(rule_id=rule["id"]))[0]
    early = now() - timedelta(hours=5)
    worked = now() - timedelta(days=200)
    await services.contact_points.add_delivery(point.id, None, "test", True, None, worked)
    silence = await http.post(
        f"{API}/alerts/silences",
        json={
            "where": {"kind": "omnikrux"},
            "matchers": 'team="quiet"',
            "ends_at": (now() + timedelta(days=1)).isoformat(),
            "comment": "Deploy",
        },
    )
    assert silence.status_code == 201, silence.text
    notice = (
        '{"kind":"firing","rule_name":"API latency high","project_name":"Shop","severity":"critical",'
        '"summary":"","link_hint":"","dedup_key":"d","instances":[]}'
    )
    async with services.sessionmaker.begin() as session:
        row = await session.get(AlertRuleRow, rule["id"])
        row.updated_at = early - timedelta(hours=3)
        session.add(
            AlertOwedRow(
                target_id=target.id,
                contact_point_id=point.id,
                dedup_key="d",
                notice=notice,
                created_at=early,
                attempts=1,
                next_at=early,
            )
        )
        for at in (early, early - timedelta(hours=2), now()):
            session.add(
                AlertHistoryRow(
                    target_id=target.id,
                    rule_id=rule["id"],
                    project_id=target.project_id,
                    at=at,
                    kind="firing",
                    labels="{}",
                    value=1.0,
                    message="",
                )
            )
    await services.contact_points.add_delivery(point.id, target.id, "firing", True, None, early)

    out = await evidence(SimpleNamespace(app=app))  # served by the Monitoring app, not this one
    [seen] = out["rules"]
    assert (seen["name"], seen["engine"], seen["contact_ids"]) == (
        "API latency high",
        "omnikrux",
        [point.id],
    )
    assert [p["name"] for p in seen["projects"]] == ["Shop"]
    [contact] = out["contacts"]
    assert contact["last_ok_at"].startswith(early.date().isoformat())
    assert [(o["rule"], o["project"]) for o in out["owed"]] == [("API latency high", "Shop")]
    # the firing just now is not due yet; of the two older ones only the first was sent
    assert out["fired"] == 2 and [u["rule"] for u in out["unsent"]] == ["API latency high"]
    assert [s["matchers"] for s in out["silences"]] == ['team="quiet"']
    assert out["problems"] == [] and out["truncated"] is False
    assert "hooks.test" not in json.dumps(out) and out["unproven"] == 0
    # the history speaks only for the time since the first rule; an app rule isn't a capacity one
    assert out["history_from"].startswith(now().date().isoformat())
    assert (seen["capacity"], seen["delivery"]) == (False, None)

    # A target at its history cap has dropped older rows: the history starts at its oldest.
    async with services.sessionmaker.begin() as session:
        row = await session.get(AlertRuleRow, rule["id"])
        created, row.created_at = row.created_at, now() - timedelta(days=30)
    with monkeypatch.context() as m:
        m.setattr(module, "HISTORY_PER_TARGET", 1)
        capped = await evidence(SimpleNamespace(app=app))
    whole = await evidence(SimpleNamespace(app=app))
    assert capped["history_from"] > whole["history_from"]
    async with services.sessionmaker.begin() as session:
        (await session.get(AlertRuleRow, rule["id"])).created_at = created

    # A full delivery log may have dropped what was sent; too many projects cut the answer.
    monkeypatch.setattr(module, "DELIVERIES_TOTAL", 1)
    monkeypatch.setattr(module, "PROJECTS", 0)
    async with services.sessionmaker.begin() as session:
        await session.execute(delete(DeliveryRow))  # only a newer delivery is left
    await services.contact_points.add_delivery(point.id, target.id, "firing", True, None, now())
    out = await evidence(SimpleNamespace(app=app))
    assert (out["unsent"], out["unproven"], out["truncated"]) == ([], 2, True)
    assert out["rules"][0]["projects"] == []
    monkeypatch.undo()

    # Changed since it fired: an unsent firing proves nothing.
    async with services.sessionmaker.begin() as session:
        (await session.get(AlertRuleRow, rule["id"])).updated_at = now()
    out = await evidence(SimpleNamespace(app=app))
    assert (out["unsent"], out["unproven"]) == ([], 2)

    # A rule that runs in its own tool has no delivery of ours to look for.
    async with services.sessionmaker.begin() as session:
        (await session.get(AlertTargetRow, target.id)).engine = "tool"
        (await session.get(AlertRuleRow, rule["id"])).engine = "tool"
    out = await evidence(SimpleNamespace(app=app))
    # counted, and unproven while its own tool shows no delivery
    assert (out["fired"], out["unsent"], out["unproven"]) == (2, [], 2)
    assert out["rules"][0]["delivery"]["state"] == "unknown"


def test_the_monitoring_app_serves_it_to_the_relay(tmp_path):
    settings = Settings(
        data_dir=tmp_path,
        kubeconfig="",
        in_container=False,
        join_key=KEY,
        hub_url="http://127.0.0.1:1",
        app_url="http://127.0.0.1:2",
    )
    app = create_app(settings)
    assert "/internal/evidence" in app.openapi()["paths"]
