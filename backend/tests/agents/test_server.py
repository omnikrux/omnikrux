"""The real shell server with a real terminal: Linux and macOS only (Windows has no pty)."""

import asyncio
import shutil
import sys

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


async def test_a_session_runs_on_between_viewers_and_three_at_most(monkeypatch, tmp_path):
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
        for _ in range(2):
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
