"""The Settings list of accounts: rename, sign in again, remove (and tell the apps)."""

import asyncio
import json
import socket
from contextlib import ExitStack, contextmanager
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import FastAPI, Response
from sqlalchemy import select

from omnikrux.audit.models import AuditRecord
from omnikrux.audit.store import AuditUnavailable
from omnikrux.hub.accounts import routes
from omnikrux.hub.models import AccountRecord
from tests.hub.conftest import GOOGLE_TOKEN, beat, token_answer
from tests.hub.split import serving

DAV = "https://dav.example.com/"


def _caldav(hub, password="pw", name=None) -> dict:
    hub.outside.on("PROPFIND", DAV, lambda request: httpx.Response(207))
    body = {
        "provider": "caldav",
        "address": "ana@example.com",
        "username": "ana",
        "password": password,
        "caldav": {"url": DAV},
    }
    answer = hub.post("/api/hub/accounts/password", json=body | ({"name": name} if name else {}))
    assert answer.status_code == 201, answer.text
    return answer.json()


def _google(hub, refresh="rt-1", secret="cs") -> str:
    hub.put("/api/hub/oauth-clients/google", json={"client_id": "cid", "client_secret": secret})
    hub.outside.on("POST", GOOGLE_TOKEN, lambda request: token_answer(refresh=refresh))
    start = hub.post("/api/hub/accounts/oauth/start", json={"provider": "google"}).json()
    state = parse_qs(urlsplit(start["authorize_url"]).query)["state"][0]
    answer = hub.get(
        "/api/hub/oauth/callback", params={"state": state, "code": "c"}, follow_redirects=False
    )
    return answer.headers["location"].rsplit("=", 1)[1]


def _audit(hub) -> list[AuditRecord]:
    async def read():
        async with hub.app.state.sessionmaker() as session:
            query = select(AuditRecord).where(AuditRecord.app == "hub").order_by(AuditRecord.id)
            return (await session.execute(query)).scalars().all()

    return hub.run(read())


def _rows(hub):
    async def read():
        async with hub.app.state.sessionmaker() as session:
            return (await session.execute(select(AccountRecord))).scalars().all()

    return hub.run(read())


def test_list_shape(hub):
    account = _caldav(hub, name="Family")
    body = hub.get("/api/hub/accounts").json()
    # Every account carries the version of what it was saved with; its value is the account's own.
    versions = [x.pop("version") for x in body["accounts"]]
    assert versions and all(isinstance(v, str) and v for v in versions)
    assert body == {
        "accounts": [
            {
                "id": account["id"],
                "provider": "caldav",
                "address": "ana@example.com",
                "name": "Family",
                "state": "connected",
                "needs": ["calendar"],
                "missing": [],
                "used_by": [],
                "last_used_at": None,
                "last_error": None,
                "server": {"username": "ana", "caldav": {"url": DAV}},
                "signin": "password",
                "mine": True,
                "owner": "admin",
                "shared_with": [],
                "busy_with": [],
            }
        ]
    }


def test_rename_audited(hub):
    account = _caldav(hub)
    answer = hub.patch(f"/api/hub/accounts/{account['id']}", json={"name": "  Family  "})
    assert answer.status_code == 200 and answer.json()["name"] == "Family"
    last = _audit(hub)[-1]
    assert (last.action, last.kind, last.name, last.outcome) == (
        "account_rename",
        "Account",
        "ana@example.com",
        "succeeded",
    )
    assert json.loads(last.details) == {"from": "ana@example.com", "to": "Family"}
    for bad in ("", "   ", "x" * 61):
        assert (
            hub.patch(f"/api/hub/accounts/{account['id']}", json={"name": bad}).status_code == 422
        )
    missing = hub.patch("/api/hub/accounts/acc_000000000000", json={"name": "x"})
    assert missing.status_code == 404


def test_reconnect(hub):
    password = _caldav(hub)
    answer = hub.post(f"/api/hub/accounts/{password['id']}/reconnect")
    assert answer.status_code == 409
    assert answer.json()["detail"]["code"] == "use_password_form"
    google = _google(hub)
    url = hub.post(f"/api/hub/accounts/{google}/reconnect").json()["authorize_url"]
    assert url.startswith("https://accounts.google.com/o/oauth2/v2/auth?")
    state = parse_qs(urlsplit(url).query)["state"][0]
    assert hub.app.state.accounts.signins._pending[state].account_id == google


def _bound() -> socket.socket:
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    return sock


@contextmanager
def fake_apps(hub, delays: dict[str, float]):
    """Apps on loopback that answer `forget` after their delay; each records what it heard."""
    heard: dict[str, list[str]] = {}
    with ExitStack() as stack:
        for app_id, delay in delays.items():
            app = FastAPI()
            heard[app_id] = []

            @app.post("/internal/accounts/{account_id}/forget", status_code=204)
            async def forget(account_id: str, app_id=app_id, delay=delay) -> Response:
                heard[app_id].append(account_id)
                await asyncio.sleep(delay)
                return Response(status_code=204)

            sock = _bound()
            stack.enter_context(hub.portal.wrap_async_context_manager(serving(app, [sock])))
            base = f"http://127.0.0.1:{sock.getsockname()[1]}"
            hub.internal(
                "POST",
                "/internal/apps/heartbeat",
                app=app_id,
                json=beat(app_id, base_url=base, needs=["calendar"]),
            )
        yield heard


def test_remove_tells_apps(hub, monkeypatch):
    monkeypatch.setattr(routes, "FORGET_SECONDS", 0.5)
    account = _google(hub, refresh="rt-to-revoke")
    hub.outside.on("POST", "https://oauth2.googleapis.com/revoke", lambda r: httpx.Response(200))
    hub.register("kubernetes")  # declares no needs: not asked
    with fake_apps(hub, {"email": 0, "calendar": 2}) as heard:
        answer = hub.delete(f"/api/hub/accounts/{account}")
    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "forgotten_by": [{"id": "email", "title": "Email"}],
        "unanswered": [{"id": "calendar", "title": "Calendar"}],
    }
    assert heard == {"email": [account], "calendar": [account]}
    assert _rows(hub) == []
    (revoke,) = hub.outside.to("https://oauth2.googleapis.com/revoke")
    assert parse_qs(revoke.content.decode()) == {"token": ["rt-to-revoke"]}
    last = _audit(hub)[-1]
    assert (last.action, last.name, last.outcome) == (
        "account_remove",
        "ana@example.com",
        "succeeded",
    )
    assert json.loads(last.details) == {"provider": "google", "address": "ana@example.com"}
    assert last.message == "Calendar didn't answer."


def test_remove_when_revoke_fails(hub):
    account = _google(hub)  # no fake for the revoke endpoint: it can't be reached
    assert hub.delete(f"/api/hub/accounts/{account}").json() == {
        "forgotten_by": [],
        "unanswered": [],
    }
    assert _rows(hub) == []


def test_no_secret_anywhere(hub):
    bodies = []
    password = _caldav(hub, password="p4ss-plant")
    google = _google(hub, refresh="rt-plant", secret="cs-plant")
    bodies.append(hub.get("/api/hub/oauth-clients").text)
    bodies.append(hub.get("/api/hub/accounts").text)
    bodies.append(hub.patch(f"/api/hub/accounts/{password['id']}", json={"name": "Home"}).text)
    bodies.append(hub.post(f"/api/hub/accounts/{password['id']}/reconnect").text)
    bodies.append(hub.post(f"/api/hub/accounts/{google}/reconnect").text)
    bodies.append(hub.delete(f"/api/hub/accounts/{password['id']}").text)
    bodies.append(hub.delete(f"/api/hub/accounts/{google}").text)
    records = _audit(hub)
    assert {r.action for r in records} >= {"account_connect", "account_rename", "account_remove"}
    rows = " ".join(
        str([getattr(r, c.name) for c in AuditRecord.__table__.columns]) for r in records
    )
    for planted in ("p4ss-plant", "rt-plant", "cs-plant"):
        assert all(planted not in body for body in bodies), planted
        assert planted not in rows, planted


def test_audit_unavailable_keeps_account(hub):
    account = _caldav(hub)

    async def broken(entry):
        raise AuditUnavailable("the database is locked")

    hub.app.state.audit.begin_app = broken
    answer = hub.delete(f"/api/hub/accounts/{account['id']}")
    assert answer.status_code == 503
    assert answer.json()["detail"]["code"] == "audit_unavailable"
    assert len(_rows(hub)) == 1
    renamed = hub.patch(f"/api/hub/accounts/{account['id']}", json={"name": "x"})
    assert renamed.status_code == 503
    assert _rows(hub)[0].name == "ana@example.com"
