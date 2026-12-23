"""SA-5: each app has its own join key, and the hub takes the caller's identity from it."""

import pytest
from fastapi.testclient import TestClient

from omnikrux.config import Settings, get_settings, load_settings, missing_join_keys
from omnikrux.hub.main import create_app
from omnikrux.joinkey import HEADER, key_matches, key_owner
from tests.hub.conftest import INTERNAL, beat
from tests.hub.split import HUB_KEYS, KEYS
from tests.hub.test_lending import ALL, _oauth_account


def test_calendar_key_cannot_borrow_for_email(hub):
    hub.register("email", ALL)
    hub.register("calendar", ["calendar"])
    account = _oauth_account(hub)
    lend = hub.internal(
        "POST",
        f"/internal/accounts/{account}/credentials",
        app="calendar",
        json={"app": "email", "need": "mail.read"},
    )
    assert lend.status_code == 403
    assert lend.json()["detail"]["code"] == "not_your_app"
    listed = hub.internal("GET", "/internal/accounts?app=email", app="calendar")
    assert listed.status_code == 403
    # Without the body field, the key decides: Calendar asks for a need it never declared.
    own = hub.internal(
        "POST",
        f"/internal/accounts/{account}/credentials",
        app="calendar",
        json={"need": "mail.read"},
    )
    assert own.status_code != 200


def test_heartbeat_with_another_apps_id_is_409(hub):
    answer = hub.internal("POST", "/internal/apps/heartbeat", app="calendar", json=beat("email"))
    assert answer.status_code == 409
    assert hub.app.state.directory.get("email") is None


def test_only_cluster_apps_borrow_cluster_credentials(hub):
    for app in ("email", "calendar"):
        answer = hub.internal(
            "POST", "/internal/clusters/c1/credentials", app=app, json={"reject": None}
        )
        assert answer.status_code == 403
    answer = hub.internal(
        "POST", "/internal/clusters/c1/credentials", app="kubernetes", json={"reject": None}
    )
    assert answer.status_code == 404  # past the gate: the cluster is unknown


def test_audit_is_written_only_as_the_caller(hub):
    entry = {"scope": "app", "actor": "a", "action": "delete", "kind": "message", "app": "email"}
    assert (
        hub.internal(
            "POST", "/internal/audit", app="calendar", json=entry | {"by": "email"}
        ).status_code
        == 403
    )
    forged = entry | {"by": "calendar"}
    assert hub.internal("POST", "/internal/audit", app="calendar", json=forged).status_code == 403
    assert (
        hub.internal(
            "POST", "/internal/audit", app="email", json=entry | {"by": "email"}
        ).status_code
        == 200
    )


def settings(tmp_path, **keys) -> Settings:
    return Settings(data_dir=tmp_path, kubeconfig="", in_container=False, **keys)


def test_hub_with_the_old_single_key_stops_with_upgrade_steps(tmp_path):
    with pytest.raises(SystemExit, match="OMNIKRUX_JOIN_KEY_KUBERNETES"):
        create_app(settings(tmp_path, join_key="k" * 40))


@pytest.mark.parametrize(
    "keys",
    [
        HUB_KEYS | {"join_key_email": "short"},
        HUB_KEYS | {"join_key_calendar": KEYS["email"]},
    ],
)
def test_hub_refuses_short_or_shared_keys(tmp_path, keys):
    with pytest.raises(SystemExit, match="can't start"):
        create_app(settings(tmp_path, **keys))


def _open_record(hub, app: str, **extra) -> int:
    entry = {"scope": "app", "actor": "a", "action": "delete", "kind": "message", "app": app}
    answer = hub.internal("POST", "/internal/audit", app=app, json=entry | {"by": app} | extra)
    assert answer.status_code == 200, answer.text
    return answer.json()["id"]


def test_only_the_opener_finishes_an_audit_record(hub):
    record = _open_record(hub, "email")
    done = {"outcome": "succeeded", "message": None}
    other = hub.internal("POST", f"/internal/audit/{record}/finish", app="calendar", json=done)
    assert other.status_code == 403 and other.json()["detail"]["code"] == "not_your_app"
    own = hub.internal("POST", f"/internal/audit/{record}/finish", app="email", json=done)
    assert own.status_code == 200 and own.json() == {"finished": True}


def test_finish_open_reaches_only_the_callers_own_records(hub):
    entry = {
        "by": "kubernetes",
        "scope": "cluster",
        "actor": "a",
        "action": "node_shell",
        "kind": "pods",
        "name": "shell-1",
        "cluster_id": "c1",
        "namespace": "kube-system",
    }
    assert hub.internal("POST", "/internal/audit", app="kubernetes", json=entry).status_code == 200
    where = {"action": "node_shell", "cluster_id": "c1", "namespace": "kube-system"}
    finish = where | {"name": "shell-1", "outcome": "ended", "message": None}
    for app in ("monitoring", "email"):
        answer = hub.internal("POST", "/internal/audit/finish-open", app=app, json=finish)
        assert answer.status_code == 200 and answer.json() == {"found": False}, app
    answer = hub.internal("POST", "/internal/audit/finish-open", app="kubernetes", json=finish)
    assert answer.json() == {"found": True}


def test_only_cluster_apps_write_cluster_audit_records(hub):
    entry = {
        "scope": "cluster",
        "actor": "a",
        "action": "scale",
        "kind": "pods",
        "cluster_id": "c1",
    }
    for app in ("email", "calendar"):
        answer = hub.internal("POST", "/internal/audit", app=app, json=entry | {"by": app})
        assert answer.status_code == 403, app
    for app in ("kubernetes", "monitoring"):
        answer = hub.internal("POST", "/internal/audit", app=app, json=entry | {"by": app})
        assert answer.status_code == 200, app


def test_notify_comes_from_the_caller(hub):
    note = {"title": "Dentist", "link": "/#/calendar/42"}
    forged = hub.internal("POST", "/internal/notify", app="email", json=note | {"app": "calendar"})
    assert forged.status_code == 403 and forged.json()["detail"]["code"] == "not_your_app"
    answer = hub.internal("POST", "/internal/notify", app="email", json=note)
    assert answer.status_code == 200, answer.text
    [notice] = hub.get("/api/hub/notices").json()["notices"]
    assert notice["app"] == "email"


def test_an_address_that_showed_a_join_key_is_refused_on_the_public_port(tmp_path):
    """X36 SA-1: an app container must not use the public port as admin."""
    from tests.hub.conftest import INTERNAL, HubClient
    from tests.signin import sign_in

    settings = Settings(data_dir=tmp_path, kubeconfig="", in_container=False, **HUB_KEYS)
    app = create_app(settings, internal_port=8081)
    headers = {"x-omnikrux-join-key": KEYS["email"]}
    with HubClient(app, client=("172.20.0.5", 4000)) as from_app:
        sign_in(from_app)
        assert from_app.get("/api/clusters").status_code == 200  # not known yet
        assert (
            from_app.post(
                f"{INTERNAL}/internal/apps/heartbeat", headers=headers, json=beat("email")
            ).status_code
            == 200
        )
        refused = from_app.get("/api/clusters")
        assert refused.status_code == 403
        assert refused.json() == {"detail": "Apps use the internal port."}
    for browser in ("172.20.0.1", "127.0.0.1"):
        with HubClient(app, client=(browser, 4000)) as other:
            sign_in(other)
            assert other.get("/api/clusters").status_code == 200


def _hub_with(tmp_path, **keys):
    return TestClient(create_app(settings(tmp_path, **keys), internal_port=8081))


def test_hub_starts_with_no_keys_and_refuses_every_internal_call(tmp_path):
    with _hub_with(tmp_path) as hub:
        for sent in ({}, {HEADER: ""}, {HEADER: "x" * 40}):
            answer = hub.get(INTERNAL + "/internal/accounts?app=email", headers=sent)
            assert answer.status_code in (401, 403, 404)
        assert hub.get("/api/health").status_code == 200


def test_hub_with_only_emails_key_accepts_email_and_refuses_the_rest(tmp_path):
    with _hub_with(tmp_path, join_key_email=KEYS["email"]) as hub:
        mail = hub.post(
            INTERNAL + "/internal/apps/heartbeat",
            headers={HEADER: KEYS["email"]},
            json=beat("email"),
        )
        assert mail.status_code == 200
        other = hub.post(
            INTERNAL + "/internal/apps/heartbeat",
            headers={HEADER: KEYS["calendar"]},
            json=beat("calendar"),
        )
        assert other.status_code in (401, 403)


def test_the_hub_names_the_apps_without_a_key():
    only_email = Settings(join_key_email=KEYS["email"])
    line = missing_join_keys(only_email)
    assert "Kubernetes" in line and "OMNIKRUX_JOIN_KEY_KUBERNETES" in line
    assert "Email" not in line
    assert missing_join_keys(Settings(**HUB_KEYS)) is None
    two = missing_join_keys(
        Settings(**{k: v for k, v in HUB_KEYS.items() if k[9:] not in ("email", "infra")})
    )
    assert two == (
        "No join key for Email and Cloud: these apps can't join until "
        "OMNIKRUX_JOIN_KEY_EMAIL and OMNIKRUX_JOIN_KEY_INFRA are set."
    )


@pytest.mark.parametrize("sent", [None, b"", b"wrong" * 10])
def test_an_empty_key_never_matches(sent):
    headers = [] if sent is None else [(HEADER.encode(), sent)]
    scope = {"type": "http", "headers": headers}
    assert not key_matches(scope, "")
    assert key_owner(scope, {"email": ""}) is None


def test_an_app_with_an_empty_key_does_not_start(monkeypatch):
    monkeypatch.setenv("OMNIKRUX_JOIN_KEY", "")
    get_settings.cache_clear()
    try:
        with pytest.raises(SystemExit, match="OMNIKRUX_JOIN_KEY must be set"):
            load_settings(join_key=True)
    finally:
        get_settings.cache_clear()
