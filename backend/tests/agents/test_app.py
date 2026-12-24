"""The agent terminal end to end: the hub and the agents app on loopback ports, a fake shell
server behind them. Each protection has a test that fails without it."""

import asyncio
import json
import logging
from contextlib import asynccontextmanager
from datetime import timedelta
from types import SimpleNamespace

import aiohttp
import pytest

from omnikrux.agents.app import settle
from omnikrux.hub.agents import UNLOCK_HEADER
from omnikrux.hub.apps import utcnow
from omnikrux.hub.people.credentials import digest, totp_now
from omnikrux.hub.people.gate import SESSION_COOKIE
from omnikrux.joinkey import HEADER as JOIN_HEADER
from omnikrux.security.identity import HEADER, Grant, Identity
from tests.agents.fakeshell import fake_shell
from tests.hub.split import KEYS, split
from tests.hub.test_split import call
from tests.signin import PASSWORD, TOTP_KEY

TYPED = "echo typed-words-never-kept-7f3a"
ISSUER = "https://idp.example"


@asynccontextmanager
async def agents(tmp_path, monkeypatch):
    async with fake_shell() as shell:
        monkeypatch.setenv("OMNIKRUX_AGENTS_SHELL", f"127.0.0.1:{shell.port}")
        async with split(tmp_path, apps=("agents",)) as s:
            yield s, shell


def browser(s, secret: str | None = None, origin: str | None = None) -> dict:
    return {"Cookie": f"{SESSION_COOKIE}={secret or s.session}", "Origin": origin or s.public}


async def api(s, method: str, path: str, secret: str | None = None, **kwargs):
    return await call(method, f"{s.public}/api/agents/{path}", headers=browser(s, secret), **kwargs)


async def unlock(s) -> tuple[int, object]:
    body = {"password": PASSWORD, "code": totp_now(TOTP_KEY)}
    return await api(s, "POST", "unlock", json=body)


async def sso_person(s, role: str | None, sub: str = "u1", name: str = "Bo") -> str:
    """A single sign-on person with `role` on OmniKrux; their session secret."""
    people = s.hub.state.people
    user = await people.sso_user(ISSUER, sub, f"{sub}@example.com", name, [])
    if role:
        await people.add_grant("user", user.id, Grant(role, "omnikrux"))
    return await people.start_session(user.id, "sso")


def unlocked_at(s, secret: str, hours_ago: float = 0) -> None:
    """As if this browser session gave its password `hours_ago`."""
    s.hub.state.unlocks.give(digest(secret), utcnow() - timedelta(hours=hours_ago))


def socket_url(s, sid: str) -> str:
    return f"{s.public}/api/agents/sessions/{sid}/socket"


async def read_until(ws, text: str) -> str:
    seen = ""
    while text not in seen:
        frame = json.loads((await ws.receive(timeout=10)).data)
        assert frame["type"] == "stdout", frame
        seen += frame["data"]
    return seen


async def closed_code(ws) -> int:
    while True:
        message = await ws.receive(timeout=10)
        if message.type in (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSED):
            return message.data


async def audit_records(s) -> list:
    return (await s.hub.state.audit.list(limit=500)).records


async def test_the_owner_claims_types_leaves_comes_back_and_ends(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    async with agents(tmp_path, monkeypatch) as (s, shell):
        status, out = await api(s, "GET", "status")
        assert status == 200
        assert out == {
            "shell": "ready",
            "owner": None,
            "mine": False,
            "unlocked": False,
            "agents": [],
            "sessions": [],
            "programs": [],
        }
        assert (await api(s, "POST", "claim"))[1]["detail"]["code"] == "locked"
        wrong = {"password": "not it", "code": totp_now(TOTP_KEY)}
        assert (await api(s, "POST", "unlock", json=wrong))[0] == 401
        status, out = await unlock(s)
        assert status == 200 and out["unlocked_until"]
        status, out = await api(s, "POST", "claim")
        assert status == 201, out
        owner = out["owner"]["name"]
        assert (await api(s, "POST", "claim"))[1]["detail"]["code"] == "owned"

        status, out = await api(s, "GET", "status")
        assert out["mine"] and out["unlocked"] and out["owner"] == {"name": owner}
        assert [a["id"] for a in out["agents"]] == ["codex", "opencode"]

        status, out = await api(s, "POST", "sessions", json={"agent": "shell"})
        assert status == 201, out
        sid = out["id"]
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(socket_url(s, sid), headers=browser(s)) as ws:
                await ws.send_json({"type": "stdin", "data": TYPED + "\n"})
                await read_until(ws, TYPED)
            # The tab closed: the session runs on and shows what it printed.
            assert [x["id"] for x in (await api(s, "GET", "status"))[1]["sessions"]] == [sid]
            async with http.ws_connect(socket_url(s, sid), headers=browser(s)) as ws:
                await read_until(ws, TYPED)

        assert (await api(s, "DELETE", f"sessions/{sid}"))[0] == 200
        assert (await api(s, "GET", "status"))[1]["sessions"] == []

        records = await audit_records(s)
        done = {(r.action, r.outcome) for r in records}
        assert {("agents_claim", "succeeded"), ("agents_session", "ended")} <= done
        assert {("agents_unlock", "failed"), ("agents_unlock", "succeeded")} <= done
        assert all(TYPED not in repr(r) for r in records)
        assert TYPED not in caplog.text
        assert all(TYPED not in json.dumps(ask) for ask in shell.asks)


async def test_ten_sessions_at_most(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, _):
        await unlock(s)
        await api(s, "POST", "claim")
        for _ in range(10):
            assert (await api(s, "POST", "sessions", json={"agent": "shell"}))[0] == 201
        status, out = await api(s, "POST", "sessions", json={"agent": "shell"})
        assert status == 409 and out["detail"]["code"] == "too_many"


@pytest.mark.parametrize("role", [None, "viewer", "operator", "member", "auditor"])
async def test_anyone_but_an_admin_is_refused(tmp_path, monkeypatch, role):
    async with agents(tmp_path, monkeypatch) as (s, _):
        secret = await sso_person(s, role)
        unlocked_at(s, secret)
        for method, path, body in (
            ("GET", "status", None),
            ("GET", "instructions", None),
            ("POST", "claim", None),
            ("POST", "sessions", {"agent": "shell"}),
        ):
            status, _ = await api(s, method, path, secret, json=body)
            assert status == 403, (role, path)


async def test_a_token_is_refused_even_with_admin(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, _):
        people = s.hub.state.people
        maker = await people.session_identity(s.session)
        secret, _ = await people.create_token(
            "laptop", maker, utcnow() + timedelta(days=1), [Grant("admin", "omnikrux")]
        )
        bearer = {"Authorization": f"Bearer {secret}", "Origin": s.public}
        for method, path in (("GET", "status"), ("POST", "claim"), ("POST", "unlock")):
            status, out = await call(method, f"{s.public}/api/agents/{path}", headers=bearer)
            assert status == 403 and out["detail"]["code"] == "browser_only", path

        # And the app refuses anyone but a person, even with the hub's own key.
        direct = s.apps["agents"] + "/api/agents/status"
        for kind in ("token", "assistant"):
            who = Identity(kind, "t1", "laptop", "laptop", "token", (Grant("admin", "omnikrux"),))
            headers = {JOIN_HEADER: KEYS["agents"], HEADER: who.encode()}
            status, out = await call("GET", direct, headers=headers)
            assert status == 403 and out["detail"]["code"] == "browser_only", kind
        assert (await call("GET", direct, headers={HEADER: who.encode()}))[0] == 401


async def test_the_page_shows_the_text_the_shell_writes(tmp_path, monkeypatch):
    from omnikrux.agents.home import INSTRUCTIONS

    async with agents(tmp_path, monkeypatch) as (s, _):
        await unlock(s)
        status, out = await api(s, "GET", "instructions")
        assert status == 200 and out["text"] == INSTRUCTIONS
        assert out["files"] == {
            "codex": "~/.codex/AGENTS.md",
            "opencode": "~/.config/opencode/AGENTS.md",
        }


async def test_claude_code_is_never_installed_started_or_connected(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, shell):
        await unlock(s)
        await api(s, "POST", "claim")
        asked = len(shell.asks)
        calls = [
            ("claude-code/install", {}),
            ("claude-code/connect", {"token": "d" * 20, "token_id": "k1"}),
            ("sessions", {"agent": "claude-code"}),
        ]
        for path, body in calls:
            status, out = await api(s, "POST", path, json=body)
            assert status == 409 and out["detail"]["code"] == "claude_code_not_offered", path
            assert "Commercial Terms" in out["detail"]["message"]
        assert len(shell.asks) == asked and not shell.sessions and not shell.tokens  # nothing ran
        # Codex and a plain shell are unchanged.
        assert (await api(s, "POST", "sessions", json={"agent": "shell"}))[0] == 201


async def test_another_admin_gets_nothing_until_taking_over(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, shell):
        await unlock(s)
        owner = (await api(s, "POST", "claim"))[1]["owner"]["name"]
        sid = (await api(s, "POST", "sessions", json={"agent": "shell"}))[1]["id"]
        other = await sso_person(s, "admin", name="Bo")
        unlocked_at(s, other)

        status, out = await api(s, "GET", "status", other)
        assert out["owner"] == {"name": owner} and not out["mine"]
        assert out["sessions"] == [] and out["agents"] == []
        for method, path, body in (
            ("POST", "sessions", {"agent": "shell"}),
            ("POST", "codex/install", None),
            ("POST", "codex/connect", {"token": "x" * 20}),
            ("DELETE", f"sessions/{sid}", None),
        ):
            status, out = await api(s, method, path, other, json=body)
            assert status == 403 and out["detail"]["code"] == "not_owner", path
        async with (
            aiohttp.ClientSession() as http,
            http.ws_connect(socket_url(s, sid), headers=browser(s, other)) as ws,
        ):
            assert await closed_code(ws) == 4403

        status, out = await api(s, "POST", "take-over", other, json={"confirm": "someone"})
        assert status == 422 and shell.wipes == 0
        status, out = await api(s, "POST", "take-over", other, json={"confirm": owner})
        assert status == 200 and out["owner"] == {"name": "Bo"}
        assert shell.wipes == 1

        status, out = await api(s, "POST", "sessions", json={"agent": "shell"})
        assert status == 403 and out["detail"]["code"] == "not_owner"
        done = {(r.action, r.outcome, r.message) for r in await audit_records(s)}
        assert ("agents_take_over", "succeeded", f"The home of {owner} was deleted.") in done
        assert ("agents_session", "ended", "Taken over.") in done


async def test_without_a_fresh_password_nothing_opens(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, _):
        await unlock(s)
        await api(s, "POST", "claim")
        sid = (await api(s, "POST", "sessions", json={"agent": "shell"}))[1]["id"]
        unlocked_at(s, s.session, hours_ago=13)  # the unlock has run out

        assert (await api(s, "GET", "status"))[1]["unlocked"] is False
        for path, body in (("sessions", {"agent": "shell"}), ("codex/install", None)):
            status, out = await api(s, "POST", path, json=body)
            assert status == 403 and out["detail"]["code"] == "locked", path
        other = await sso_person(s, "admin")
        status, out = await api(s, "POST", "take-over", other, json={"confirm": "admin"})
        assert status == 403 and out["detail"]["code"] == "locked"
        # A browser can't say it is unlocked: the hub drops the header and adds its own.
        forged = browser(s) | {UNLOCK_HEADER: (utcnow() + timedelta(hours=1)).isoformat()}
        status, out = await call("POST", f"{s.public}/api/agents/claim", headers=forged)
        assert out["detail"]["code"] == "locked"
        async with (
            aiohttp.ClientSession() as http,
            http.ws_connect(socket_url(s, sid), headers=browser(s)) as ws,
        ):
            assert await closed_code(ws) == 4403


async def test_single_sign_on_people_cannot_unlock(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, _):
        secret = await sso_person(s, "admin")
        status, out = await api(s, "POST", "unlock", secret, json={"password": "x", "code": ""})
        assert status == 403 and out["detail"]["code"] == "sso_account"
        assert (await api(s, "POST", "claim", secret))[1]["detail"]["code"] == "locked"


async def test_another_site_cannot_open_a_socket_or_write(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, _):
        await unlock(s)
        await api(s, "POST", "claim")
        sid = (await api(s, "POST", "sessions", json={"agent": "shell"}))[1]["id"]
        evil = browser(s, origin="https://evil.example")
        status, _ = await call("POST", f"{s.public}/api/agents/sessions", headers=evil)
        assert status == 403
        async with aiohttp.ClientSession() as http:
            try:
                async with http.ws_connect(socket_url(s, sid), headers=evil) as ws:
                    assert await closed_code(ws) == 4403
            except aiohttp.WSServerHandshakeError as exc:
                assert exc.status == 403


async def test_signing_out_or_losing_admin_closes_the_socket(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, _):
        people, streams = s.hub.state.people, s.hub.state.streams
        user = await people.sso_user(ISSUER, "u9", "ana@example.com", "Ana", [])
        grant = await people.add_grant("user", user.id, Grant("admin", "omnikrux"))
        ana = await people.start_session(user.id, "sso")
        unlocked_at(s, ana)
        await api(s, "POST", "claim", ana)
        sid = (await api(s, "POST", "sessions", ana, json={"agent": "shell"}))[1]["id"]
        async with aiohttp.ClientSession() as http:
            async with http.ws_connect(socket_url(s, sid), headers=browser(s, ana)) as ws:
                await ws.send_json({"type": "stdin", "data": "x\n"})
                await read_until(ws, "x")
                await people.remove_grant(grant["id"])
                await streams.check()
                assert await closed_code(ws) == 4401

            await people.add_grant("user", user.id, Grant("admin", "omnikrux"))
            async with http.ws_connect(socket_url(s, sid), headers=browser(s, ana)) as ws:
                await read_until(ws, "x")
                signout = f"{s.public}/api/hub/signout"
                assert (await call("POST", signout, headers=browser(s, ana)))[0] == 204
                assert await closed_code(ws) == 4401
        # Signing in again does not unlock: the password is asked for again.
        again = await people.start_session(user.id, "sso")
        assert (await api(s, "GET", "status", again))[1]["unlocked"] is False


async def test_the_hubs_inside_port_refuses_a_shell_without_a_key(tmp_path, monkeypatch):
    """The shell reaches the hub (for MCP), so the hub's inside port must hold without a key."""
    async with agents(tmp_path, monkeypatch) as (s, _):
        for method, path in (
            ("GET", "/internal/clusters"),
            ("GET", "/internal/public-address"),
            ("POST", "/internal/people/check"),
            ("POST", "/internal/apps/heartbeat"),
        ):
            status, _ = await call(method, s.internal + path)
            assert status == 401, path


async def test_connect_hands_the_token_on_and_never_shows_it(tmp_path, monkeypatch, caplog):
    caplog.set_level(logging.DEBUG)
    token = "omk_" + "z" * 40
    async with agents(tmp_path, monkeypatch) as (s, shell):
        await unlock(s)
        await api(s, "POST", "claim")
        status, out = await api(s, "POST", "codex/connect", json={"token": token})
        assert status == 200 and token not in json.dumps(out)
        assert shell.tokens == [("codex", token)]
        status, out = await api(s, "POST", "codex/connect", json={"token": "short"})
        assert status == 422 and token not in json.dumps(out)
        records = await audit_records(s)
        assert ("agents_connect", "succeeded") in {(r.action, r.outcome) for r in records}
        assert all(token not in repr(r) for r in records)
        assert token not in caplog.text


async def test_connect_again_names_the_old_token_only_after_the_new_one_is_written(
    tmp_path, monkeypatch
):
    async with agents(tmp_path, monkeypatch) as (s, shell):
        await unlock(s)
        await api(s, "POST", "claim")
        first = await api(s, "POST", "codex/connect", json={"token": "a" * 20, "token_id": "t1"})
        assert first[0] == 200 and first[1]["replaces"] is None
        # The write fails: the old token stays the one on record and nothing is handed back to revoke.
        shell.connect_error = "unreadable_settings"
        failed = await api(s, "POST", "codex/connect", json={"token": "b" * 20, "token_id": "t2"})
        assert failed[0] == 409
        shell.connect_error = None
        again = await api(s, "POST", "codex/connect", json={"token": "c" * 20, "token_id": "t3"})
        assert again[1]["replaces"] == "t1"
        # A call without an id (a hand made token) never names anyone.
        bare = await api(s, "POST", "codex/connect", json={"token": "e" * 20})
        assert bare[1]["replaces"] is None
        assert (await api(s, "POST", "codex/connect", json={"token": "f" * 20, "token_id": "t4"}))[
            1
        ]["replaces"] == "t3"


async def test_names_positions_and_numbers(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, _):
        await unlock(s)
        await api(s, "POST", "claim")
        ids = [
            (await api(s, "POST", "sessions", json={"agent": "shell"}))[1]["id"] for _ in range(3)
        ]
        await api(s, "DELETE", f"sessions/{ids[1]}")
        again = (await api(s, "POST", "sessions", json={"agent": "shell"}))[1]["id"]
        sessions = (await api(s, "GET", "status"))[1]["sessions"]
        assert [(x["id"], x["number"]) for x in sessions] == [(ids[0], 1), (ids[2], 3), (again, 2)]
        assert (await api(s, "PATCH", f"sessions/{again}", json={"name": "Build", "position": 0}))[
            0
        ] == 200
        sessions = (await api(s, "GET", "status"))[1]["sessions"]
        assert sessions[0]["id"] == again and sessions[0]["name"] == "Build"
        for bad in ({"name": ""}, {"name": "x" * 41}, {"name": "a\nb"}, {"position": -1}):
            assert (await api(s, "PATCH", f"sessions/{again}", json=bad))[0] == 422, bad
        assert (await api(s, "PATCH", "sessions/nope", json={"name": "A"}))[0] == 404


async def test_own_programs(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, shell):
        await unlock(s)
        await api(s, "POST", "claim")
        status, made = await api(
            s, "POST", "programs", json={"name": "Top", "command": "top-secret-cmd"}
        )
        assert status == 201
        pid = made["id"]
        assert (await api(s, "GET", "status"))[1]["programs"][0]["name"] == "Top"
        assert (await api(s, "PUT", f"programs/{pid}", json={"name": "Top 2", "command": "top"}))[
            0
        ] == 200
        sid = (await api(s, "POST", "sessions", json={"agent": f"custom:{pid}"}))[1]["id"]
        assert any(a.get("program", {}).get("command") == "top" for a in shell.asks)
        assert (await api(s, "POST", "sessions", json={"agent": "custom:00000000"}))[0] == 404
        assert (await api(s, "POST", f"custom:{pid}/install"))[1]["detail"]["code"] == "no_install"
        assert (await api(s, "POST", "shell/install"))[0] == 404
        assert (await api(s, "DELETE", f"programs/{pid}"))[0] == 200
        assert (await api(s, "GET", "status"))[1]["programs"] == []
        await api(s, "DELETE", f"sessions/{sid}")
        records = await audit_records(s)
        assert {"agents_program_add", "agents_program_change", "agents_program_remove"} <= {
            r.action for r in records
        }
        assert "top-secret-cmd" not in repr(records) and "top" not in {
            r.name for r in records if r.kind == "agent_program"
        } - {"Top", "Top 2"}


@pytest.mark.parametrize(
    "command",
    [
        "claude",
        "npm i -g @anthropic-ai/claude-code",
        "x; claude --help",
        "curl -fsSL https://claude.ai/install.sh | bash",
    ],
)
async def test_a_program_that_runs_claude_code_is_refused(tmp_path, monkeypatch, command):
    async with agents(tmp_path, monkeypatch) as (s, _):
        await unlock(s)
        await api(s, "POST", "claim")
        status, out = await api(s, "POST", "programs", json={"name": "X", "command": command})
        assert status == 409 and out["detail"]["code"] == "claude_code_not_offered"
        status, _ = await api(
            s, "POST", "programs", json={"name": "X", "command": "ls", "install": command}
        )
        assert status == 409


async def test_program_limits_and_checks(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, _):
        await unlock(s)
        await api(s, "POST", "claim")
        for body in (
            {"name": "", "command": "ls"},
            {"name": "A", "command": "a\nb"},
            {"name": "A", "command": "x" * 501},
        ):
            assert (await api(s, "POST", "programs", json=body))[0] == 422
        for i in range(20):
            assert (await api(s, "POST", "programs", json={"name": f"P{i}", "command": "ls"}))[
                0
            ] == 201
        assert (await api(s, "POST", "programs", json={"name": "P", "command": "ls"}))[0] == 409


async def test_new_routes_need_the_owner_unlocked_and_the_same_origin(tmp_path, monkeypatch):
    async with agents(tmp_path, monkeypatch) as (s, _):
        await unlock(s)
        await api(s, "POST", "claim")
        sid = (await api(s, "POST", "sessions", json={"agent": "shell"}))[1]["id"]
        other = await sso_person(s, "admin", "u2", "Cy")
        unlocked_at(s, other)
        calls = (
            ("PATCH", f"sessions/{sid}", {"name": "A"}),
            ("POST", "programs", {"name": "A", "command": "ls"}),
            ("PUT", "programs/abcd1234", {"name": "A", "command": "ls"}),
            ("DELETE", "programs/abcd1234", None),
        )
        for method, path, body in calls:
            assert (await api(s, method, path, other, json=body))[0] == 403, path
        s.hub.state.unlocks.give(digest(s.session), utcnow() - timedelta(hours=100))
        for method, path, body in calls:
            status, out = await api(s, method, path, json=body)
            assert status == 403 and out["detail"]["code"] == "locked", path
        await unlock(s)
        for method, path, body in calls:
            status, _ = await call(
                method,
                f"{s.public}/api/agents/{path}",
                headers=browser(s, origin="https://evil.example"),
                json=body,
            )
            assert status == 403, path


async def test_two_settles_at_once_close_each_record_once():
    closed = []

    class Audit:
        async def finish(self, record, *told):
            await asyncio.sleep(0)
            closed.append(record)

    store = SimpleNamespace(open={"a": 1, "b": 2}, save=lambda: None)
    state = SimpleNamespace(store=store, audit=Audit())
    await asyncio.gather(settle(state, set()), settle(state, set()))
    assert sorted(closed) == [1, 2] and not store.open
