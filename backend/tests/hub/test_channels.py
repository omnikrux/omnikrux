"""Notification channels in Settings: adding, checking, secrets kept back, the built-in one."""

import json

import httpx
import pytest

SLACK = "https://hooks.slack.com/services/T000/B000/planted-secret-value"


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="ok")


def _add(hub, **body):
    return hub.post("/api/hub/channels", json=body)


def test_builtin_is_default(hub):
    listed = hub.get("/api/hub/channels").json()
    assert listed["default_id"] == "ch_omnikrux"
    (builtin,) = listed["channels"]
    assert builtin["kind"] == "omnikrux" and builtin["builtin"] and builtin["is_default"]
    for answer in (
        hub.delete("/api/hub/channels/ch_omnikrux"),
        hub.patch("/api/hub/channels/ch_omnikrux", json={"name": "Mine"}),
    ):
        assert answer.status_code == 409
        assert answer.json()["detail"]["code"] == "builtin_channel"


def test_secrets_hidden(hub):
    added = _add(hub, kind="slack", name="Ops", secrets={"webhook_url": SLACK})
    assert added.status_code == 201, added.text
    channel = added.json()
    assert channel["secret_set"] == {"webhook_url": True}
    renamed = hub.patch(f"/api/hub/channels/{channel['id']}", json={"name": "Ops room"})
    assert renamed.json()["secret_set"] == {"webhook_url": True}  # left out: kept
    hub.outside.on("POST", SLACK, _ok)
    assert hub.post(f"/api/hub/channels/{channel['id']}/test").json()["ok"] is True
    seen = json.dumps([hub.get("/api/hub/channels").json(), hub.get("/api/audit").json()])
    assert "planted-secret-value" not in seen and "hooks.slack.com" not in seen
    assert "planted-secret-value" not in json.dumps(hub.get("/api/hub/notices").json())


def test_slack_url_checked(hub):
    answer = _add(hub, kind="slack", name="Ops", secrets={"webhook_url": "https://example.com/x"})
    assert answer.status_code == 422
    assert answer.json()["detail"]["code"] == "bad_webhook_url"


def test_settings_checked(hub):
    cases = [
        ({"kind": "slack", "name": " ", "secrets": {"webhook_url": SLACK}}, "bad_name"),
        ({"kind": "webhook", "name": "W", "secrets": {"url": "http://example.com/h"}}, "bad_url"),
        ({"kind": "ntfy", "name": "N", "settings": {"topic": "a b"}}, "bad_topic"),
        (
            {
                "kind": "email",
                "name": "E",
                "settings": {"account_id": "acc_000000000000", "to": "a@b.io"},
            },
            "bad_account",
        ),
        ({"kind": "email", "name": "E", "settings": {"to": "not an address"}}, "bad_address"),
        # too long is refused before the pattern reads it
        ({"kind": "email", "name": "E", "settings": {"to": "a" * 300 + "@b.io"}}, "bad_address"),
        ({"kind": "email", "name": "E", "settings": {"to": "a@" + "." * 1_990}}, "bad_address"),
    ]
    for body, code in cases:
        answer = _add(hub, **body)
        assert answer.status_code == 422, body
        assert answer.json()["detail"]["code"] == code, (body, answer.text)
    local = _add(hub, kind="webhook", name="W", secrets={"url": "http://127.0.0.1:9000/h"})
    assert local.status_code == 201  # http only to this machine
    ntfy = _add(hub, kind="ntfy", name="N", settings={"topic": "omni_krux-1"}).json()
    assert ntfy["settings"] == {"server": "https://ntfy.sh", "topic": "omni_krux-1"}


def test_optional_secret_cleared(hub):
    added = _add(
        hub,
        kind="webhook",
        name="W",
        secrets={"url": "https://hooks.example.com/a", "bearer_token": "tok"},
    ).json()
    assert added["secret_set"] == {"url": True, "bearer_token": True}
    cleared = hub.patch(f"/api/hub/channels/{added['id']}", json={"secrets": {"bearer_token": ""}})
    assert cleared.json()["secret_set"] == {"url": True, "bearer_token": False}


def test_default_moves_back_on_remove(hub):
    channel = _add(hub, kind="slack", name="Ops", secrets={"webhook_url": SLACK}).json()
    assert hub.post(f"/api/hub/channels/{channel['id']}/default").json() == {
        "default_id": channel["id"]
    }
    assert hub.get("/api/hub/channels").json()["default_id"] == channel["id"]
    assert hub.delete(f"/api/hub/channels/{channel['id']}").status_code == 204
    listed = hub.get("/api/hub/channels").json()
    assert listed["default_id"] == "ch_omnikrux"
    assert [c["is_default"] for c in listed["channels"]] == [True]


def test_changes_audited(hub):
    channel = _add(hub, kind="slack", name="Ops", secrets={"webhook_url": SLACK}).json()
    hub.delete(f"/api/hub/channels/{channel['id']}")
    records = hub.get("/api/audit").json()["records"]
    actions = {r["action"]: r for r in records}
    assert {"channel_add", "channel_remove"} <= set(actions)
    assert actions["channel_add"]["details"] == {"kind": "slack"}


def test_unsaved_test(hub):
    hub.outside.on("POST", SLACK, lambda r: httpx.Response(404, text="no_service"))
    answer = hub.post(
        "/api/hub/channels/test",
        json={"kind": "slack", "name": "Ops", "secrets": {"webhook_url": SLACK}},
    )
    assert answer.json() == {"ok": False, "message": "The receiver answered 404."}
    assert hub.get("/api/hub/channels").json()["channels"][1:] == []


def test_metadata_addresses_are_refused(hub, monkeypatch):
    for body in (
        {"kind": "webhook", "secrets": {"url": "https://169.254.169.254/latest/meta-data/"}},
        {"kind": "teams", "secrets": {"webhook_url": "https://169.254.169.254/x"}},
        {"kind": "ntfy", "settings": {"server": "https://[fe80::1]", "topic": "t"}},
        {"kind": "webhook", "secrets": {"url": "https://[::ffff:169.254.169.254]/"}},
    ):
        answer = _add(hub, name="X", **body)
        assert answer.status_code == 422, body
        assert "metadata" in answer.json()["detail"]["message"]

    async def metadata(host):
        return ["169.254.169.254"]

    monkeypatch.setattr("omnikrux.blocked_hosts._addresses", metadata)  # a name that points there
    answer = hub.post(
        "/api/hub/channels/test",
        json={"kind": "webhook", "name": "W", "secrets": {"url": "https://rebind.example/h"}},
    )
    assert answer.json()["ok"] is False and "metadata" in answer.json()["message"]


@pytest.mark.parametrize(
    ("kind", "body", "moved", "kept"),
    [
        (
            "webhook",
            {"secrets": {"url": "https://hooks.example.com/a", "bearer_token": "tok"}},
            {"secrets": {"url": "https://other.example.net/a"}},
            {"secrets": {"url": "https://hooks.example.com/b"}},
        ),
        (
            "ntfy",
            {"settings": {"server": "https://ntfy.sh", "topic": "a"}, "secrets": {"token": "tok"}},
            {"settings": {"server": "https://ntfy.example.net"}},
            {"settings": {"topic": "b"}},
        ),
    ],
)
def test_a_saved_token_does_not_follow_a_new_address(hub, kind, body, moved, kept):
    added = _add(hub, kind=kind, name="N", **body).json()
    url = f"/api/hub/channels/{added['id']}"
    refused = hub.patch(url, json=moved)
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "secret_needed"
    assert hub.patch(url, json=kept).status_code == 200
    token = "bearer_token" if kind == "webhook" else "token"
    again = moved | {"secrets": moved.get("secrets", {}) | {token: "tok"}}
    assert hub.patch(url, json=again).status_code == 200
