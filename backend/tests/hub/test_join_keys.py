"""SA-5: each app has its own join key, and the hub takes the caller's identity from it."""

import pytest

from omnikrux.config import Settings
from omnikrux.hub.main import create_app
from tests.hub.conftest import beat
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
        {k: v for k, v in HUB_KEYS.items() if k != "join_key_calendar"},
        HUB_KEYS | {"join_key_calendar": KEYS["email"]},
    ],
)
def test_hub_refuses_missing_short_or_shared_keys(tmp_path, keys):
    with pytest.raises(SystemExit, match="can't start"):
        create_app(settings(tmp_path, **keys))
