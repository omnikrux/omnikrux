"""X49 fixes for everyone: a lockout leaves one audit record and one notice, the proxy headers
count only from OMNIKRUX_TRUSTED_PROXIES, the environment's retention keeps the floor, and an
admin can end a person's sessions."""

import time

import pytest

from omnikrux.config import Settings
from omnikrux.hub.main import create_app
from omnikrux.hub.people.credentials import _code
from omnikrux.hub.people.gate import SESSION_COOKIE
from tests.hub.conftest import HubClient
from tests.hub.split import HUB_KEYS
from tests.signin import PASSWORD, TOTP_KEY, USERNAME, sign_in

WRONG = {"username": USERNAME, "password": "wrong password!", "code": "123456"}


def lockouts(hub) -> list:
    records = hub.run(hub.app.state.audit.list(action="sign_in")).records
    return [r for r in records if (r.details or {}).get("lockout")]


def warnings(hub, secret: str) -> list[str]:
    """The notice titles the administrator with session `secret` sees."""
    answer = hub.get("/api/hub/notices", headers={"cookie": f"{SESSION_COOKIE}={secret}"})
    return [n["title"] for n in answer.json()["notices"]]


def test_a_break_glass_lockout_is_recorded_once_with_a_notice(hub):
    answers = [hub.post("/api/hub/signin/break-glass", json=WRONG).status_code for _ in range(8)]
    assert answers == [401] * 5 + [429] * 3
    [record] = lockouts(hub)
    assert record.outcome == "failed" and record.name == USERNAME
    assert record.details == {"method": "break_glass", "address": "testclient", "lockout": True}
    secret = sign_in(hub)
    assert [t for t in warnings(hub, secret) if "locked" in t] == [
        "Sign-in locked for 15 minutes after too many wrong tries from testclient"
    ]


def test_a_guesser_who_stops_at_the_limit_is_still_recorded(hub):
    answers = [hub.post("/api/hub/signin/break-glass", json=WRONG).status_code for _ in range(5)]
    assert answers == [401] * 5  # no sixth try
    assert len(lockouts(hub)) == 1
    secret = sign_in(hub)
    assert len([t for t in warnings(hub, secret) if "locked" in t]) == 1


def test_a_new_lockout_window_is_recorded_again(hub):
    for _ in range(6):
        hub.post("/api/hub/signin/break-glass", json=WRONG)
    failures = hub.app.state.failures
    failures._reported = {k: t - 16 * 60 for k, t in failures._reported.items()}  # 16 min on
    assert hub.post("/api/hub/signin/break-glass", json=WRONG).status_code == 429
    assert len(lockouts(hub)) == 2


def test_a_setup_code_lockout_is_recorded_once(fresh_hub):
    wrong = {"code": "AAAA-BBBB-CCCC"}
    answers = [fresh_hub.post("/api/hub/setup/check", json=wrong).status_code for _ in range(7)]
    assert answers == [403] * 5 + [429] * 2
    [record] = lockouts(fresh_hub)
    assert record.actor == "testclient" and record.details["method"] == "setup_code"


def _proxied_hub(tmp_path, trusted: list[str], peer: str):
    settings = Settings(
        data_dir=tmp_path, kubeconfig="", in_container=False, trusted_proxies=trusted, **HUB_KEYS
    )
    return HubClient(create_app(settings, internal_port=8081), client=(peer, 50000))


@pytest.mark.parametrize(
    ("trusted", "peer", "secure", "address"),
    [
        ([], "10.1.2.3", False, "10.1.2.3"),  # nobody trusted: the headers are ignored
        (["10.0.0.0/8"], "192.168.5.5", False, "192.168.5.5"),  # not from the proxy
        (["10.0.0.0/8"], "10.1.2.3", True, "203.0.113.9"),  # from the proxy
    ],
)
def test_forwarded_headers_count_only_from_a_trusted_proxy(
    tmp_path, trusted, peer, secure, address
):
    with _proxied_hub(tmp_path, trusted, peer) as hub:
        secret = sign_in(hub)  # creates the administrator
        hub.cookies.clear()
        form = {
            "username": USERNAME,
            "password": PASSWORD,
            "code": _code(TOTP_KEY, int(time.time() // 30) + 1),
        }
        headers = {"x-forwarded-proto": "https", "x-forwarded-for": "203.0.113.9"}
        answer = hub.post("/api/hub/signin/break-glass", json=form, headers=headers)
        assert answer.status_code == 200, answer.text
        assert ("secure" in answer.headers["set-cookie"].lower()) is secure
        assert f"Break-glass sign-in by admin from {address}" in warnings(hub, secret)


@pytest.mark.parametrize(("trusted", "warned"), [([], 1), (["10.0.0.0/8"], 0)])
def test_an_untrusted_proxy_saying_https_is_logged_once(tmp_path, caplog, trusted, warned):
    with _proxied_hub(tmp_path, trusted, "10.1.2.3") as hub:
        for _ in range(2):
            hub.get("/api/hub/me", headers={"x-forwarded-proto": "https"})
    said = [r for r in caplog.records if "OMNIKRUX_TRUSTED_PROXIES" in r.getMessage()]
    assert len(said) == warned


def test_the_app_address_check_sees_the_real_peer_not_the_forwarded_one(tmp_path):
    """The host and app-address checks run outside the proxy headers: a browser behind the
    trusted proxy is never taken for an app, whatever address it forwards."""
    from omnikrux.hub.main import PublicTrustedHost

    with _proxied_hub(tmp_path, ["10.0.0.0/8"], "10.1.2.3") as hub:
        [guard] = [m for m in hub.app.user_middleware if m.cls is PublicTrustedHost]
        guard.kwargs["app_addresses"].add("198.51.100.7")  # as if that app had joined
        answer = hub.get("/api/hub/me", headers={"x-forwarded-for": "198.51.100.7"})
        assert answer.status_code == 200, answer.text


def test_a_retention_under_the_floor_from_the_environment_is_raised_with_a_notice(tmp_path):
    settings = Settings(
        data_dir=tmp_path, kubeconfig="", in_container=False, audit_keep_days=30, **HUB_KEYS
    )
    with HubClient(create_app(settings, internal_port=8081)) as hub:
        secret = sign_in(hub)
        assert hub.get("/api/audit/size").json()["keep_days"] == 90
        assert warnings(hub, secret) == [
            "OMNIKRUX_AUDIT_KEEP_DAYS=30 is under the floor: audit records are kept 90 days."
        ]
    with HubClient(create_app(settings, internal_port=8081)) as hub:  # a restart: still one
        assert len(warnings(hub, sign_in(hub))) == 1


def test_bad_trusted_proxies_stop_the_start(monkeypatch):
    from omnikrux.config import get_settings, load_settings

    monkeypatch.setenv("OMNIKRUX_TRUSTED_PROXIES", "10.0.0.0/8, proxy.local")
    get_settings.cache_clear()
    try:
        with pytest.raises(SystemExit, match="OMNIKRUX_TRUSTED_PROXIES"):
            load_settings()
    finally:
        get_settings.cache_clear()


def test_an_admin_ends_a_persons_sessions_and_it_is_audited(hub):
    people = hub.app.state.people
    user = hub.run(people.break_glass())
    other = hub.run(people.start_session(user.id, "break_glass"))
    assert hub.run(people.session_identity(other)) is not None
    made = hub.post(
        "/api/hub/tokens",
        json={
            "name": "ci",
            "expires_in_days": 30,
            "grants": [{"role": "viewer", "app": "omnikrux"}],
        },
    )
    bearer = {"Authorization": f"Bearer {made.json()['token']}"}
    assert hub.get("/api/hub/me", headers=bearer).json()["user"]["actor"] == "token ci"

    assert hub.delete("/api/hub/people/nobody/sessions").status_code == 404
    answer = hub.delete(f"/api/hub/people/{user.id}/sessions")
    assert answer.status_code == 204
    assert hub.run(people.session_identity(other)) is None
    assert hub.get("/api/clusters").json()["detail"]["code"] == "signed_out"  # this one too
    hub.cookies.clear()
    assert hub.get("/api/hub/me", headers=bearer).json()["user"] is None  # and their tokens
    [record] = hub.run(hub.app.state.audit.list(action="sessions_end")).records
    assert (record.outcome, record.name, record.details) == (
        "succeeded",
        USERNAME,
        {"user": user.id},
    )


def test_a_removed_grant_and_a_revoked_token_are_named_in_the_audit(hub):
    added = hub.post(
        "/api/hub/grants",
        json={
            "subject_kind": "group",
            "subject": "platform",
            "role": "viewer",
            "app": "monitoring",
        },
    ).json()
    assert hub.delete(f"/api/hub/grants/{added['id']}").status_code == 204
    assert hub.delete(f"/api/hub/grants/{added['id']}").status_code == 404
    [removed] = hub.run(hub.app.state.audit.list(action="grant_remove")).records
    assert removed.name == "Viewer on Monitoring for platform"
    assert removed.details["id"] == added["id"] and removed.details["subject"] == "platform"

    token = hub.post(
        "/api/hub/tokens",
        json={
            "name": "ci deploys",
            "expires_in_days": 30,
            "grants": [{"role": "viewer", "app": "monitoring"}],
        },
    ).json()
    assert hub.delete(f"/api/hub/tokens/{token['id']}").status_code == 204
    assert hub.delete(f"/api/hub/tokens/{token['id']}").status_code == 404
    [revoked] = hub.run(hub.app.state.audit.list(action="token_revoke")).records
    assert (revoked.name, revoked.details) == ("ci deploys", {"token": token["id"]})
