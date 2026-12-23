"""A stand-in for the shell server (`omnikrux/agents/server.py`): the same JSON lines, with an
echo for a terminal, so the agents app is tested without a pty (which Windows lacks)."""

import asyncio
import base64
import json
from contextlib import asynccontextmanager
from dataclasses import dataclass, field

LIMIT = 10


@dataclass
class FakeSession:
    id: str
    agent: str
    name: str | None = None
    number: int = 1
    position: int = 0
    output: bytearray = field(default_factory=bytearray)
    viewers: list = field(default_factory=list)
    code: int | None = None
    ended: bool = False


class FakeShell:
    def __init__(self) -> None:
        self.sessions: dict[str, FakeSession] = {}
        self.asks: list[dict] = []
        self.tokens: list[tuple[str, str]] = []
        self.wipes = 0
        self.connect_error: str | None = None
        self.installed: set[str] = set()
        self._next = 0

    async def serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            ask = json.loads(await reader.readline())
            self.asks.append({k: v for k, v in ask.items() if k != "token"})
            if ask.get("op") == "attach":
                await self._attach(ask.get("id"), reader, writer)
                return
            writer.write(json.dumps(self._answer(ask)).encode() + b"\n")
            await writer.drain()
        except (ConnectionError, ValueError):
            pass
        finally:
            writer.close()

    def _answer(self, ask: dict) -> dict:
        op = ask.get("op")
        if op == "status":
            agents = {
                a: {"installed": a in self.installed, "version": None, "connected": False}
                for a in ("codex", "opencode")
            }
            live = [s for s in self.sessions.values() if not s.ended]
            sessions = [
                {
                    "id": s.id,
                    "agent": s.agent,
                    "name": s.name,
                    "number": s.number,
                    "position": s.position,
                    "started_at": 0,
                    "attached": bool(s.viewers),
                }
                for s in sorted(live, key=lambda s: s.position)
            ]
            return {"sessions": sessions, "agents": agents}
        if op == "start":
            if sum(not s.ended for s in self.sessions.values()) >= LIMIT:
                return {"error": "too_many"}
            self._next += 1
            sid = f"s{self._next}"
            agent = str(ask.get("agent"))
            mine = {s.number for s in self.sessions.values() if not s.ended and s.agent == agent}
            number = next(n for n in range(1, 12) if n not in mine)
            position = max((s.position for s in self.sessions.values() if not s.ended), default=-1)
            self.sessions[sid] = FakeSession(sid, agent, number=number, position=position + 1)
            return {"id": sid}
        if op == "patch":
            session = self.sessions.get(str(ask.get("id")))
            if session is None or session.ended:
                return {"error": "not_found"}
            if "name" in ask:
                session.name = ask["name"]
            if "position" in ask:
                order = sorted(
                    (x for x in self.sessions.values() if not x.ended), key=lambda x: x.position
                )
                order.remove(session)
                order.insert(ask["position"], session)
                for index, item in enumerate(order):
                    item.position = index
            return {"ok": True}
        if op == "end":
            session = self.sessions.get(str(ask.get("id")))
            if session is None or session.ended:
                return {"error": "not_found"}
            self._end(session, 0)
            return {"ok": True}
        if op == "connect":
            if self.connect_error:
                return {"error": self.connect_error}
            self.tokens.append((str(ask.get("agent")), str(ask.get("token"))))
            return {"ok": True}
        if op == "wipe":
            self.wipes += 1
            for session in self.sessions.values():
                if not session.ended:
                    self._end(session, None)
            return {"ok": True, "wiped": True}
        return {"error": "bad_request"}

    def _end(self, session: FakeSession, code: int | None) -> None:
        session.ended, session.code = True, code
        for writer in session.viewers:
            writer.write(json.dumps({"exit": code}).encode() + b"\n")

    async def _attach(self, sid, reader, writer) -> None:
        session = self.sessions.get(str(sid))
        if session is None or session.ended:
            writer.write(b'{"error": "not_found"}\n')
            return
        writer.write(b'{"ok": true}\n')
        if session.output:
            writer.write(json.dumps({"out": base64.b64encode(session.output).decode()}).encode())
            writer.write(b"\n")
        session.viewers.append(writer)
        try:
            while line := await reader.readline():
                message = json.loads(line)
                if "in" in message and not session.ended:
                    data = base64.b64decode(message["in"])
                    session.output += data
                    out = json.dumps({"out": base64.b64encode(data).decode()}).encode()
                    for viewer in session.viewers:
                        viewer.write(out + b"\n")
        finally:
            session.viewers.remove(writer)


@asynccontextmanager
async def fake_shell():
    shell = FakeShell()
    server = await asyncio.start_server(shell.serve, "127.0.0.1", 0)
    shell.port = server.sockets[0].getsockname()[1]
    try:
        yield shell
    finally:
        server.close()
