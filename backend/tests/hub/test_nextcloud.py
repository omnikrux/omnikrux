"""Sign in with Nextcloud (Login Flow v2) against a fake Nextcloud."""

import json

import httpx
import pytest

from omnikrux.hub.accounts import nextcloud

BASE = "https://cloud.example.com"
PASSWORD = "app-pass-Zx81"


class Cloud:
    """A fake server: answers 404 on the poll until `grant` is set."""

    def __init__(self, hub, base=BASE, login=None, poll=None, server=None, login_name="ana"):
        self.hub, self.base = hub, base
        self.grant = False
        self.deleted: list[httpx.Request] = []
        self.delete_status = 200
        self.login_name = login_name
        self.server = server or base
        login = login or f"{base}/login/v2/flow/abc"
        poll = poll or f"{base}/login/v2/poll"
        hub.outside.on(
            "POST",
            f"{base}/index.php/login/v2",
            lambda r: httpx.Response(
                200, json={"poll": {"token": "tok", "endpoint": poll}, "login": login}
            ),
        )
        hub.outside.on("POST", f"{base}/login/v2/poll", self._poll)
        hub.outside.on(
            "PROPFIND",
            f"{base}/remote.php/dav",
            lambda r: httpx.Response(
                207 if r.headers.get("authorization", "").startswith("Basic ") else 401
            ),
        )
        hub.outside.on("DELETE", f"{base}/ocs/v2.php/core/apppassword", self._delete)

    def _poll(self, request):
        if not self.grant:
            return httpx.Response(404)
        return httpx.Response(
            200,
            json={"server": self.server, "loginName": self.login_name, "appPassword": PASSWORD},
        )

    def _delete(self, request):
        self.deleted.append(request)
        return httpx.Response(self.delete_status)


def _ask(hub):
    """The browser's poll, with the 2 second gap lifted."""
    for waiting in hub.app.state.accounts.nextcloud._waiting.values():
        waiting.last_poll = float("-inf")


def _start(hub, server=BASE):
    return hub.post("/api/hub/accounts/nextcloud/start", json={"server": server})


def _status(hub, sign_in_id):
    _ask(hub)
    return hub.get(f"/api/hub/accounts/nextcloud/{sign_in_id}").json()


def test_waits_on_404_then_grants_and_saves_a_caldav_account(hub):
    cloud = Cloud(hub)
    started = _start(hub)
    assert started.status_code == 200, started.text
    assert started.json()["login_url"] == f"{BASE}/login/v2/flow/abc"
    sid = started.json()["sign_in_id"]
    assert hub.outside.to(f"{BASE}/index.php/login/v2")[0].headers["user-agent"] == "OmniKrux"
    assert _status(hub, sid)["status"] == "waiting"
    cloud.grant = True
    done = _status(hub, sid)
    assert done["status"] == "connected", done
    account = done["account"]
    assert account["provider"] == "caldav" and account["signin"] == "nextcloud"
    assert account["address"] == "ana@cloud.example.com"
    assert PASSWORD not in json.dumps(done)
    secret = hub.run(hub.app.state.accounts.store.secret(account["id"]))
    assert secret["password"] == PASSWORD
    hub.register("calendar", ["calendar"])
    lent = hub.run(hub.app.state.accounts.lend(account["id"], "calendar", "calendar"))
    assert lent["kind"] == "password" and lent["caldav"]["url"] == f"{BASE}/remote.php/dav"
    assert "signin" not in lent and "nextcloud" not in lent
    assert account["server"]["caldav"]["url"] == f"{BASE}/remote.php/dav"
    # A grant is used once.
    assert _status(hub, sid)["status"] == "expired"


def test_polls_are_never_faster_than_two_seconds(hub):
    Cloud(hub)
    sid = _start(hub).json()["sign_in_id"]
    _status(hub, sid)
    hub.get(f"/api/hub/accounts/nextcloud/{sid}")
    hub.get(f"/api/hub/accounts/nextcloud/{sid}")
    assert len(hub.outside.to(f"{BASE}/login/v2/poll")) == 1


def test_expires_after_twenty_minutes(hub):
    Cloud(hub)
    sid = _start(hub).json()["sign_in_id"]
    for waiting in hub.app.state.accounts.nextcloud._waiting.values():
        waiting.started -= nextcloud.WAIT_SECONDS + 1
    answer = _status(hub, sid)
    assert answer == {
        "status": "expired",
        "message": "The Nextcloud sign-in timed out. Start again.",
    }


@pytest.mark.parametrize(
    "extra",
    [
        {"login": "https://evil.example.org/login"},
        {"poll": "https://evil.example.org/poll"},
    ],
)
def test_another_origin_in_the_start_answer_is_refused(hub, extra):
    Cloud(hub, **extra)
    answer = _start(hub)
    assert answer.status_code == 422
    assert "another site" in answer.json()["detail"]["message"]
    assert hub.app.state.accounts.nextcloud._waiting == {}


def test_a_returned_server_on_another_origin_is_refused(hub):
    cloud = Cloud(hub, server="https://evil.example.org")
    cloud.grant = True
    sid = _start(hub).json()["sign_in_id"]
    answer = _status(hub, sid)
    assert answer["status"] == "failed"
    assert hub.run(hub.app.state.accounts.store.list()) == []


def test_http_is_refused_for_a_server_that_is_not_local(hub):
    answer = _start(hub, "http://cloud.example.com")
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "bad_server"
    Cloud(hub, base="http://localhost:8080")
    assert _start(hub, "http://localhost:8080").status_code == 200


def test_sign_in_again_refuses_another_login_name(hub):
    cloud = Cloud(hub)
    cloud.grant = True
    first = _status(hub, _start(hub).json()["sign_in_id"])["account"]
    cloud.login_name = "bob"
    again = hub.post(f"/api/hub/accounts/{first['id']}/reconnect")
    assert again.status_code == 200, again.text
    answer = _status(hub, again.json()["sign_in_id"])
    assert answer["status"] == "failed"
    assert "different Nextcloud user" in answer["message"]
    assert len(cloud.deleted) == 1  # the password made for the wrong user is taken back
    cloud.login_name = "ana"
    ok = _status(hub, hub.post(f"/api/hub/accounts/{first['id']}/reconnect").json()["sign_in_id"])
    assert ok["status"] == "connected" and ok["account"]["id"] == first["id"]


@pytest.mark.parametrize("status", [200, 500, None])
def test_remove_revokes_the_app_password_and_removes_whatever_it_answers(hub, status):
    cloud = Cloud(hub)
    cloud.grant = True
    account = _status(hub, _start(hub).json()["sign_in_id"])["account"]
    if status is None:
        hub.outside.on(
            "DELETE",
            f"{BASE}/ocs/v2.php/core/apppassword",
            lambda r: (_ for _ in ()).throw(httpx.ConnectError("down")),
        )
    else:
        cloud.delete_status = status
    assert hub.delete(f"/api/hub/accounts/{account['id']}").status_code == 200
    assert hub.run(hub.app.state.accounts.store.list()) == []
    if status is not None:
        (call,) = cloud.deleted
        assert call.headers["ocs-apirequest"] == "true"
        assert call.headers["authorization"].startswith("Basic ")


def test_the_password_stays_out_of_listings_and_the_audit_log(hub):
    cloud = Cloud(hub)
    cloud.grant = True
    _status(hub, _start(hub).json()["sign_in_id"])
    assert PASSWORD not in hub.get("/api/hub/accounts").text
    (row,) = hub.run(hub.app.state.accounts.store.list())
    assert PASSWORD not in json.dumps(row.server)
    audit = hub.get("/api/audit")
    assert audit.status_code == 200 and "account_connect" in audit.text
    assert PASSWORD not in audit.text and "login/v2" not in audit.text


def test_a_failed_save_takes_the_new_app_password_back(hub, monkeypatch):
    cloud = Cloud(hub)
    cloud.grant = True
    store = hub.app.state.accounts.store

    async def locked(*_args, **_kwargs):
        raise RuntimeError("database is locked")

    monkeypatch.setattr(store, "upsert_password", locked)
    sid = _start(hub).json()["sign_in_id"]
    with pytest.raises(RuntimeError):
        _status(hub, sid)
    (call,) = cloud.deleted
    assert call.headers["authorization"].startswith("Basic ")
    assert hub.run(store.list()) == []
