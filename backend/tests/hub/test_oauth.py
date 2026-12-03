"""Signing in to Microsoft and Google from the hub: app registrations, PKCE, the callback."""

import base64
import hashlib
from urllib.parse import parse_qs, urlsplit

import httpx
from sqlalchemy import select

from omnikrux.hub.accounts import oauth
from omnikrux.hub.models import AccountRecord, OAuthClientRecord
from tests.hub.conftest import GOOGLE_TOKEN, MS_TOKEN, token_answer


def _clients(hub, provider="microsoft"):
    answer = hub.put(
        f"/api/hub/oauth-clients/{provider}", json={"client_id": "cid", "client_secret": "cs"}
    )
    assert answer.status_code == 200, answer.text


def _start(hub, provider="microsoft", **extra) -> dict:
    answer = hub.post("/api/hub/accounts/oauth/start", json={"provider": provider, **extra})
    assert answer.status_code == 200, answer.text
    return {k: v[0] for k, v in parse_qs(urlsplit(answer.json()["authorize_url"]).query).items()}


def _callback(hub, **query):
    return hub.get("/api/hub/oauth/callback", params=query, follow_redirects=False)


def _connect(hub, provider="microsoft", **token):
    url = MS_TOKEN if provider == "microsoft" else GOOGLE_TOKEN
    hub.outside.on("POST", url, lambda request: token_answer(**token))
    params = _start(hub, provider)
    return _callback(hub, state=params["state"], code="the-code")


def _rows(hub):
    async def read():
        async with hub.app.state.sessionmaker() as session:
            return (await session.execute(select(AccountRecord))).scalars().all()

    return hub.run(read())


def test_start_builds_pkce_url(hub):
    hub.register("email", ["mail.read", "mail.send", "calendar"])
    _clients(hub)
    params = _start(hub)
    assert params["response_type"] == "code"
    assert params["code_challenge_method"] == "S256"
    assert params["client_id"] == "cid"
    assert params["redirect_uri"] == "http://testserver/api/hub/oauth/callback"
    assert params["scope"] == (
        "Mail.ReadWrite Mail.Send Calendars.ReadWrite offline_access openid email User.Read"
    )
    assert len(params["state"]) >= 40
    _clients(hub, "google")
    google = _start(hub, "google")
    assert google["access_type"] == "offline" and google["prompt"] == "consent"
    assert google["include_granted_scopes"] == "true"


def test_start_without_apps_asks_to_send(hub):
    _clients(hub, "google")
    assert _start(hub, "google")["scope"] == (
        "https://www.googleapis.com/auth/gmail.send openid email"
    )


def test_start_needs_a_client(hub):
    answer = hub.post("/api/hub/accounts/oauth/start", json={"provider": "google"})
    assert answer.status_code == 409
    assert answer.json()["detail"] == {
        "code": "client_not_set",
        "message": "Add the Google client ID and secret first. The setup guide shows where to "
        "find them.",
    }


def test_callback_creates_account(hub):
    _clients(hub)
    hub.outside.on("POST", MS_TOKEN, lambda request: token_answer(refresh="rt-secret-1"))
    params = _start(hub)
    answer = _callback(hub, state=params["state"], code="the-code")
    assert answer.status_code == 303
    location = answer.headers["location"]
    assert location.startswith("/#/settings/mail-accounts?connected=acc_")
    form = parse_qs(hub.outside.to(MS_TOKEN)[0].content.decode())
    verifier = form["code_verifier"][0]
    challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).rstrip(b"=")
    assert challenge.decode() == params["code_challenge"]
    assert form["code"] == ["the-code"]
    assert form["redirect_uri"] == ["http://testserver/api/hub/oauth/callback"]
    (row,) = _rows(hub)
    assert row.id == location.rsplit("=", 1)[1]
    assert row.address == "ana@example.com" and row.provider == "microsoft"
    assert row.needs == ["mail.send"]
    assert b"rt-secret-1" not in row.secret_enc
    account = hub.get("/api/hub/accounts").json()["accounts"][0]
    assert account["state"] == "connected"
    assert "rt-secret-1" not in hub.get("/api/hub/accounts").text


def test_microsoft_address_falls_back_to_preferred_username():
    assert (
        oauth.address_of("microsoft", {"preferred_username": "bo@contoso.com"}) == "bo@contoso.com"
    )
    assert oauth.address_of("google", {"preferred_username": "bo@contoso.com"}) is None


def test_callback_bad_state(hub):
    _clients(hub)
    hub.outside.on("POST", MS_TOKEN, lambda request: token_answer())
    assert (
        _callback(hub, state="unknown", code="c")
        .headers["location"]
        .endswith("error=sign_in_expired_try_again")
    )
    params = _start(hub)
    assert "connected=" in _callback(hub, state=params["state"], code="c").headers["location"]
    again = _callback(hub, state=params["state"], code="c")
    assert again.headers["location"].endswith("error=sign_in_expired_try_again")
    old = _start(hub)
    signins = hub.app.state.accounts.signins
    signins._pending[old["state"]].started -= oauth.PENDING_SECONDS + 1
    late = _callback(hub, state=old["state"], code="c")
    assert late.headers["location"].endswith("error=sign_in_expired_try_again")
    assert len(_rows(hub)) == 1


def test_callback_access_denied(hub):
    _clients(hub)
    params = _start(hub)
    answer = _callback(hub, state=params["state"], error="access_denied")
    assert answer.headers["location"] == "/#/settings/mail-accounts?error=access_denied"
    assert _rows(hub) == []
    assert hub.outside.calls == []


def test_callback_provider_down(hub):
    _clients(hub)
    hub.outside.on("POST", MS_TOKEN, lambda request: httpx.Response(503))
    params = _start(hub)
    answer = _callback(hub, state=params["state"], code="c")
    assert answer.headers["location"].endswith("error=provider_unreachable")
    assert _rows(hub) == []


def test_same_mailbox_twice_updates(hub):
    _clients(hub, "google")
    _connect(
        hub,
        "google",
        email="ana@example.com",
        refresh="rt-old",
        scope="openid email https://www.googleapis.com/auth/gmail.send",
    )
    hub.register("calendar", ["calendar"])
    _connect(
        hub,
        "google",
        email="Ana@Example.com",
        refresh="rt-new",
        # Google answers every scope granted so far (include_granted_scopes).
        scope="openid https://www.googleapis.com/auth/gmail.send https://www.googleapis.com/auth/calendar",
    )
    (row,) = _rows(hub)
    assert row.needs == ["mail.send", "calendar"]
    assert hub.run(hub.app.state.accounts.store.secret(row.id)) == {"refresh_token": "rt-new"}
    # A sign-in again without a new refresh token keeps the stored one.
    _connect(hub, "google", email="ana@example.com", refresh=None)
    assert hub.run(hub.app.state.accounts.store.secret(row.id)) == {"refresh_token": "rt-new"}


def test_new_account_needs_refresh_token(hub):
    _clients(hub, "google")
    answer = _connect(hub, "google", refresh=None)
    assert answer.headers["location"].endswith("error=sign_in_failed")
    assert _rows(hub) == []


def test_client_secret_never_returned(hub):
    hub.put(
        "/api/hub/oauth-clients/google",
        json={"client_id": "abc.apps.googleusercontent.com", "client_secret": "s3cr3t-value"},
    )
    answer = hub.get("/api/hub/oauth-clients")
    assert "s3cr3t-value" not in answer.text
    google = next(c for c in answer.json() if c["provider"] == "google")
    assert google == {
        "provider": "google",
        "client_id": "abc.apps.googleusercontent.com",
        "secret_set": True,
        "redirect_url": "http://testserver/api/hub/oauth/callback",
    }
    # Leaving the secret out keeps it.
    hub.put("/api/hub/oauth-clients/google", json={"client_id": "other"})
    assert hub.run(hub.app.state.accounts.store.client("google")) == ("other", "s3cr3t-value")

    async def raw():
        async with hub.app.state.sessionmaker() as session:
            return (await session.execute(select(OAuthClientRecord))).scalars().one()

    assert b"s3cr3t-value" not in hub.run(raw()).client_secret_enc


def test_microsoft_full_scope_uris(hub):
    _clients(hub)
    scope = "openid https://graph.microsoft.com/Mail.Send https://graph.microsoft.com/user.read"
    _connect(hub, scope=scope)
    (row,) = _rows(hub)
    assert row.needs == ["mail.send"]


def test_reconnect_other_mailbox_refused(hub):
    _clients(hub)
    _connect(hub, email="ana@example.com")
    (row,) = _rows(hub)
    hub.outside.on("POST", MS_TOKEN, lambda request: token_answer(email="bob@example.com"))
    url = hub.post(f"/api/hub/accounts/{row.id}/reconnect").json()["authorize_url"]
    state = parse_qs(urlsplit(url).query)["state"][0]
    answer = _callback(hub, state=state, code="the-code")
    assert answer.headers["location"].endswith("?error=wrong_account")
    assert [r.address for r in _rows(hub)] == ["ana@example.com"]


def test_client_change_audited(hub):
    _clients(hub)
    hub.put("/api/hub/oauth-clients/microsoft", json={"client_id": "cid2"})
    records = [
        r for r in hub.get("/api/audit").json()["records"] if r["action"] == "oauth_client_change"
    ]
    assert [r["details"]["secret_changed"] for r in records] == [False, True]
    assert '"cs"' not in str(records) and "cid" not in str(records)
