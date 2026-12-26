"""X230: a person's own read token reads only the apps they pick, never more than Viewer and never
more than they hold at that moment; the sign-in gate refuses every write, websocket and personal
hub page to it, in every app, routes added later included."""

import importlib
import inspect
import re

import pytest
from fastapi.routing import APIRoute, APIWebSocketRoute
from sqlalchemy import select
from starlette.websockets import WebSocketDisconnect

from omnikrux.config import Settings
from omnikrux.hub import APP_PREFIXES, KNOWN_APPS
from omnikrux.hub.people.gate import READ_APPS, READ_HUB, read_token_may
from omnikrux.hub.people.store import GrantRecord
from omnikrux.kubernetes.main import PREFIXES
from omnikrux.security.identity import Grant
from tests.hub.conftest import beat
from tests.hub.split import HUB_KEYS, KEYS
from tests.hub.test_my_tokens import BODY, person
from tests.hub.test_sign_in import audited
from tests.signin import sign_in

READ = BODY | {"apps": ["monitoring", "kubernetes"]}


def register_all(hub) -> None:
    for app_id in KNOWN_APPS:
        prefixes = PREFIXES if app_id == "kubernetes" else list(APP_PREFIXES[app_id])
        answer = hub.internal(
            "POST",
            "/internal/apps/heartbeat",
            app=app_id,
            json=beat(app_id, prefixes=prefixes),
        )
        assert answer.status_code == 200, answer.text


def read_token(hub, *grants: Grant, body=READ) -> tuple[str, dict]:
    """A person with `grants` makes a read token; signed out after, so only the bearer counts."""
    user = person(hub, "ada", *grants)
    made = hub.post("/api/hub/my-tokens", json=body)
    assert made.status_code == 201, made.text
    hub.cookies.clear()
    return user, made.json()


def bearer(made: dict) -> dict:
    return {"Authorization": f"Bearer {made['token']}"}


def refused(answer) -> bool:
    return answer.status_code == 403 and answer.json()["detail"]["code"] == "read_only_token"


def test_the_token_is_viewer_on_the_picked_apps_inside_the_makers_limits(hub):
    _, made = read_token(
        hub,
        Grant("admin", "monitoring"),
        Grant("operator", "kubernetes", cluster="prod"),
        Grant("admin", "email"),
        Grant("admin", "infra"),
    )
    assert made["read_only"] is True and made["token"]
    assert sorted((g["app"], g["role"], g["scope"]) for g in made["grants"]) == [
        ("kubernetes", "viewer", {"cluster": "prod"}),
        ("monitoring", "viewer", None),
    ]
    assert ("token_create", "succeeded") in audited(hub)


def test_an_app_the_person_cannot_read_gives_no_token(hub):
    person(hub, "ada", Grant("viewer", "monitoring"), Grant("member", "compliance"))
    for apps in (["kubernetes"], ["compliance"], ["monitoring", "secops"]):
        answer = hub.post("/api/hub/my-tokens", json=BODY | {"apps": apps})
        assert answer.status_code == 403, apps
        assert answer.json()["detail"]["code"] == "beyond_your_grants"
    for apps in (["email"], ["calendar"], ["assistant"], ["agents"], ["omnikrux"]):
        assert hub.post("/api/hub/my-tokens", json=BODY | {"apps": apps}).status_code == 422


def test_read_and_agent_tokens_share_the_cap_and_the_list(hub):
    person(hub, "ada", Grant("viewer", "monitoring"), Grant("viewer", "assistant"))
    for i in range(10):
        body = BODY | {"apps": ["monitoring"]} if i % 2 else BODY
        assert hub.post("/api/hub/my-tokens", json=body).status_code == 201
    assert hub.post("/api/hub/my-tokens", json=READ | {"apps": ["monitoring"]}).status_code == 409
    listed = hub.get("/api/hub/my-tokens").json()
    assert sorted(t["read_only"] for t in listed) == [False] * 5 + [True] * 5
    read = next(t for t in listed if t["read_only"])
    assert "token" not in read
    # the agent switches are for agent tokens only
    switch = hub.put(f"/api/hub/my-tokens/{read['id']}/asks", json={"apply": 0, "delete": 0})
    assert switch.status_code == 404
    assert hub.delete(f"/api/hub/my-tokens/{read['id']}").status_code == 204


def test_the_admin_sees_read_only_in_the_list(hub):
    _, made = read_token(hub, Grant("viewer", "monitoring"), body=BODY | {"apps": ["monitoring"]})
    sign_in(hub)
    [listed] = [t for t in hub.get("/api/hub/tokens").json() if t["id"] == made["id"]]
    assert listed["read_only"] is True


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE"])
@pytest.mark.parametrize(
    "path",
    [
        "/api/monitoring/silences",
        "/api/clusters/prod/resources/pods/x",
        "/api/infra/accounts",
        "/api/hub/my-tokens",
        "/api/hub/me/password",
        "/api/hub/notices/x",
        "/api/hub/signout",
        "/api/hub/tokens",
    ],
)
def test_every_write_is_refused(hub, method, path):
    register_all(hub)
    _, made = read_token(hub, Grant("admin", "monitoring"), Grant("admin", "kubernetes"))
    assert refused(hub.request(method, path, headers=bearer(made), json={}))


def test_a_websocket_is_refused(hub):
    register_all(hub)
    _, made = read_token(hub, Grant("admin", "monitoring"), Grant("admin", "kubernetes"))
    watch = hub.websocket_connect("/api/watch", headers=bearer(made))
    with pytest.raises(WebSocketDisconnect) as closed, watch as ws:
        ws.receive_text()
    assert closed.value.code == 4403


@pytest.mark.parametrize(
    "path",
    [
        "/api/hub/my-tokens",
        "/api/hub/tokens",
        "/api/hub/people",
        "/api/hub/team",
        "/api/hub/me/sessions",
        "/api/hub/notices",
        "/api/hub/accounts",
        "/api/hub/oauth/callback",
        "/api/hub/across/agenda",
        "/api/settings",
        "/api/audit",
        "/api/email/messages",
        "/api/calendar/events",
        "/api/assistant/chats",
        "/api/agents/sessions",
        "/apps/email/entry.js",
    ],
)
def test_personal_pages_settings_people_mail_and_calendar_are_refused(hub, path):
    register_all(hub)
    _, made = read_token(hub, Grant("viewer", "monitoring"), Grant("viewer", "kubernetes"))
    assert refused(hub.get(path, headers=bearer(made)))


def test_who_am_i_and_the_clusters_answer(hub):
    _, made = read_token(hub, Grant("viewer", "monitoring"), Grant("viewer", "kubernetes"))
    me = hub.get("/api/hub/me", headers=bearer(made))
    assert me.status_code == 200 and me.json()["user"]["actor"] == "token laptop"
    assert hub.get("/api/clusters", headers=bearer(made)).status_code == 200
    assert hub.get("/api/health", headers=bearer(made)).status_code == 200


def test_the_token_follows_its_maker_at_the_next_request(hub):
    register_all(hub)
    user, made = read_token(hub, Grant("viewer", "monitoring"), Grant("viewer", "kubernetes"))
    people = hub.app.state.people
    who = hub.run(people.token_identity(made["token"]))
    assert {g.app for g in who.grants} == {"monitoring", "kubernetes"}
    monitoring = [g for g in hub.run(list_grants(people, user)) if g.app == "monitoring"]
    for g in monitoring:
        hub.run(people.remove_grant(g.id))
    who = hub.run(people.token_identity(made["token"]))
    assert [g.app for g in who.grants] == ["kubernetes"]  # lost Monitoring: stops there
    lost = hub.get("/api/monitoring/alerts/overview", headers=bearer(made))
    assert lost.status_code == 403 and lost.json()["detail"]["code"] == "forbidden"
    for g in hub.run(list_grants(people, user)):
        hub.run(people.remove_grant(g.id))
    off = hub.get("/api/clusters", headers=bearer(made))
    assert off.status_code == 403 and off.json()["detail"]["code"] == "no_access"
    hub.run(people.remove_person(user))
    assert hub.get("/api/clusters", headers=bearer(made)).status_code == 401


async def list_grants(people, user_id: str):
    async with people._sessionmaker() as session:
        return list(
            await session.scalars(
                select(GrantRecord).where(
                    GrantRecord.subject_kind == "user", GrantRecord.subject == user_id
                )
            )
        )


# The sweep: every route of every app, so a route added later is covered the day it lands.

MAKERS = {
    "hub": "omnikrux.hub.main",
    "kubernetes": "omnikrux.kubernetes.main",
    "monitoring": "omnikrux.monitoring.app",
    "email": "omnikrux.email.app",
    "calendar": "omnikrux.calendar.app",
    "infra": "omnikrux.infra.app",
    "compliance": "omnikrux.compliance.app",
    "secops": "omnikrux.secops.app",
    "assistant": "omnikrux.assistant.app",
    "agents": "omnikrux.agents.app",
}
# Words in a GET's handler that may mean it writes or hands out a secret.
# shortcut: reads only the handler's own body, not the helpers it calls; follow helpers one level
# if a GET that writes through a helper ever slips past.
RISK = re.compile(
    r"commit\(|audited|decrypt|secret|kubeconfig|set_cookie|\.delete\(|insert\(|token|password"
    r"|private_key|\.start\(|create_task",
    re.IGNORECASE,
)
# Read-app GETs whose handler has such a word, each read and found to be a Viewer's read that
# changes nothing a person sees and hands out no secret (a cache refresh, a redacted view, an
# audited evidence read). A new one fails here until someone reads it and adds it, or refuses it.
REVIEWED = {
    "/api/clusters/{cluster_id}/assistant/resources/{kind_key}",  # Secrets redacted
    "/api/clusters/{cluster_id}/resources/{kind_key}/{name}/yaml",  # Secrets redacted
    "/api/clusters/{cluster_id}/assistant/logs/{namespace}/{name}",  # logs a Viewer reads
    "/api/metrics/{kind}",  # a metrics fetch in the background
    "/api/monitoring/assistant/contact-points",  # names only, never the channel's secret
    "/api/monitoring/sources/{id}/delete-review",  # the token only confirms a DELETE
    "/api/monitoring/dashboards/{id}/ready-update",  # caches the newer version
    "/api/monitoring/alerts/contact-points/{id}/delete-review",  # the token confirms a DELETE
    "/api/infra/resources/{resource_id}/detail",  # caches the live detail
    "/api/infra/environments/{environment_id}",  # code that never holds a secret
    "/api/infra/questions",  # questions about secrets, never their values
    "/api/infra/questions-answered",
    "/api/infra/drift/settings",  # writes the defaults once
    "/api/infra/drift/decisions/{decision_id}/source",  # caches the source
    "/api/infra/canvas",  # list insert only
    "/api/compliance/evidence/{evidence_id}/file",  # audited evidence read, a Viewer's
    "/api/compliance/export",  # audited, a Viewer's
    "/api/secops/code",  # findings about secrets in code, never their values
    "/api/secops/siem/agents/command",  # the enrolment password is masked
}


def all_routes():
    """(app, method or "WS", path, endpoint) for every route of every app."""

    def walk(routes, prefix=""):
        for r in routes:
            inner = getattr(r, "original_router", None)
            if inner is not None:
                yield from walk(inner.routes, prefix + (r.include_context.prefix or ""))
            elif isinstance(r, APIWebSocketRoute):
                yield "WS", prefix + r.path, r.endpoint
            elif isinstance(r, APIRoute):
                for method in r.methods:
                    yield method, prefix + r.path, r.endpoint

    for name, module in MAKERS.items():
        settings = (
            Settings(in_container=False, kubeconfig="", **HUB_KEYS)
            if name == "hub"
            else Settings(
                in_container=False,
                kubeconfig="",
                join_key=KEYS[name],
                hub_url="http://127.0.0.1:1",
                app_url="http://127.0.0.1:2",
                alert_engine=False,
            )
        )
        app = importlib.import_module(module).create_app(settings)
        for method, path, endpoint in walk(app.routes):
            if not path.startswith("/internal"):  # the internal port: apps' join keys only
                yield name, method, path, endpoint


def test_the_sweep_over_every_route_of_every_app(hub, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    register_all(hub)
    directory = hub.app.state.directory
    risky, routes = set(), list(all_routes())
    assert len(routes) > 500  # the walk really reached the included routers
    for app, method, path, endpoint in routes:
        concrete = re.sub(r"\{[^}]+\}", "x", path)
        scope = {
            "type": "websocket" if method == "WS" else "http",
            "method": "GET" if method == "WS" else method,
            "path": concrete,
        }
        may = read_token_may(scope, directory)
        if method not in ("GET", "HEAD"):
            assert not may, (app, method, path)
            continue
        owner = directory.owner(concrete)
        if owner is None:
            assert may == (concrete in READ_HUB), (app, path)
            continue
        assert may == (owner.id in READ_APPS), (app, path)
        try:
            source = inspect.getsource(endpoint)
        except (OSError, TypeError):
            source = ""
        if may and RISK.search(source):
            risky.add(path)
    assert risky == REVIEWED
