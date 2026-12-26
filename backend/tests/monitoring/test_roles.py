"""Monitoring's role table: what Viewer, Operator and Admin may call."""

from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from omnikrux.monitoring import roles
from omnikrux.monitoring.router import router
from omnikrux.security.identity import HEADER, Grant, Identity, IdentityFromHub


def as_role(*held: str) -> dict:
    grants = tuple(Grant(role, "monitoring") for role in held)
    return {HEADER: Identity("user", "u", "U", "u", "sso", grants).encode()}


@pytest.fixture
def client():
    app = FastAPI()
    app.state.settings = SimpleNamespace(join_key="k")
    app.add_middleware(IdentityFromHub)
    app.include_router(router)
    return TestClient(app, raise_server_exceptions=False)


def test_the_table_names_only_real_routes():
    real = {(m, r.path) for r in router.routes for m in r.methods}
    assert (roles.VIEWER | roles.OPERATOR | roles.ADMIN_READS) - real == set()


def test_every_write_not_listed_needs_admin():
    for method, path in (("POST", "/api/monitoring/sources"), ("POST", "/api/monitoring/new")):
        assert roles.role_for(method, path) == "admin"


@pytest.mark.parametrize(
    ("method", "path", "role"),
    [
        ("GET", "/api/monitoring/dashboards", "viewer"),
        ("POST", "/api/monitoring/query", "viewer"),
        ("POST", "/api/monitoring/dashboards", "operator"),
        ("DELETE", "/api/monitoring/alerts/silences/k/s", "operator"),
        ("POST", "/api/monitoring/sources", "admin"),
        ("GET", "/api/monitoring/incidents", "viewer"),
        ("GET", "/api/monitoring/incidents/settings", "viewer"),
        ("GET", "/api/monitoring/incidents/channels", "admin"),
        ("POST", "/api/monitoring/incidents/i/take", "operator"),
        ("POST", "/api/monitoring/incidents/i/close", "operator"),
        ("PUT", "/api/monitoring/incidents/settings", "admin"),
        ("GET", "/api/monitoring/status-page", "viewer"),
        ("GET", "/api/monitoring/status-page/file", "viewer"),
        ("PUT", "/api/monitoring/status-page", "admin"),
        ("DELETE", "/api/monitoring/status-page", "admin"),
        ("PUT", "/api/monitoring/incidents/i/status-page", "operator"),
        ("GET", "/api/monitoring/checks", "viewer"),
        ("POST", "/api/monitoring/checks/c/run", "operator"),
        ("POST", "/api/monitoring/checks", "admin"),
        ("PUT", "/api/monitoring/checks/c", "admin"),
        ("DELETE", "/api/monitoring/checks/c", "admin"),
        ("GET", "/api/monitoring/servers/s/history", "viewer"),
        ("POST", "/api/monitoring/servers", "operator"),
        ("PUT", "/api/monitoring/servers/s", "operator"),
        ("DELETE", "/api/monitoring/servers/s", "operator"),
        ("POST", "/api/monitoring/servers/s/key", "operator"),
        ("DELETE", "/api/monitoring/projects/p", "admin"),
        ("GET", "/api/monitoring/discovery/c", "admin"),
        ("POST", "/api/monitoring/install/plan", "admin"),
        ("POST", "/api/monitoring/actions/jobs/j/cancel", "admin"),
    ],
)
def test_each_role_reaches_its_routes(client, method, path, role):
    below = {"viewer": "member", "operator": "viewer", "admin": "operator"}[role]
    refused = client.request(method, path, headers=as_role(below))
    assert refused.status_code == 403, refused.text
    assert refused.json()["detail"]["role"] == role
    assert client.request(method, path, headers=as_role(role)).status_code != 403
    assert client.request(method, path).status_code == 401
