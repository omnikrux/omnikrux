"""Every app lets the Assistant read and plan, nothing else (spec D20): a walk over each app's
route table, so a new write route can't be reached by kind "assistant" unnoticed."""

import re

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from omnikrux.calendar.app import create_app as create_calendar
from omnikrux.compliance.app import create_app as create_compliance
from omnikrux.config import Settings
from omnikrux.email.app import create_app as create_email
from omnikrux.infra.app import create_app as create_infra
from omnikrux.joinkey import HEADER as KEY_HEADER
from omnikrux.kubernetes.main import create_app as create_kubernetes
from omnikrux.monitoring.app import create_app as create_monitoring
from omnikrux.secops.app import create_app as create_secops
from omnikrux.security.identity import HEADER, Grant, Identity, assistant_may
from tests.actions.test_pipeline import write_routes
from tests.hub.split import KEYS

MAKERS = {
    "kubernetes": create_kubernetes,
    "monitoring": create_monitoring,
    "email": create_email,
    "calendar": create_calendar,
    "infra": create_infra,
    "compliance": create_compliance,
    "secops": create_secops,
}
# The plan steps (dry runs) the Assistant may reach. A new one is a choice: add it here.
PLANS = {
    "kubernetes": {"/api/actions/plan"},
    "monitoring": {
        "/api/actions/plan",
        "/api/monitoring/install/plan",
        "/api/monitoring/install/clusters/{cluster_id}/uninstall/plan",
        "/api/monitoring/alerts/silences/plan",
        "/api/monitoring/dashboards/plan",
        "/api/monitoring/dashboards/{id}/plan",
        "/api/monitoring/alerts/rules/plan",
        "/api/monitoring/alerts/rules/{id}/plan",
        "/api/monitoring/setup/plan",
        "/api/monitoring/projects/{id}/plan",
        "/api/monitoring/projects/{id}/sources/plan",
        "/api/monitoring/projects/{id}/sources/{source_id}/plan",
        "/api/monitoring/projects/{id}/sources/{source_id}/unlink/plan",
        "/api/monitoring/groups/plan",
        "/api/monitoring/groups/{id}/plan",
        "/api/monitoring/dashboards/{from_id}/copy/plan",
        "/api/monitoring/dashboards/{id}/versions/{v}/restore/plan",
        "/api/monitoring/dashboards/{id}/delete/plan",
        "/api/monitoring/alerts/rules/{id}/pause/plan",
        "/api/monitoring/alerts/rules/{id}/resume/plan",
        "/api/monitoring/alerts/rules/{id}/delete/plan",
        "/api/monitoring/alerts/silences/{kind}/{id}/end/plan",
    },
    "infra": {
        "/api/infra/refresh/plan",
        "/api/infra/drift/check/plan",
        "/api/infra/drift/decisions/{decision_id}/plan",
        "/api/infra/grade/findings/{finding_id}/dismiss/plan",
        "/api/infra/grade/findings/{finding_id}/reopen/plan",
        "/api/infra/environments/{environment_id}/plans/plan",
    },
    "calendar": {
        "/api/calendar/tasks/plan",
        "/api/calendar/tasks/{task_id}/plan",
        "/api/calendar/tasks/{task_id}/move/plan",
        "/api/calendar/tasks/{task_id}/delete/plan",
        "/api/calendar/windows/plan",
        "/api/calendar/windows/{window_id}/plan",
        "/api/calendar/windows/{window_id}/delete/plan",
        "/api/calendar/oncall/plan",
        "/api/calendar/oncall/{shift_id}/plan",
        "/api/calendar/oncall/{shift_id}/delete/plan",
        "/api/calendar/pto/plan",
        "/api/calendar/pto/{pto_id}/plan",
        "/api/calendar/checklists/plan",
        "/api/calendar/checklists/{checklist_id}/plan",
        "/api/calendar/events/plan",
        "/api/calendar/events/change/plan",
        "/api/calendar/events/delete/plan",
    },
    "email": {
        "/api/email/drafts/plan",
        "/api/email/messages/actions/plan",
        "/api/email/snooze/plan",
        "/api/email/snooze/{job_id}/delete/plan",
        "/api/email/folders/plan",
        "/api/email/templates/plan",
    },
    "compliance": {
        "/api/compliance/scans/plan",
        "/api/compliance/tasks/plan",
        "/api/compliance/tasks/{task_id}/plan",
        "/api/compliance/risks/plan",
        "/api/compliance/risks/{risk_id}/end/plan",
        "/api/compliance/records/{kind}/plan",
        "/api/compliance/records/{kind}/{record_id}/plan",
        "/api/compliance/policies/plan",
        "/api/compliance/policies/{policy_id}/plan",
    },
    "secops": {
        "/api/secops/scans/plan",
        "/api/secops/findings/{finding_id}/owner/plan",
        "/api/secops/findings/{finding_id}/accept/plan",
        "/api/secops/findings/{finding_id}/reopen/plan",
        "/api/secops/checks/off/plan",
        "/api/secops/checks/off/{off_id}/plan",
        "/api/secops/detections/{detection_id}/state/plan",
        "/api/secops/detections/rules/{rule_id}/plan",
        "/api/secops/exposure/{entry_id}/public/plan",
        "/api/secops/exposure/{entry_id}/public/undo/plan",
        "/api/secops/siem/install/plan",
        "/api/secops/siem/agents/plan",
        "/api/secops/siem/agents/nodes/plan",
        "/api/secops/siem/sources/{source_id}/plan",
        "/api/secops/detections/falco/{cluster_id}/plan",
    },
}


def app_for(app_id: str, tmp_path, **extra):
    settings = Settings(
        data_dir=tmp_path,
        kubeconfig="",
        in_container=False,
        join_key=KEYS[app_id],
        hub_url="http://127.0.0.1:1",
        app_url="http://127.0.0.1:2",
        alert_engine=False,
    )
    return MAKERS[app_id](settings, port=2, **extra)


@pytest.mark.parametrize("app_id", MAKERS)
def test_only_plan_steps_are_writes_the_assistant_reaches(app_id, tmp_path):
    app = app_for(app_id, tmp_path)
    reached = set()
    for method, template in write_routes(app.routes):
        # every parameter says "plan": a value never makes a route a plan step
        path = re.sub(r"\{[^}]+\}", "plan", template)
        if assistant_may(app, method, path):
            reached.add((method, template))
    assert reached == {("POST", p) for p in PLANS.get(app_id, ())}


def test_the_route_that_answers_decides_not_a_later_plan_route():
    app = FastAPI()
    app.post("/api/x/{id}")(lambda id: None)  # a write, declared first, answers /api/x/plan
    app.post("/api/x/plan")(lambda: None)
    app.post("/api/y/plan")(lambda: None)
    assert not assistant_may(app, "POST", "/api/x/plan")
    assert assistant_may(app, "POST", "/api/y/plan") and assistant_may(app, "GET", "/api/x/1")


def test_an_app_refuses_the_assistant_whatever_the_hub_let_through(tmp_path):
    app = app_for("compliance", tmp_path)
    acting = Identity(
        "assistant", "u1", "Ana", "assistant:ana", "sso", (Grant("admin", "compliance"),)
    )
    headers = {KEY_HEADER: KEYS["compliance"], HEADER: acting.encode()}
    with TestClient(app) as client:
        r = client.post("/api/compliance/records/plan", json={"fields": {}}, headers=headers)
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "assistant_not_allowed"
        r = client.get("/api/health", headers=headers)  # reads go through
        assert r.status_code == 200


def test_a_plan_step_that_stores_state_refuses_the_assistant(tmp_path):
    # Wazuh's install plan saves the link and its enrollment password, so it is not a dry run
    app = app_for("secops", tmp_path, daily=False)  # no feed downloads
    acting = Identity("assistant", "u1", "Ana", "assistant:ana", "sso", (Grant("admin", "secops"),))
    headers = {KEY_HEADER: KEYS["secops"], HEADER: acting.encode()}
    with TestClient(app) as client:
        body = {"cluster_id": "dev-a", "enrollment_password": "chosen-by-someone"}
        r = client.post("/api/secops/siem/install/plan", json=body, headers=headers)
        assert r.status_code == 403
        assert r.json()["detail"]["code"] == "assistant_not_allowed"
        assert client.get("/api/secops/siem", headers=headers).json().get("mode") != "installing"
