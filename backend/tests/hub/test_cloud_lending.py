"""Only Cloud (`infra`) borrows cloud credentials from the hub, and only for a login it lists."""

import pytest

from omnikrux.cloud.http import CloudError


@pytest.fixture
def login(hub):
    store = hub.app.state.cloud.store
    account = hub.run(store.create("aws", "entered", "123456789012", "Test", "user", {}, None))
    lent = []

    class Adapter:
        async def lend(self, config):
            lent.append(config.id)
            if config.scope == "refused":
                raise CloudError("Sign in again.", status=401)
            return {"kind": "aws", "access_key_id": "AKIA", "expires_at": None}

        async def sign(self, config, method, url, body):
            return {"authorization": "Signature x"}

        async def session(self, config):
            lent.append(config.id)
            if config.scope == "refused":
                raise CloudError("Oracle Cloud would not make a session token.", status=404)
            return {"kind": "oci_session", "token": "upst"}

    adapters = hub.app.state.cloud.adapters
    saved = dict(adapters)
    adapters.update(aws=Adapter(), oci=Adapter())
    yield account, lent
    adapters.clear()
    adapters.update(saved)


@pytest.mark.parametrize("app", ["kubernetes", "monitoring", "email", "calendar"])
def test_other_apps_never_get_cloud_credentials(hub, login, app):
    account, lent = login
    for method, path, body in (
        ("GET", "/internal/cloud/accounts", None),
        ("POST", f"/internal/cloud/accounts/{account.id}/credentials", None),
        ("POST", f"/internal/cloud/accounts/{account.id}/sign", {"method": "GET", "url": "x"}),
        ("POST", f"/internal/cloud/accounts/{account.id}/session", None),
        ("POST", f"/internal/cloud/accounts/{account.id}/state-key", None),
    ):
        answer = hub.internal(method, path, app=app, json=body)
        assert answer.status_code == 403, path
    assert lent == []


def test_cloud_lists_logins_without_secrets_and_borrows(hub, login):
    account, lent = login
    listed = hub.internal("GET", "/internal/cloud/accounts", app="infra").json()
    (one,) = listed
    assert one.pop("added_at")
    assert listed == [{"id": account.id, "provider": "aws", "name": "Test", "scope": account.scope,
                       "has_state_key": False}]  # fmt: skip
    answer = hub.internal("POST", f"/internal/cloud/accounts/{account.id}/credentials", app="infra")
    assert answer.status_code == 200
    assert answer.json()["access_key_id"] == "AKIA"
    assert lent == [account.id]


def test_unknown_login_404_and_refused_login_409(hub, login):
    answer = hub.internal("POST", "/internal/cloud/accounts/nope/credentials", app="infra")
    assert answer.json()["detail"]["code"] == "unknown_account"
    store = hub.app.state.cloud.store
    refused = hub.run(store.create("aws", "entered", "refused", "Old", "user", {}, None))
    answer = hub.internal("POST", f"/internal/cloud/accounts/{refused.id}/credentials", app="infra")
    assert answer.status_code == 409
    assert answer.json()["detail"] == {
        "code": "cloud_login",
        "message": "Sign in again.",
        "status": 401,
    }


def test_sign_is_oracle_only(hub, login):
    account, _ = login
    body = {"method": "GET", "url": "https://iaas.eu-frankfurt-1.oci.oraclecloud.com/x"}
    answer = hub.internal(
        "POST", f"/internal/cloud/accounts/{account.id}/sign", app="infra", json=body
    )
    assert answer.status_code == 400
    assert answer.json()["detail"]["code"] == "not_signed"
    wrong = {"method": "DELETE", "url": body["url"]}
    answer = hub.internal(
        "POST", f"/internal/cloud/accounts/{account.id}/sign", app="infra", json=wrong
    )
    assert answer.status_code == 422


def test_session_is_oracle_only_and_says_when_refused(hub, login):
    account, lent = login
    path = f"/internal/cloud/accounts/{account.id}/session"
    answer = hub.internal("POST", path, app="infra")
    assert answer.status_code == 400 and answer.json()["detail"]["code"] == "not_oci"
    store = hub.app.state.cloud.store
    tenancy = "ocid1.tenancy.oc1..aaa"
    oracle = hub.run(store.create("oci", "entered", tenancy, "Oracle", "user", {}, None))
    answer = hub.internal("POST", f"/internal/cloud/accounts/{oracle.id}/session", app="infra")
    assert answer.status_code == 200 and answer.json()["token"] == "upst"
    refused = hub.run(store.create("oci", "entered", "refused", "Old", "user", {}, None))
    answer = hub.internal("POST", f"/internal/cloud/accounts/{refused.id}/session", app="infra")
    assert answer.status_code == 409
    assert answer.json()["detail"]["code"] == "cloud_login"
    assert "session token" in answer.json()["detail"]["message"]
    assert lent == [oracle.id, refused.id]  # the AWS login never reached an adapter
    answer = hub.internal("POST", "/internal/cloud/accounts/nope/session", app="infra")
    assert answer.json()["detail"]["code"] == "unknown_account"


def test_state_key_is_oracle_only_and_lent_only_once_kept(hub, login):
    account, _ = login
    answer = hub.internal("POST", f"/internal/cloud/accounts/{account.id}/state-key", app="infra")
    assert answer.status_code == 400 and answer.json()["detail"]["code"] == "not_oci"
    store = hub.app.state.cloud.store
    oracle = hub.run(store.create("oci", "cli", "ocid1.tenancy.oc1..k", "Oracle", "u", {}, None))
    path = f"/internal/cloud/accounts/{oracle.id}/state-key"
    answer = hub.internal("POST", path, app="infra")
    assert answer.status_code == 409 and answer.json()["detail"]["code"] == "no_state_key"
    key = {"access_key_id": "ck0123456789abcdef", "secret_access_key": "cs-secret"}
    hub.run(store.set_state_key(oracle.id, key))
    listed = hub.internal("GET", "/internal/cloud/accounts", app="infra")
    assert "cs-secret" not in listed.text
    assert [a["has_state_key"] for a in listed.json() if a["id"] == oracle.id] == [True]
    assert hub.internal("POST", path, app="infra").json() == key
    assert hub.internal("POST", path, app="kubernetes").status_code == 403
    answer = hub.internal("POST", "/internal/cloud/accounts/nope/state-key", app="infra")
    assert answer.json()["detail"]["code"] == "unknown_account"
