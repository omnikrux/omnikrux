"""The real shell server with a real terminal: Linux and macOS only (Windows has no pty)."""

import asyncio
import shutil
import sys
import time

import pytest

from omnikrux.agents.shell import Shell, ShellRefused
from omnikrux.exec.session import STATUS, STDOUT

pytestmark = pytest.mark.skipif(
    sys.platform == "win32" or shutil.which("bash") is None, reason="needs a pty and bash"
)


async def until(channel, text: bytes) -> bytes:
    seen = b""
    async with asyncio.timeout(10):
        while text not in seen:
            kind, data = await channel.read()
            assert kind == STDOUT
            seen += data
    return seen


async def test_a_session_runs_on_between_viewers_and_ten_at_most(monkeypatch, tmp_path):
    from omnikrux.agents import server

    monkeypatch.setattr(server, "HOME", tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    state = server.Server()
    listening = await asyncio.start_server(state.handle, "127.0.0.1", 0)
    shell = Shell("127.0.0.1", listening.sockets[0].getsockname()[1])
    try:
        sid = (await shell.call("start", agent="shell", install=False))["id"]
        channel = await shell.attach(sid)
        await channel.send_stdin(b"echo hel''lo\n")
        await until(channel, b"hello")
        await channel.close()

        again = await shell.attach(sid)
        await until(again, b"hello")  # what it printed while nobody watched
        assert [s["id"] for s in (await shell.call("status"))["sessions"]] == [sid]
        for _ in range(9):
            await shell.call("start", agent="shell", install=False)
        with pytest.raises(ShellRefused, match="too_many"):
            await shell.call("start", agent="shell", install=False)

        await shell.call("end", id=sid)
        async with asyncio.timeout(10):
            while (await again.read())[0] != STATUS:
                pass
            while sid in state.sessions:
                await asyncio.sleep(0.02)
        with pytest.raises(ShellRefused, match="not_found"):
            await shell.attach(sid)
    finally:
        for session in list(state.sessions.values()):
            await session.end()
        listening.close()


async def test_names_numbers_order_and_a_program_of_your_own(monkeypatch, tmp_path):
    from omnikrux.agents import server

    monkeypatch.setattr(server, "HOME", tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    state = server.Server()
    listening = await asyncio.start_server(state.handle, "127.0.0.1", 0)
    shell = Shell("127.0.0.1", listening.sockets[0].getsockname()[1])
    try:
        ids = [(await shell.call("start", agent="shell", install=False))["id"] for _ in range(3)]
        await shell.call("end", id=ids[1])
        again = (await shell.call("start", agent="shell", install=False))["id"]
        sessions = (await shell.call("status"))["sessions"]
        assert [(s["id"], s["number"]) for s in sessions] == [(ids[0], 1), (ids[2], 3), (again, 2)]
        await shell.call("patch", id=again, name="Build", position=0)
        first = (await shell.call("status"))["sessions"][0]
        assert (first["id"], first["name"]) == (again, "Build")
        for bad in ({"name": ""}, {"name": "x" * 41}, {"position": -1}):
            with pytest.raises(ShellRefused):
                await shell.call("patch", id=again, **bad)
        custom = {"command": "echo own-prog-ok", "install": None}
        sid = (await shell.call("start", agent="custom:ab12cd34", install=False, program=custom))[
            "id"
        ]
        await until(await shell.attach(sid), b"own-prog-ok")
    finally:
        for session in list(state.sessions.values()):
            await session.end()
        listening.close()


async def test_a_program_that_ended_keeps_its_output_for_a_late_viewer(monkeypatch, tmp_path):
    from omnikrux.agents import server

    monkeypatch.setattr(server, "HOME", tmp_path)
    monkeypatch.setenv("HOME", str(tmp_path))
    state = server.Server()
    listening = await asyncio.start_server(state.handle, "127.0.0.1", 0)
    shell = Shell("127.0.0.1", listening.sockets[0].getsockname()[1])
    typo = {"command": "lss-not-a-command", "install": None}
    try:
        sid = (await shell.call("start", agent="custom:ab12cd34", install=False, program=typo))[
            "id"
        ]
        async with asyncio.timeout(10):
            while not (await shell.call("status"))["sessions"][0]["ended"]:
                await asyncio.sleep(0.05)
        late = await shell.attach(sid)  # nobody was watching when it failed
        await until(late, b"not found")
        assert (await late.read())[0] == STATUS

        # Moving counts running tabs only: an ended one in front does not swallow the move.
        one = (await shell.call("start", agent="shell", install=False))["id"]
        two = (await shell.call("start", agent="shell", install=False))["id"]
        await shell.call("patch", id=two, position=0)
        order = [s["id"] for s in (await shell.call("status"))["sessions"]]
        assert order[:2] == [two, one] and order[2] == sid
        await shell.call("end", id=one)
        await shell.call("end", id=two)

        # Ended ones do not count toward the ten running, and only the newest ten are kept.
        for _ in range(3):
            for _ in range(5):
                await shell.call("start", agent="custom:ab12cd34", install=False, program=typo)
            async with asyncio.timeout(15):
                while not all(s.done.is_set() for s in state.sessions.values()):
                    await asyncio.sleep(0.05)
        await asyncio.sleep(0.1)
        assert sid not in state.sessions
        live = await shell.call("start", agent="shell", install=False)
        assert live["id"]

        # Closing the tab removes an ended one.
        gone = next(i for i, s in state.sessions.items() if s.done.is_set())
        await shell.call("end", id=gone)
        assert gone not in state.sessions
    finally:
        for session in list(state.sessions.values()):
            await session.end()
        listening.close()


async def test_a_viewer_dropped_for_being_slow_still_counts_as_watching_until_now():
    from omnikrux.agents import server

    session = server.Session("shell", ["true"])
    session.left_at = 0.0
    slow: asyncio.Queue = asyncio.Queue(maxsize=1)
    slow.put_nowait(b"old")
    session.viewers.add(slow)
    before = time.monotonic()
    session._push(b"new")
    assert not session.viewers and session.left_at >= before
