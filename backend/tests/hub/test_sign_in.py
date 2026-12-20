"""X41 sign-in: the setup code, the break-glass administrator, single sign-on against a fake
issuer, sessions, grants with scopes and service tokens, all through the hub's public port."""

import base64
import json
import time
import typing
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from google.auth import crypt, jwt
from starlette.websockets import WebSocketDisconnect

from omnikrux.config import Settings
from omnikrux.hub.main import create_app
from omnikrux.hub.people.credentials import _code, password_matches
from omnikrux.hub.people.gate import SESSION_COOKIE, SIGNIN_COOKIE
from omnikrux.hub.people.reset import main, reset
from omnikrux.security.identity import HUB_APP, Grant
from tests.hub.conftest import HubClient
from tests.hub.split import HUB_KEYS
from tests.signin import PASSWORD, TOTP_KEY, USERNAME, sign_in

ISSUER = "https://idp.example"
STRONG = "correct horse battery staple"


def audited(hub) -> list[tuple[str, str]]:
    return [(r.action, r.outcome) for r in hub.run(hub.app.state.audit.list()).records]


def next_code(key: str, ahead: int = 1) -> str:
    return _code(key, int(time.time() // 30) + ahead)


# First setup


def test_a_fresh_install_needs_setup_and_answers_nothing_else(fresh_hub):
    me = fresh_hub.get("/api/hub/me").json()
    assert me["setup"] == "needed" and me["user"] is None
    assert fresh_hub.get("/api/health").status_code == 200
    answer = fresh_hub.get("/api/clusters")
    assert answer.status_code == 503 and answer.json()["detail"]["code"] == "setup_needed"
    assert fresh_hub.app.state.setup_code


def test_the_setup_code_creates_the_administrator_once(fresh_hub):
    code = fresh_hub.app.state.setup_code
    wrong = fresh_hub.post("/api/hub/setup/check", json={"code": "AAAA-BBBB-CCCC"})
    assert wrong.status_code == 403 and wrong.json()["detail"]["code"] == "bad_setup_code"

    checked = fresh_hub.post("/api/hub/setup/check", json={"code": code.lower()}).json()
    key = checked["totp_key"]
    assert checked["otpauth"].startswith("otpauth://totp/")
    form = {"code": code, "username": "Root", "password": STRONG, "totp_key": key}
    weak = fresh_hub.post("/api/hub/setup", json=form | {"password": "short", "totp_code": "1"})
    assert weak.json()["detail"]["code"] == "weak_password"
    bad = fresh_hub.post("/api/hub/setup", json=form | {"totp_code": "000000"})
    assert bad.json()["detail"]["code"] == "bad_totp_code"

    done = fresh_hub.post("/api/hub/setup", json=form | {"totp_code": next_code(key, 0)})
    assert done.status_code == 200, done.text
    assert SESSION_COOKIE in done.cookies
    me = fresh_hub.get("/api/hub/me").json()
    assert me["setup"] == "done"
    assert me["user"]["actor"] == "root (break-glass)" and me["user"]["method"] == "break_glass"
    assert fresh_hub.get("/api/clusters").status_code == 200
    assert ("setup_claim", "succeeded") in audited(fresh_hub)

    again = fresh_hub.post("/api/hub/setup", json=form | {"totp_code": next_code(key)})
    assert again.status_code == 409 and fresh_hub.app.state.setup_code is None


def test_each_start_of_an_unclaimed_hub_logs_a_new_code(tmp_path, caplog):
    settings = Settings(data_dir=tmp_path, kubeconfig="", in_container=False, **HUB_KEYS)
    codes = []
    for _ in range(2):
        with HubClient(create_app(settings, internal_port=8081)) as client:
            codes.append(client.app.state.setup_code)
            assert f"Setup code: {codes[-1]}" in caplog.text
    assert codes[0] != codes[1]


# Break-glass


def test_break_glass_sign_in_needs_password_and_a_fresh_code(hub):
    assert hub.post("/api/hub/signout").status_code == 204
    hub.cookies.clear()
    assert hub.get("/api/hub/me").json()["user"] is None
    assert hub.get("/api/clusters").json()["detail"]["code"] == "signed_out"

    form = {"username": USERNAME, "password": PASSWORD, "code": next_code(TOTP_KEY)}
    wrong = hub.post("/api/hub/signin/break-glass", json=form | {"password": "nope" * 4})
    assert wrong.status_code == 401 and wrong.json()["detail"]["code"] == "bad_sign_in"

    signed = hub.post("/api/hub/signin/break-glass", json=form)
    assert signed.status_code == 200, signed.text
    assert hub.get("/api/hub/me").json()["user"]["method"] == "break_glass"
    [notice] = hub.get("/api/hub/notices").json()["notices"]
    assert notice["title"].startswith("Break-glass sign-in by admin")
    assert ("sign_in", "failed") in audited(hub) and ("sign_in", "succeeded") in audited(hub)

    hub.cookies.clear()
    replay = hub.post("/api/hub/signin/break-glass", json=form)  # the same code works once
    assert replay.status_code == 401


def test_break_glass_tries_are_limited(hub):
    form = {"username": USERNAME, "password": "wrong password!", "code": "123456"}
    answers = [hub.post("/api/hub/signin/break-glass", json=form).status_code for _ in range(6)]
    assert answers == [401] * 5 + [429]


def test_a_burst_of_break_glass_tries_still_counts_each_one(hub):
    form = {"username": USERNAME, "password": "wrong password!", "code": "123456"}
    with ThreadPoolExecutor(10) as pool:
        answers = list(
            pool.map(lambda _: hub.post("/api/hub/signin/break-glass", json=form), range(10))
        )
    codes = sorted(a.status_code for a in answers)
    assert codes == [401] * 5 + [429] * 5


def test_a_malformed_cookie_from_another_site_does_not_sign_you_out(hub):
    secret = hub.cookies.get(SESSION_COOKIE)
    hub.cookies.clear()
    odd = {"cookie": f"foo=bar baz; {SESSION_COOKIE}={secret}"}
    assert hub.get("/api/hub/me", headers=odd).json()["user"]["actor"] == "admin (break-glass)"


def test_a_refused_stream_closes_with_a_code_the_browser_sees(hub):
    hub.cookies.clear()
    with pytest.raises(WebSocketDisconnect) as closed, hub.websocket_connect("/api/watch") as ws:
        ws.receive_text()
    assert closed.value.code == 4401


# Single sign-on against a fake issuer


@pytest.fixture
def issuer(hub):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    numbers = key.public_key().public_numbers()

    def b64(n: int) -> str:
        raw = n.to_bytes((n.bit_length() + 7) // 8, "big")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

    meta = {
        "issuer": ISSUER,
        "authorization_endpoint": f"{ISSUER}/authorize",
        "token_endpoint": f"{ISSUER}/token",
        "jwks_uri": f"{ISSUER}/keys",
    }
    jwks = {"keys": [{"kty": "RSA", "kid": "k1", "n": b64(numbers.n), "e": b64(numbers.e)}]}
    hub.outside.on("GET", f"{ISSUER}/.well-known/", lambda r: httpx.Response(200, json=meta))
    hub.outside.on("GET", f"{ISSUER}/keys", lambda r: httpx.Response(200, json=jwks))
    signer = crypt.RSASigner.from_string(pem, key_id="k1")

    class Issuer:
        claims: typing.ClassVar[dict] = {}

        def sign(self, **claims) -> str:
            now = int(time.time())
            body = {"iss": ISSUER, "aud": "omni", "iat": now, "exp": now + 300} | claims
            return jwt.encode(signer, body).decode()

        def answers(self, **claims):
            def token(request: httpx.Request) -> httpx.Response:
                form = parse_qs(request.content.decode())
                assert form["code_verifier"] and form["code"] == ["the-code"]
                return httpx.Response(200, json={"id_token": self.sign(**claims)})

            hub.outside.on("POST", f"{ISSUER}/token", token)

    configured = hub.put(
        "/api/hub/sso",
        json={"provider": "oidc", "issuer": ISSUER, "client_id": "omni", "client_secret": "s"},
    )
    assert configured.status_code == 200, configured.text
    return Issuer()


def sso_sign_in(hub, issuer, **claims) -> httpx.Response:
    """A browser that signs in with the provider and comes back with `claims`."""
    hub.cookies.clear()
    started = hub.get("/api/hub/signin/sso?next=%23/clusters", follow_redirects=False)
    assert started.status_code == 303, started.text
    query = parse_qs(urlsplit(started.headers["location"]).query)
    assert query["code_challenge_method"] == ["S256"]
    hub.cookies.set(SIGNIN_COOKIE, started.cookies[SIGNIN_COOKIE], path="/api/hub/signin/")
    issuer.answers(nonce=claims.pop("nonce", query["nonce"][0]), **claims)
    return hub.get(
        f"/api/hub/signin/callback?code=the-code&state={query['state'][0]}",
        follow_redirects=False,
    )


def test_single_sign_on_signs_in_and_grants_decide_what_is_seen(hub, issuer):
    back = sso_sign_in(hub, issuer, sub="u1", email="ana@example.com", groups=["ops"])
    assert back.status_code == 303 and back.headers["location"] == "/#/clusters"
    me = hub.get("/api/hub/me").json()
    assert me["user"]["actor"] == "ana@example.com" and me["user"]["method"] == "sso"
    assert hub.get("/api/clusters").json()["detail"]["code"] == "no_access"

    people = hub.app.state.people
    hub.run(people.add_grant("group", "ops", Grant("viewer", "kubernetes", "c1")))
    assert hub.get("/api/clusters").status_code == 200
    assert hub.get("/api/hub/channels").json()["detail"]["code"] == "forbidden"
    assert hub.post("/api/hub/session-settings").json()["detail"]["code"] == "forbidden"
    assert ("sign_in", "succeeded") in audited(hub)


@pytest.mark.parametrize(
    ("claims", "error"),
    [
        ({"nonce": "other"}, "couldn't be verified"),
        ({"iss": "https://evil.example"}, "couldn't be verified"),
        ({"aud": "someone-else"}, "couldn't be verified"),
        ({"email": "eve@other.example", "email_verified": True}, "Only example.com"),
        ({"email": "ana@example.com", "email_verified": False}, "Only example.com"),
    ],
)
def test_single_sign_on_refuses_a_bad_answer(hub, issuer, claims, error):
    hub.run(
        hub.app.state.people.save_sso(
            {"provider": "oidc", "issuer": ISSUER, "client_id": "omni"}
            | {"allowed_domain": "example.com"},
            "s",
        )
    )
    back = sso_sign_in(hub, issuer, **({"sub": "u1", "email": "ana@example.com"} | claims))
    assert back.status_code == 303
    assert back.headers["location"].startswith("/#/signin?error=")
    assert (
        error in parse_qs(urlsplit(back.headers["location"]).fragment.split("?", 1)[1])["error"][0]
    )
    assert hub.get("/api/hub/me").json()["user"] is None
    assert ("sign_in", "failed") in audited(hub)


def test_failed_single_sign_ons_cannot_flood_the_audit_trail(hub, issuer):
    for _ in range(7):
        sso_sign_in(hub, issuer, sub="u1", email="ana@example.com", nonce="other")
    assert audited(hub).count(("sign_in", "failed")) == 5


def test_a_sign_in_started_in_another_browser_is_refused(hub, issuer):
    started = hub.get("/api/hub/signin/sso", follow_redirects=False)
    state = parse_qs(urlsplit(started.headers["location"]).query)["state"][0]
    hub.cookies.clear()  # the callback lands in a browser without the state cookie
    back = hub.get(f"/api/hub/signin/callback?code=x&state={state}", follow_redirects=False)
    assert "another%20browser" in back.headers["location"]


def sso_test(hub, issuer, **claims) -> httpx.Response:
    """The signed-in admin presses Test sign-in: same browser, same session."""
    started = hub.get("/api/hub/signin/sso?test=true", follow_redirects=False)
    assert started.status_code == 303, started.text
    query = parse_qs(urlsplit(started.headers["location"]).query)
    hub.cookies.set(SIGNIN_COOKIE, started.cookies[SIGNIN_COOKIE], path="/api/hub/signin/")
    issuer.answers(nonce=claims.pop("nonce", query["nonce"][0]), **claims)
    return hub.get(
        f"/api/hub/signin/callback?code=the-code&state={query['state'][0]}",
        follow_redirects=False,
    )


def test_a_test_sign_in_shows_the_person_and_changes_nothing(hub, issuer):
    page = sso_test(hub, issuer, sub="u9", email="<b>@example.com", groups=["ops"])
    assert page.status_code == 200 and "text/html" in page.headers["content-type"]
    assert "&lt;b&gt;@example.com" in page.text and "ops" in page.text
    assert SESSION_COOKIE not in page.headers.get("set-cookie", "")
    assert hub.get("/api/hub/me").json()["user"]["method"] == "break_glass"
    assert [u["kind"] for u in hub.get("/api/hub/people").json()["users"]] == ["break_glass"]

    refused = sso_test(hub, issuer, sub="u9", nonce="other")
    assert refused.status_code == 200 and "be verified" in refused.text


def test_a_test_sign_in_is_the_admins_only(hub, issuer):
    hub.cookies.clear()
    assert hub.get("/api/hub/signin/sso?test=true", follow_redirects=False).status_code == 401


# Service tokens


def make_token(hub, *grants: dict) -> tuple[str, str]:
    answer = hub.post(
        "/api/hub/tokens", json={"name": "ci", "expires_in_days": 30, "grants": list(grants)}
    )
    assert answer.status_code == 201, answer.text
    return answer.json()["id"], answer.json()["token"]


def test_a_service_token_works_alone_within_its_grants(hub):
    token_id, token = make_token(hub, {"role": "viewer", "app": "kubernetes"})
    assert hub.get("/api/hub/tokens").json()[0].get("token") is None  # shown once only
    hub.cookies.clear()
    bearer = {"Authorization": f"Bearer {token}"}
    assert hub.get("/api/clusters", headers=bearer).status_code == 200
    me = hub.get("/api/hub/me", headers=bearer).json()
    assert me["user"]["actor"] == "token ci"
    forbidden = hub.put("/api/hub/session-settings", headers=bearer, json={})
    assert forbidden.status_code == 403 and forbidden.json()["detail"]["code"] == "forbidden"
    # Scripts send no Origin; a bearer write is not a browser's cross-site form.
    evil = {"Origin": "https://evil.example"} | bearer
    assert (
        hub.post("/api/hub/tokens", headers=evil, json={}).json()["detail"]["code"] == "forbidden"
    )

    hub.cookies.set(SESSION_COOKIE, "x")  # a cookie never adds to a bearer
    assert hub.get("/api/hub/me", headers=bearer).json()["user"]["actor"] == "token ci"
    hub.cookies.clear()

    sign_in(hub)
    assert hub.delete(f"/api/hub/tokens/{token_id}").status_code == 204
    hub.cookies.clear()
    assert hub.get("/api/clusters", headers=bearer).json()["detail"]["code"] == "signed_out"
    assert ("token_create", "succeeded") in audited(hub)


def test_an_auditor_reads_the_trail_but_cannot_change_how_long_it_is_kept(hub):
    _, token = make_token(hub, {"role": "auditor", "app": HUB_APP})
    hub.cookies.clear()
    bearer = {"Authorization": f"Bearer {token}"}
    assert hub.get("/api/audit", headers=bearer).status_code == 200
    refused = hub.put("/api/audit/keep", headers=bearer, json={"days": 1})
    assert refused.status_code == 403 and refused.json()["detail"]["code"] == "forbidden"
    export = "/api/audit/export?start=2026-01-01&end=2026-12-31"
    assert hub.get(export, headers=bearer).status_code == 200
    records = hub.run(hub.app.state.audit.list()).records
    assert any(r.action == "audit_export" and r.actor == "token ci" for r in records)

    sign_in(hub)
    _, viewer = make_token(hub, {"role": "viewer", "app": HUB_APP})
    hub.cookies.clear()
    for path in ("/api/audit", "/api/audit/chain", export):
        answer = hub.get(path, headers={"Authorization": f"Bearer {viewer}"})
        assert answer.status_code == 403, path


def test_a_token_never_holds_more_than_its_maker(hub):
    people = hub.app.state.people
    user = hub.run(people.sso_user(ISSUER, "u2", "bo@example.com", "Bo", []))
    hub.run(people.add_grant("user", user.id, Grant("admin", "omnikrux")))
    viewer = hub.run(people.add_grant("user", user.id, Grant("viewer", "kubernetes", "c1")))
    hub.cookies.set(SESSION_COOKIE, hub.run(people.start_session(user.id, "sso")))
    ok = {"role": "viewer", "app": "kubernetes", "cluster": "c1", "namespace": "web"}
    _, token = make_token(hub, ok)
    bearer = {"Authorization": f"Bearer {token}"}
    assert hub.get("/api/hub/me", headers=bearer).json()["grants"] != []
    beyond = hub.post(
        "/api/hub/tokens",
        json={"name": "x", "expires_in_days": 1, "grants": [ok | {"cluster": "c2"}]},
    )
    assert beyond.status_code == 403 and beyond.json()["detail"]["code"] == "beyond_your_grants"
    # The maker loses the grant: the token loses it too.
    hub.run(people.remove_grant(viewer["id"]))
    assert hub.get("/api/hub/me", headers=bearer).json()["grants"] == []


def test_a_token_stops_using_group_grants_once_its_maker_stops_signing_in(hub):
    people = hub.app.state.people
    user = hub.run(people.sso_user(ISSUER, "u3", "cy@example.com", "Cy", ["ops"]))
    hub.run(people.add_grant("user", user.id, Grant("admin", "omnikrux")))
    hub.run(people.add_grant("group", "ops", Grant("viewer", "kubernetes")))
    hub.cookies.set(SESSION_COOKIE, hub.run(people.start_session(user.id, "sso")))
    _, token = make_token(hub, {"role": "viewer", "app": "kubernetes"})
    hub.cookies.clear()
    bearer = {"Authorization": f"Bearer {token}"}
    assert hub.get("/api/clusters", headers=bearer).status_code == 200
    # Cy left: the provider's groups are no longer refreshed, so they stop counting.
    people._clock = lambda: datetime.now(UTC) + timedelta(hours=13)
    assert hub.get("/api/clusters", headers=bearer).json()["detail"]["code"] == "no_access"


def test_grants_check_their_scope_rules(hub):
    def add(**grant):
        return hub.post("/api/hub/grants", json={"subject_kind": "group", "subject": "g"} | grant)

    assert add(role="viewer", app="monitoring", cluster="c1").status_code == 422
    assert add(role="viewer", app="kubernetes", namespace="web").status_code == 422
    assert add(role="viewer", app="nowhere").status_code == 422
    added = add(role="operator", app="infra", environment="prod")
    assert added.status_code == 201
    assert hub.delete(f"/api/hub/grants/{added.json()['id']}").status_code == 204
    assert ("grant_add", "succeeded") in audited(hub)


def test_a_grant_names_a_known_cluster_and_the_audit_names_the_person(hub):
    people = hub.app.state.people
    user = hub.run(people.sso_user(ISSUER, "u9", "di@example.com", "Di Person", []))
    body = {"subject_kind": "user", "subject": user.id, "role": "viewer", "app": "kubernetes"}
    refused = hub.post("/api/hub/grants", json=body | {"cluster": "kind-dev"})
    assert refused.status_code == 400 and refused.json()["detail"]["code"] == "unknown_cluster"
    registry = hub.app.state.registry

    async def known():
        return [SimpleNamespace(id="c1")]

    registry.list = known
    assert hub.post("/api/hub/grants", json=body | {"cluster": "c1"}).status_code == 201
    record = next(r for r in hub.run(hub.app.state.audit.list()).records if r.action == "grant_add")
    assert "for Di Person" in str(record.__dict__)


def test_a_session_ends_after_its_idle_time(hub):
    people = hub.app.state.people
    hub.run(people.save_timeouts(5, 12))
    people._clock = lambda: datetime.now(UTC) + timedelta(minutes=6)
    assert hub.get("/api/clusters").json()["detail"]["code"] == "signed_out"


def test_identity_travels_encoded_and_round_trips():
    from omnikrux.security.identity import Identity

    me = Identity(
        "user",
        "u1",
        "Ana",
        "ana@example.com",
        "sso",
        (Grant("viewer", "kubernetes", "c1", "web"), Grant("admin", "monitoring")),
        credential=("session", "secret"),
    )
    carried = Identity.decode(me.for_app("kubernetes").encode())
    assert carried.grants == (Grant("viewer", "kubernetes", "c1", "web"),)
    assert carried.credential is None and "secret" not in json.dumps(me.encode())


def test_the_reset_command_replaces_password_and_key_and_is_audited(hub):
    _, token = make_token(hub, {"role": "admin", "app": "kubernetes"})

    said: list[str] = []
    answers = iter([STRONG, STRONG])

    def ask(prompt: str) -> str:
        if "code" in prompt:
            key = said[0].rsplit(" ", 1)[1]
            return next_code(key, 0)
        return next(answers)

    assert hub.run(reset(hub.app.state.settings, ask, said.append)) == 0
    user = hub.run(hub.app.state.people.break_glass())
    assert password_matches(STRONG, user.password_hash)
    assert hub.get("/api/hub/me").json()["user"] is None  # its sessions ended
    hub.cookies.clear()
    stolen = hub.get("/api/clusters", headers={"Authorization": f"Bearer {token}"})
    assert stolen.json()["detail"]["code"] == "signed_out"  # and its tokens
    assert ("break_glass_reset", "succeeded") in audited(hub)


def test_the_reset_command_with_no_input_changes_nothing(hub):
    before = hub.run(hub.app.state.people.break_glass()).password_hash
    said: list[str] = []

    def ask(prompt: str) -> str:
        raise EOFError

    assert main(hub.app.state.settings, ask, said.append) == 1
    assert said == ["Cancelled. Nothing changed."]
    assert hub.run(hub.app.state.people.break_glass()).password_hash == before


def test_two_first_sign_ins_at_once(hub):
    import asyncio

    people = hub.app.state.people

    async def both():
        return await asyncio.gather(
            *[people.sso_user(ISSUER, "same", "s@example.com", "Same", []) for _ in range(2)]
        )

    first, second = hub.run(both())
    assert first.id == second.id
