"""Lending account sign-ins to apps over the internal port (contract section 2)."""

import asyncio
from datetime import UTC, datetime, timedelta
from urllib.parse import parse_qs

import httpx
import pytest

from omnikrux.hub.accounts.oauth import TokenSet
from omnikrux.hub.accounts.service import LendError
from tests.hub.conftest import GOOGLE_TOKEN, MS_TOKEN, beat, token_answer

ALL = ["mail.read", "mail.send", "calendar"]


@pytest.fixture(autouse=True)
def _email_app(hub):
    hub.register("email", ALL)


def _oauth_account(hub, provider="microsoft", needs=ALL, refresh="rt-1") -> str:
    hub.put(f"/api/hub/oauth-clients/{provider}", json={"client_id": "cid", "client_secret": "cs"})
    store = hub.app.state.accounts.store
    tokens = TokenSet("unused", None, refresh)  # type: ignore[arg-type]
    return hub.run(store.upsert_oauth(provider, "ana@example.com", needs, tokens)).id


def _lend(hub, account_id, app="email", need="mail.read", **options):
    return hub.internal(
        "POST",
        f"/internal/accounts/{account_id}/credentials",
        app=app,
        json={"app": app, "need": need},
        **options,
    )


def test_lend_oauth_token_cached(hub):
    hub.register("email", ALL)
    account = _oauth_account(hub)
    hub.outside.on("POST", MS_TOKEN, lambda request: token_answer(access="at-9", refresh=None))
    first = _lend(hub, account)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["kind"] == "oauth" and body["provider"] == "microsoft"
    assert body["access_token"] == "at-9" and body["address"] == "ana@example.com"
    assert body["expires_at"].endswith("Z")
    assert _lend(hub, account).json() == body
    (call,) = hub.outside.to(MS_TOKEN)
    form = parse_qs(call.content.decode())
    assert form["grant_type"] == ["refresh_token"] and form["refresh_token"] == ["rt-1"]
    assert "Mail.ReadWrite" in form["scope"][0]


def test_short_lived_token_refreshed(hub):
    account = _oauth_account(hub, "google")
    answers = iter(["at-a", "at-b"])
    hub.outside.on(
        "POST", GOOGLE_TOKEN, lambda request: token_answer(access=next(answers), expires_in=120)
    )
    assert _lend(hub, account).json()["access_token"] == "at-a"
    assert _lend(hub, account).json()["access_token"] == "at-b"  # 2 minutes left is too little


def test_concurrent_lend_refreshes_once(hub):
    account = _oauth_account(hub)
    hub.register("calendar", ["calendar"])
    hub.outside.on(
        "POST", MS_TOKEN, lambda request: token_answer(access="at-2", refresh="rt-rotated")
    )
    service = hub.app.state.accounts

    async def both():
        return await asyncio.gather(
            service.lend(account, "email", "mail.read"),
            service.lend(account, "calendar", "calendar"),
        )

    first, second = hub.run(both())
    assert first["access_token"] == second["access_token"] == "at-2"
    assert len(hub.outside.to(MS_TOKEN)) == 1
    assert hub.run(service.store.secret(account)) == {"refresh_token": "rt-rotated"}


def test_revoked_grant_expires_once(hub):
    account = _oauth_account(hub, "google")
    hub.outside.on(
        "POST", GOOGLE_TOKEN, lambda request: httpx.Response(400, json={"error": "invalid_grant"})
    )
    for _ in range(3):
        answer = _lend(hub, account)
        assert answer.status_code == 409
        assert answer.json()["detail"] == {
            "code": "sign_in_expired",
            "message": "Google sign-in for ana@example.com expired. Sign in again in Settings.",
        }
    assert len(hub.outside.to(GOOGLE_TOKEN)) == 1  # expired: no more calls to Google
    notices = hub.get("/api/hub/notices").json()["notices"]
    assert [(n["title"], n["level"], n["link"]) for n in notices] == [
        ("Google sign-in for ana@example.com expired", "warning", "/#/settings/mail-accounts")
    ]
    assert hub.get("/api/hub/accounts").json()["accounts"][0]["state"] == "sign_in_expired"
    # Signing in again clears it.
    store = hub.app.state.accounts.store
    hub.run(
        store.upsert_oauth(
            "google", "ana@example.com", ["mail.read"], TokenSet("x", None, "rt-new")
        )
    )  # type: ignore[arg-type]
    hub.outside.on("POST", GOOGLE_TOKEN, lambda request: token_answer(access="at-ok"))
    assert _lend(hub, account).json()["access_token"] == "at-ok"


def test_provider_down_is_unreachable(hub):
    account = _oauth_account(hub)
    hub.outside.on("POST", MS_TOKEN, lambda request: httpx.Response(503))
    answer = _lend(hub, account)
    assert answer.status_code == 502
    assert answer.json()["detail"]["code"] == "provider_unreachable"
    assert hub.get("/api/hub/accounts").json()["accounts"][0]["state"] == "unreachable"
    hub.outside.on("POST", MS_TOKEN, lambda request: token_answer())
    assert _lend(hub, account).status_code == 200
    assert hub.get("/api/hub/accounts").json()["accounts"][0]["state"] == "connected"


def test_need_not_granted(hub):
    hub.register("email", ALL)
    account = _oauth_account(hub, needs=["mail.send"])
    answer = _lend(hub, account, need="mail.read")
    assert answer.status_code == 403
    assert answer.json()["detail"] == {
        "code": "need_not_granted",
        "message": "Sign in again in Settings to let Email read mail from this account.",
    }
    assert hub.outside.calls == []


def test_accounts_for_lists_missing(hub):
    # A mail-only app: a CalDAV account can grant it nothing, so it is left out.
    hub.register("email", ["mail.read", "mail.send"])
    hub.register("calendar", ["calendar"])
    google = _oauth_account(hub, "google", needs=["mail.send"])
    body = {"provider": "caldav", "address": "bo@example.com", "username": "bo", "password": "p"}
    hub.outside.on("PROPFIND", "https://dav.example.com/", lambda request: httpx.Response(207))
    caldav = hub.post(
        "/api/hub/accounts/password", json=body | {"caldav": {"url": "https://dav.example.com/"}}
    ).json()["id"]
    for_calendar = hub.internal("GET", "/internal/accounts?app=calendar", app="calendar").json()[
        "accounts"
    ]
    assert {a["id"]: a["missing"] for a in for_calendar} == {google: ["calendar"], caldav: []}
    assert for_calendar[0] == {
        "id": google,
        "provider": "google",
        "address": "ana@example.com",
        "name": "ana@example.com",
        "state": "connected",
        "needs": ["mail.send"],
        "missing": ["calendar"],
        "mine": False,
        "people": for_calendar[0]["people"],  # the ones who say they have this account (#467)
    }
    assert len(for_calendar[0]["people"]) == 1
    for_email = hub.internal("GET", "/internal/accounts?app=email").json()["accounts"]
    assert [a["id"] for a in for_email] == [google]
    assert for_email[0]["missing"] == ["mail.read"]
    assert hub.internal("GET", "/internal/accounts?app=unknown").status_code == 403
    browser = hub.get("/api/hub/accounts").json()["accounts"][0]
    assert browser["missing"] == [
        {"id": "email", "title": "Email", "needs": ["mail.read"]},
        {"id": "calendar", "title": "Calendar", "needs": ["calendar"]},
    ]


def test_password_account_lent(hub):
    store = hub.app.state.accounts.store
    server = {
        "username": "ana",
        "imap": {"host": "imap.example.com", "port": 993, "security": "tls"},
        "smtp": {"host": "smtp.example.com", "port": 465, "security": "tls"},
    }
    account = hub.run(
        store.upsert_password(
            "imap", "ana@example.com", ["mail.read", "mail.send"], "pw", server, None
        )
    ).id
    answer = _lend(hub, account, need="mail.send")
    assert answer.json() == {
        "kind": "password",
        "provider": "imap",
        "address": "ana@example.com",
        "username": "ana",
        "password": "pw",
        "imap": server["imap"],
        "smtp": server["smtp"],
    }


def test_lend_marks_used(hub):
    hub.register("email", ALL)
    account = _oauth_account(hub)
    hub.outside.on("POST", MS_TOKEN, lambda request: token_answer())
    _lend(hub, account)
    _lend(hub, account)
    listed = hub.get("/api/hub/accounts").json()["accounts"][0]
    assert listed["used_by"] == [{"id": "email", "title": "Email"}]
    assert listed["last_used_at"].endswith("Z")


def test_lending_needs_the_join_key(hub):
    account = _oauth_account(hub)
    assert _lend(hub, account, key=None).status_code == 401
    assert _lend(hub, account, key="w" * 40).status_code == 401
    assert hub.internal("GET", "/internal/accounts?app=email", key=None).status_code == 401
    # Never on the public port.
    public = hub.post(
        f"/internal/accounts/{account}/credentials", json={"app": "email", "need": "mail.read"}
    )
    assert public.status_code in (401, 404)
    assert _lend(hub, "acc_000000000000").json()["detail"]["code"] == "account_not_found"


def test_need_not_declared(hub):
    account = _oauth_account(hub)
    hub.register("monitoring", [])
    answer = _lend(hub, account, app="monitoring", need="mail.read")
    assert answer.status_code == 403 and answer.json()["detail"]["code"] == "need_not_declared"
    for named in ("stranger", "hub"):  # a body naming another app: the key decides
        answer = hub.internal(
            "POST",
            f"/internal/accounts/{account}/credentials",
            app="monitoring",
            json={"app": named, "need": "mail.read"},
        )
        assert answer.status_code == 403 and answer.json()["detail"]["code"] == "not_your_app"
    assert hub.outside.calls == []  # refused before any token is fetched


def test_account_removed_during_a_refresh_leaves_no_cached_token(hub, monkeypatch):
    account = _oauth_account(hub)
    service = hub.app.state.accounts

    async def scenario():
        started, release = asyncio.Event(), asyncio.Event()

        async def slow_refresh(*args):
            started.set()
            await release.wait()
            return TokenSet("at-late", datetime.now(UTC) + timedelta(hours=1), None)

        monkeypatch.setattr("omnikrux.hub.accounts.service.refresh", slow_refresh)
        lending = asyncio.create_task(service.lend(account, "email", "mail.read"))
        await started.wait()
        await service.store.remove(account)  # what removing the account in Settings does
        service.drop(account)
        release.set()
        with pytest.raises(LendError) as caught:
            await lending
        return caught.value

    error = hub.run(scenario())
    assert error.status == 404
    assert account not in service._tokens  # the lock stays: one lock per account, always


def test_an_app_not_registered_yet_gets_no_account_list(hub):
    """An empty list would tell a starting app to forget every account it holds (CA-158)."""
    _oauth_account(hub, "google", needs=["calendar"])
    answer = hub.internal("GET", "/internal/accounts?app=calendar", app="calendar")
    assert answer.status_code == 409
    assert answer.json()["detail"]["code"] == "app_not_registered"
    hub.register("calendar", ["calendar"])
    listed = hub.internal("GET", "/internal/accounts?app=calendar", app="calendar")
    assert len(listed.json()["accounts"]) == 1


def test_an_app_cannot_declare_needs_that_are_not_its_own(hub):
    refused = hub.internal(
        "POST",
        "/internal/apps/heartbeat",
        app="calendar",
        json=beat("calendar", needs=["mail.read", "calendar"]),
    )
    assert refused.status_code == 409


def test_invalid_grant_clears_the_cached_token(hub):
    account = _oauth_account(hub, "google")
    service = hub.app.state.accounts
    service.remember(account, TokenSet("at-old", datetime.now(UTC) + timedelta(seconds=60), None))
    hub.outside.on(
        "POST", GOOGLE_TOKEN, lambda request: httpx.Response(400, json={"error": "invalid_grant"})
    )
    answer = _lend(hub, account)
    assert answer.json()["detail"]["code"] == "sign_in_expired", answer.text
    assert account not in service._tokens
