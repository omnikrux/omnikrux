"""Delivery for apps (contract section 3): the bell always, the channels in parallel, once."""

import asyncio
import json
from datetime import UTC, datetime
from email.header import decode_header

import httpx
import pytest

from omnikrux.hub.notify import senders
from omnikrux.hub.notify.senders import _header
from tests.monitoring.fake_receivers import serve_fake_smtp

SLACK = "https://hooks.slack.com/services/T000/B000/secret"
TEAMS = "https://example.webhook.office.com/webhookb2/secret"
HOOK = "https://hooks.example.com/omnikrux"
WHEN = "2026-12-03T22:00:00Z"


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, text="ok")


def _channel(hub, **body) -> str:
    answer = hub.post("/api/hub/channels", json=body)
    assert answer.status_code == 201, answer.text
    return answer.json()["id"]


def _notify(hub, **body):
    payload = {"app": "calendar", "title": "Dentist", "when": WHEN, "link": "/#/calendar/42"}
    answer = hub.internal("POST", "/internal/notify", app="calendar", json=payload | body)
    assert answer.status_code == 200, answer.text
    return answer.json()


def _bell(hub) -> list[dict]:
    return hub.get("/api/hub/notices").json()["notices"]


def test_default_goes_to_bell(hub):
    result = _notify(hub)
    assert result["results"] == [
        {"channel_id": "ch_omnikrux", "kind": "omnikrux", "ok": True, "message": None}
    ]
    (notice,) = _bell(hub)
    assert notice["id"] == result["notice_id"]
    assert (notice["app"], notice["title"], notice["when"], notice["link"]) == (
        "calendar",
        "Dentist",
        WHEN,
        "/#/calendar/42",
    )
    assert notice["read"] is False
    assert hub.outside.calls == []


def test_bell_only_stores_the_notice_and_calls_no_channel(hub):
    cid = _channel(hub, kind="slack", name="S", secrets={"webhook_url": SLACK})
    assert hub.post(f"/api/hub/channels/{cid}/default").status_code in (200, 204)
    result = _notify(hub, bell_only=True)
    assert result["results"] == []
    (notice,) = _bell(hub)
    assert notice["id"] == result["notice_id"]
    assert hub.outside.calls == []


def test_payload_per_kind(hub):
    hub.put("/api/hub/address", json={"address": "https://omni.example.com"})
    ids = [
        _channel(hub, kind="slack", name="S", secrets={"webhook_url": SLACK}),
        _channel(hub, kind="teams", name="T", secrets={"webhook_url": TEAMS}),
        _channel(hub, kind="webhook", name="W", secrets={"url": HOOK, "bearer_token": "tok"}),
        _channel(hub, kind="ntfy", name="N", settings={"topic": "omni"}, secrets={"token": "nt"}),
    ]
    for url in (SLACK, TEAMS, HOOK, "https://ntfy.sh/omni"):
        hub.outside.on("POST", url, _ok)
    result = _notify(hub, channels=ids, level="warning")
    assert [r["ok"] for r in result["results"]] == [True] * 4
    link = "https://omni.example.com/#/calendar/42"

    (slack,) = hub.outside.to(SLACK)
    body = json.loads(slack.content)
    assert body["text"] == "Dentist, Thu 3 Dec, 22:00 UTC"
    assert body["blocks"][1]["elements"][0]["url"] == link

    (teams,) = hub.outside.to(TEAMS)
    card = json.loads(teams.content)["attachments"][0]["content"]
    assert card["type"] == "AdaptiveCard" and card["actions"][0]["url"] == link

    (hook,) = hub.outside.to(HOOK)
    assert hook.headers["authorization"] == "Bearer tok"
    sent = json.loads(hook.content)
    assert {k: sent[k] for k in ("app", "title", "when", "link", "level", "late")} == {
        "app": "calendar",
        "title": "Dentist",
        "when": WHEN,
        "link": link,
        "level": "warning",
        "late": False,
    }

    (ntfy,) = hub.outside.to("https://ntfy.sh/omni")
    assert ntfy.headers["title"] == "Dentist" and ntfy.headers["click"] == link
    assert ntfy.headers["priority"] == "high" and ntfy.headers["authorization"] == "Bearer nt"
    assert ntfy.content == b"Thu 3 Dec, 22:00 UTC"

    sends = [r for r in hub.get("/api/audit").json()["records"] if r["action"] == "notify_send"]
    assert len(sends) == 4 and {r["actor"] for r in sends} == {"calendar"}
    assert "secret" not in json.dumps(sends)


def test_critical_level_reaches_the_bell_and_ntfy_as_urgent(hub):
    nid = _channel(hub, kind="ntfy", name="N", settings={"topic": "omni"})
    hub.outside.on("POST", "https://ntfy.sh/omni", _ok)
    _notify(hub, channels=[nid, "ch_omnikrux"], level="critical")
    (ntfy,) = hub.outside.to("https://ntfy.sh/omni")
    assert ntfy.headers["priority"] == "high"
    assert _bell(hub)[0]["level"] == "critical"


def test_non_ascii_ntfy_title(hub):
    nid = _channel(hub, kind="ntfy", name="N", settings={"topic": "omni"})
    hub.outside.on("POST", "https://ntfy.sh/omni", _ok)
    _notify(hub, channels=[nid], title="Întâlnire")
    (ntfy,) = hub.outside.to("https://ntfy.sh/omni")
    assert ntfy.headers["title"].startswith("=?utf-8?")


def test_failed_delivery_visible(hub):
    cid = _channel(hub, kind="slack", name="Ops", secrets={"webhook_url": SLACK})
    hub.outside.on("POST", SLACK, lambda r: httpx.Response(500, text=SLACK))
    (result,) = _notify(hub, channels=[cid])["results"]
    assert result == {
        "channel_id": cid,
        "kind": "slack",
        "ok": False,
        "message": "The receiver answered 500.",
    }
    warning, _ = _bell(hub)
    assert warning["level"] == "warning" and warning["link"] == "/#/settings/channels"
    assert warning["title"] == "Slack channel Ops could not deliver: The receiver answered 500."
    (channel,) = [c for c in hub.get("/api/hub/channels").json()["channels"] if c["id"] == cid]
    assert channel["last_ok"] is False and channel["last_sent_at"]
    assert "hooks.slack.com" not in json.dumps([_bell(hub), hub.get("/api/audit").json()])


def test_slow_channel_times_out(hub, monkeypatch):
    monkeypatch.setattr(senders, "SEND_SECONDS", 0.2)
    slow = _channel(hub, kind="webhook", name="Slow", secrets={"url": HOOK})
    quick = _channel(hub, kind="slack", name="Quick", secrets={"webhook_url": SLACK})

    async def stall(request):
        await asyncio.sleep(5)
        return httpx.Response(200)

    hub.outside.on("POST", HOOK, stall)
    hub.outside.on("POST", SLACK, _ok)
    results = _notify(hub, channels=[slow, quick, slow])["results"]  # named twice: sent once
    assert [(r["channel_id"], r["ok"], r["message"]) for r in results] == [
        (slow, False, "Timed out"),
        (quick, True, None),
    ]


def test_late_and_removed(hub):
    result = _notify(hub, late=True, channels=["ch_gone00000000"])
    assert result["results"] == [
        {
            "channel_id": "ch_gone00000000",
            "kind": None,
            "ok": False,
            "message": "Channel was removed",
        }
    ]
    assert _bell(hub)[0]["title"] == "Dentist (late)"


def test_notify_checked(hub):
    for bad in ({"link": "https://evil.example.com"}, {"title": ""}, {"level": "loud"}):
        payload = {"app": "calendar", "title": "x"} | bad
        assert hub.internal("POST", "/internal/notify", json=payload).status_code == 422
    assert hub.internal(
        "POST", "/internal/notify", json={"app": "calendar", "title": "x"}, key=None
    ).status_code in (401, 403)


def test_internal_channels(hub):
    cid = _channel(hub, kind="slack", name="Ops", secrets={"webhook_url": SLACK})
    hub.post(f"/api/hub/channels/{cid}/default")
    answer = hub.internal("GET", "/internal/channels").json()
    assert answer["default_id"] == cid
    assert {"id": cid, "kind": "slack", "name": "Ops", "is_default": True} in answer["channels"]
    assert "secret" not in json.dumps(answer)


def test_email_channel(hub):
    store = hub.app.state.accounts.store

    with hub.portal.wrap_async_context_manager(serve_fake_smtp()) as smtp:
        server = {
            "username": "user",
            "imap": {"host": "127.0.0.1", "port": 1, "security": "none"},
            "smtp": {"host": "127.0.0.1", "port": smtp.port, "security": "none"},
        }
        account = hub.run(
            store.upsert_password(
                "imap", "ana@example.com", ["mail.send"], "password", server, None
            )
        )
        cid = _channel(
            hub,
            kind="email",
            name="Me",
            settings={"account_id": account.id, "to": "me@example.com"},
        )
        test = hub.post(f"/api/hub/channels/{cid}/test").json()
        assert test["ok"] is True, test
        (mail,) = smtp.messages
        assert mail.recipients == ["me@example.com"]
        assert b"Subject: Test notification from OmniKrux" in mail.data
    assert _bell(hub)[0]["title"] == "Test notification from OmniKrux"


def test_when_text():
    out = senders.Outgoing(
        "x", "t", datetime(2026, 12, 3, 9, 5, tzinfo=UTC), None, "info", False, datetime.now(UTC)
    )
    assert out.when_text == "Thu 3 Dec, 09:05 UTC"


def test_notices_paging(hub):
    notices = hub.app.state.notices
    for n in range(501):
        hub.run(notices.add("calendar", f"n{n}", None, None, "info"))
    page = _bell(hub)
    assert len(page) == 100 and page[0]["title"] == "n500"
    newest = page[0]["id"]
    after = hub.get(f"/api/hub/notices?after={page[3]['id']}").json()["notices"]
    assert [n["id"] for n in after] == [n["id"] for n in page[:3]]
    assert hub.post(f"/api/hub/notices/{newest}/read").status_code == 204
    assert _bell(hub)[0]["read"] is True and _bell(hub)[1]["read"] is False
    assert hub.post("/api/hub/notices/read-all").status_code == 204
    assert not any(n["read"] is False for n in _bell(hub))

    async def count():
        from sqlalchemy import func, select

        from omnikrux.hub.models import NoticeRecord

        async with hub.app.state.sessionmaker() as session:
            return (await session.execute(select(func.count(NoticeRecord.id)))).scalar()

    assert hub.run(count()) == 500  # the 501st pushed the oldest out


def test_one_warning_until_it_works(hub):
    cid = _channel(hub, kind="slack", name="Ops", secrets={"webhook_url": SLACK})
    hub.outside.on("POST", SLACK, lambda r: httpx.Response(500))
    _notify(hub, channels=[cid])
    _notify(hub, channels=[cid])
    warnings = [n for n in _bell(hub) if n["level"] == "warning"]
    assert len(warnings) == 1
    hub.outside.on("POST", SLACK, _ok)
    _notify(hub, channels=[cid])
    hub.outside.on("POST", SLACK, lambda r: httpx.Response(500))
    _notify(hub, channels=[cid])
    assert len([n for n in _bell(hub) if n["level"] == "warning"]) == 2


def test_one_broken_channel_never_fails_the_others(hub, monkeypatch):
    from omnikrux.hub.notify.channels import ChannelStore
    from omnikrux.security.secrets import SecretError

    good = _channel(hub, kind="slack", name="Good", secrets={"webhook_url": SLACK})
    bad = _channel(hub, kind="webhook", name="Bad", secrets={"url": HOOK})
    real_open = ChannelStore._open

    def open_(self, row):
        if row.id == bad:  # a row encrypted with another secret.key
            raise SecretError("cannot decrypt")
        return real_open(self, row)

    monkeypatch.setattr(ChannelStore, "_open", open_)
    hub.outside.on("POST", SLACK, _ok)
    results = _notify(hub, channels=[good, bad])["results"]
    assert [(r["channel_id"], r["ok"]) for r in results] == [(good, True), (bad, False)]
    assert results[1]["message"] == "Something went wrong."
    assert len(hub.outside.to(SLACK)) == 1
    listed = hub.get("/api/hub/channels")
    assert listed.status_code == 200
    assert {c["id"] for c in listed.json()["channels"]} >= {good, bad}


def test_a_title_from_an_invite_is_escaped_for_slack_and_teams(hub):
    ids = [
        _channel(hub, kind="slack", name="S", secrets={"webhook_url": SLACK}),
        _channel(hub, kind="teams", name="T", secrets={"webhook_url": TEAMS}),
    ]
    for url in (SLACK, TEAMS):
        hub.outside.on("POST", url, _ok)
    title = "<!channel> <https://evil|Join> [x](http://e)"
    _notify(hub, channels=ids, title=title)
    (slack,) = hub.outside.to(SLACK)
    assert (
        "<!channel>" not in slack.content.decode() and "&lt;!channel&gt;" in slack.content.decode()
    )
    (teams,) = hub.outside.to(TEAMS)
    block = json.loads(teams.content)["attachments"][0]["content"]["body"][0]["text"]
    assert block == r"\<\!channel\> \<https://evil\|Join\> \[x\]\(http://e\)"


async def test_slow_email_is_not_reported_failed(monkeypatch):
    monkeypatch.setattr(senders, "SEND_SECONDS", 0.05)
    monkeypatch.setattr(senders, "MAIL_SECONDS", 1.0)

    async def slow(*args):
        await asyncio.sleep(0.2)

    monkeypatch.setattr(senders, "_deliver", slow)
    await senders.deliver("email", {}, {}, None, None, None)  # type: ignore[arg-type]
    with pytest.raises(senders.DeliveryFailed):
        await senders.deliver("slack", {}, {}, None, None, None)  # type: ignore[arg-type]


def test_the_notice_cap_is_per_app(hub, monkeypatch):
    from omnikrux.hub.notify import notices as module

    monkeypatch.setattr(module, "KEEP", 3)
    store = hub.app.state.notices

    async def fill():
        await store.add("email", "reconnect", None, None, "warning")
        for i in range(6):
            await store.add("calendar", f"event {i}", None, None, "info")

    hub.run(fill())
    titles = [n["title"] for n in _bell(hub)]
    assert "reconnect" in titles
    assert titles.count("event 5") == 1 and "event 2" not in titles


def test_dismiss_clear_read_and_old_read_ones(hub):
    from datetime import timedelta

    from sqlalchemy import update

    from omnikrux.hub.models import NoticeRecord

    store = hub.app.state.notices
    titles = ["unread", "read", "kept", "read29", "read31", "unread31"]
    ids = {t: hub.run(store.add("calendar", t, None, None, "info")) for t in titles}
    for title in ("read", "read29", "read31"):
        hub.post(f"/api/hub/notices/{ids[title]}/read")

    async def age(title, days):
        async with hub.app.state.sessionmaker() as session:
            await session.execute(
                update(NoticeRecord)
                .where(NoticeRecord.id == ids[title])
                .values(created_at=datetime.now(UTC) - timedelta(days=days))
            )
            await session.commit()

    for title, days in (("read29", 29), ("read31", 31), ("unread31", 31)):
        hub.run(age(title, days))

    def shown():
        return {n["title"] for n in _bell(hub)}

    assert shown() == set(titles) - {"read31"}
    for title in ("unread", "read"):
        assert hub.delete(f"/api/hub/notices/{ids[title]}").status_code == 204
    assert hub.delete(f"/api/hub/notices/{ids['read']}").status_code == 204  # already gone
    assert shown() == {"kept", "read29", "unread31"}
    assert hub.post("/api/hub/notices/clear-read").status_code == 204
    assert shown() == {"kept", "unread31"}
    other = {"origin": "http://evil.example"}
    assert hub.delete(f"/api/hub/notices/{ids['kept']}", headers=other).status_code == 403
    assert hub.post("/api/hub/notices/clear-read", headers=other).status_code == 403


def test_a_removed_newest_id_is_not_given_out_again(hub):
    from sqlalchemy import delete

    from omnikrux.hub.models import NoticeRecord

    store = hub.app.state.notices
    first = hub.run(store.add("calendar", "a", None, None, "info"))
    hub.run(asyncio.sleep(0.005))

    async def remove():
        async with hub.app.state.sessionmaker() as session:
            await session.execute(delete(NoticeRecord).where(NoticeRecord.id == first))
            await session.commit()

    hub.run(remove())
    assert hub.run(store.add("calendar", "b", None, None, "info")) > first


def test_a_long_title_stays_one_header_line():
    title = "Zoë and Jürgen: quarterly planning for the Köln office, " * 3
    header = _header(title)
    assert "\n" not in header
    [(raw, charset)] = decode_header(header)
    assert raw.decode(charset) == title.strip()
    assert _header("Caf\u00e9\nx") == _header("Caf\u00e9 x") and "\n" not in _header("a\nb")


def _tell(hub, app="monitoring", **body):
    payload = {"title": "Incident for Fay Ono (Primary): Disk full", "link": "/#/monitoring/x"}
    return hub.internal("POST", "/internal/notify", app=app, json=payload | body)


def test_on_call_person_is_for_monitoring_alone(hub):
    answer = _tell(hub, app="calendar", on_call_person="p_1")
    assert answer.status_code == 403 and answer.json()["detail"]["code"] == "not_your_app"
    assert _bell(hub) == []
    assert _tell(hub, on_call_person="../x").status_code == 422


def test_on_call_person_is_mailed_at_the_calendar_address_never_shown(hub, monkeypatch):
    store = hub.app.state.accounts.store
    hub.register("calendar")
    asked = []

    async def relay(app, method, path, body, timeout, extra=None, limit=None):
        asked.append((app.id, method, path))
        return 200, {"email": "fay@example.com" if path.endswith("/p_fay") else None}

    monkeypatch.setattr(hub.app.state.directory, "relay", relay)
    with hub.portal.wrap_async_context_manager(serve_fake_smtp()) as smtp:
        server = {
            "username": "user",
            "imap": {"host": "127.0.0.1", "port": 1, "security": "none"},
            "smtp": {"host": "127.0.0.1", "port": smtp.port, "security": "none"},
        }
        account = hub.run(
            store.upsert_password(
                "imap", "ops@example.com", ["mail.send"], "password", server, None
            )
        )
        cid = _channel(
            hub, kind="email", name="Ops", settings={"account_id": account.id, "to": "ops@ex.io"}
        )
        answer = _tell(hub, channels=[cid], on_call_person="p_fay")
        assert answer.status_code == 200, answer.text
        out = answer.json()
        assert out["told"] == "person" and out["results"][0]["ok"] is True, out
        assert "fay@example.com" not in answer.text
        assert asked == [("calendar", "GET", "/internal/hub/oncall-address/p_fay")]
        # nobody in Calendar has an address: the channel's own address gets it
        assert _tell(hub, channels=[cid], on_call_person="p_gus").json()["told"] == "channel"
        assert [m.recipients for m in smtp.messages] == [["fay@example.com"], ["ops@ex.io"]]
        assert b"Disk full" in smtp.messages[0].data
    audit = hub.get("/api/audit?app=hub").text
    assert "fay@example.com" not in audit


def test_on_call_person_on_a_chat_channel_or_without_calendar_posts_to_the_channel(hub):
    hub.outside.on("POST", SLACK, _ok)
    cid = _channel(hub, kind="slack", name="S", secrets={"webhook_url": SLACK})
    out = _tell(hub, channels=[cid], on_call_person="p_fay").json()
    assert out["told"] == "channel" and out["results"][0]["ok"] is True
    # without the field the answer is as before
    assert "told" not in _tell(hub, channels=[cid]).json()


def test_a_reason_quoting_the_address_never_shows_it(hub, monkeypatch):
    hub.register("calendar")

    async def relay(app, method, path, body, timeout, extra=None, limit=None):
        return 200, {"email": "fay@example.com"}

    async def deliver(kind, settings, secret, out, http, lend):
        assert settings["to"] == "fay@example.com"
        raise senders.DeliveryFailed("550 mailbox FAY@Example.com is full")

    monkeypatch.setattr(hub.app.state.directory, "relay", relay)
    monkeypatch.setattr("omnikrux.hub.notify.notifier.deliver", deliver)
    server = {
        "username": "user",
        "imap": {"host": "127.0.0.1", "port": 1, "security": "none"},
        "smtp": {"host": "127.0.0.1", "port": 1, "security": "none"},
    }
    account = hub.run(
        hub.app.state.accounts.store.upsert_password(
            "imap", "ops@example.org", ["mail.send"], "password", server, None
        )
    )
    cid = _channel(
        hub, kind="email", name="Ops", settings={"account_id": account.id, "to": "o@ex.io"}
    )
    answer = _tell(hub, channels=[cid], on_call_person="p_fay")
    assert answer.json()["results"][0]["message"] == "550 mailbox the person's address is full"
    audit = hub.get("/api/audit?app=hub").text
    assert "the person's address" in audit
    for seen in (answer.text, hub.get("/api/hub/channels").text, str(_bell(hub)), audit):
        assert "example.com" not in seen.lower()


TG_TOKEN = "123456:planted-telegram-token-abcdefghijklmnopqrstuv"
MX = "https://matrix.example.com"


def test_discord_mattermost_telegram_matrix_bodies(hub):
    discord = "https://discord.com/api/webhooks/1/secret"
    mm = "https://chat.example.com/hooks/secret"
    ids = [
        _channel(hub, kind="discord", name="D", secrets={"webhook_url": discord}),
        _channel(hub, kind="mattermost", name="M", secrets={"webhook_url": mm}),
        _channel(
            hub, kind="telegram", name="T", settings={"chat_id": "-5"}, secrets={"token": TG_TOKEN}
        ),
        _channel(
            hub,
            kind="matrix",
            name="X",
            settings={"server": MX, "room": "!r:example.com"},
            secrets={"token": "mxtok"},
        ),
    ]
    tg = f"https://api.telegram.org/bot{TG_TOKEN}/sendMessage"
    hub.outside.on("POST", discord, _ok)
    hub.outside.on("POST", mm, _ok)
    hub.outside.on("POST", tg, _ok)
    hub.outside.on("PUT", MX, _ok)
    title = "@everyone " + "x" * 150
    result = _notify(hub, channels=ids, title=title)
    assert [r["ok"] for r in result["results"]] == [True] * 4
    body = json.loads(hub.outside.to(discord)[0].content)
    assert body["allowed_mentions"] == {"parse": []} and body["content"].startswith("\\@everyone")
    mm_text = json.loads(hub.outside.to(mm)[0].content)["text"]
    assert mm_text.startswith("\\@\u200beveryone") and "/#/calendar/42" in mm_text
    sent = json.loads(hub.outside.to(tg)[0].content)
    assert sent["chat_id"] == "-5" and "parse_mode" not in sent
    (put,) = hub.outside.to(MX)
    assert put.method == "PUT" and put.headers["authorization"] == "Bearer mxtok"
    assert "/rooms/%21r%3Aexample.com/send/m.room.message/" in str(put.url)
    assert json.loads(put.content)["msgtype"] == "m.text"
    assert json.loads(put.content)["m.mentions"] == {}


@pytest.mark.parametrize("fault", ["401", "timeout", "connect"])
@pytest.mark.parametrize("kind", ["telegram", "matrix"])
def test_a_failed_send_never_shows_the_token(hub, caplog, kind, fault):
    token = TG_TOKEN if kind == "telegram" else "mxtok-secret-value"
    settings = {"chat_id": "-5"} if kind == "telegram" else {"server": MX, "room": "!r:example.com"}
    cid = _channel(hub, kind=kind, name="N", settings=settings, secrets={"token": token})

    def fail(request):
        if fault == "timeout":
            raise httpx.ReadTimeout(f"slow {request.url}")
        if fault == "connect":
            raise httpx.ConnectError(f"no route {request.url}")
        return httpx.Response(401, text=f"bad {request.url}")

    hub.outside.on("POST", "https://api.telegram.org/", fail)
    hub.outside.on("PUT", MX, fail)
    with caplog.at_level("DEBUG"):
        result = _notify(hub, channels=[cid])["results"][0]
    assert result["ok"] is False
    stored = hub.get("/api/hub/channels").text + json.dumps(hub.get("/api/audit").json())
    for place in (result["message"], caplog.text, stored):
        assert token not in place and "mxtok-secret" not in place


async def test_a_long_title_is_cut_and_the_link_stays():
    out = senders.Outgoing(
        "hub", "x" * 5000, None, "https://o.example/#/a", "info", False, datetime.now(UTC)
    )
    sent: list[dict] = []

    async def take(request):
        sent.append(json.loads(request.content))
        return httpx.Response(200)

    async with httpx.AsyncClient(transport=httpx.MockTransport(take)) as http:
        discord, tg = "https://discord.com/api/webhooks/1/s", {"chat_id": "-1"}
        await senders.deliver("discord", {}, {"webhook_url": discord}, out, http, None)
        await senders.deliver("telegram", tg, {"token": TG_TOKEN}, out, http, None)
    assert len(sent[0]["content"]) == 2000 and sent[0]["content"].endswith("https://o.example/#/a")
    assert len(sent[1]["text"]) == 4096 and sent[1]["text"].endswith("https://o.example/#/a")


def test_a_markdown_title_makes_no_link_or_mention(hub):
    discord = "https://discord.com/api/webhooks/1/secret"
    mm = "https://chat.example.com/hooks/secret"
    ids = [
        _channel(hub, kind="discord", name="D", secrets={"webhook_url": discord}),
        _channel(hub, kind="mattermost", name="M", secrets={"webhook_url": mm}),
    ]
    hub.outside.on("POST", discord, _ok)
    hub.outside.on("POST", mm, _ok)
    link = "/#/calendar/a@b"
    _notify(
        hub,
        channels=ids,
        title="[Reset](https://evil.example) @everyone ![x](https://e.example/p.png)",
        link=link,
    )
    d = json.loads(hub.outside.to(discord)[0].content)
    m = json.loads(hub.outside.to(mm)[0].content)["text"]
    for text in (d["content"], m):
        assert "[Reset](" not in text and "![x](" not in text
        assert text.endswith(link)  # our own link arrives unchanged, even with an @ in it
    assert d["allowed_mentions"] == {"parse": []}
    assert "@everyone" not in m
