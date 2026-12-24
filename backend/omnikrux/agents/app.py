"""The agent terminal (X155): one OmniKrux admin owns a home in the `agents-shell` container,
installs Codex there with the vendor's own installer and runs it, or a plain shell, in a
terminal in the browser. This app checks the person, audits and relays; the shell itself holds
nothing of OmniKrux's. What is typed and printed is never logged or audited."""

import asyncio
import contextlib
import json
import logging
import os
import re
import secrets
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, FastAPI, Request, WebSocket
from fastapi.exception_handlers import http_exception_handler
from fastapi.exceptions import HTTPException
from pydantic import BaseModel, Field
from starlette.requests import HTTPConnection

from omnikrux.agents.home import BEGIN, END, INSTRUCTION_FILES, INSTRUCTIONS
from omnikrux.agents.shell import Shell, ShellRefused, ShellUnreachable
from omnikrux.appkit import (
    AppIdentity,
    HubClient,
    RemoteAudit,
    heartbeat,
    mount_ui,
    own_url,
    secure_app,
)
from omnikrux.audit.store import AppAuditEntry, AuditUnavailable, no_audit_message
from omnikrux.config import Settings, load_settings
from omnikrux.exec.session import BROWSER_GONE, CLOSE_SECONDS, ExecBridge
from omnikrux.security.identity import HUB_APP, Identity, can, forbidden, identity_of, signed_out
from omnikrux.web_security import is_cross_origin

log = logging.getLogger(__name__)

AGENTS_VERSION = "0.1.0"
PORT = 8090
NEEDS_HUB = "0.2.0"
PREFIXES = ["/api/agents"]
UNLOCK_HEADER = "x-omnikrux-unlocked-until"  # set by the hub only (`hub/agents.py`)
TITLES = {"codex": "Codex", "opencode": "OpenCode"}
MAX_PROGRAMS = 20
SETTLE_SECONDS = 60
Program = Literal["claude-code", "codex", "opencode"]
AGENT_ID = re.compile(r"^(claude-code|codex|opencode|shell|custom:[0-9a-f]{8})$")
# A command that runs or installs Claude Code is refused like the card is (see NOT_OFFERED).
CLAUDE_WORD = re.compile(
    r"(?<![\w.-])claude(?![\w.])|claude-code|anthropic-ai/claude|claude\.ai/install", re.IGNORECASE
)
# Anthropic asks products that install or run Claude Code to accept its Commercial Terms. OmniKrux
# has not, so it never installs, starts or connects it; the page explains the alternative.
NOT_OFFERED = (
    "Anthropic asks products that install or run Claude Code to accept its Commercial Terms. "
    "OmniKrux has not accepted them, so it can't start Claude Code here."
)

SHELL_REFUSALS = {
    "too_many": (409, "Ten terminals are open. End one first."),
    "not_installed": (409, "Install the program first."),
    "unknown_agent": (404, "There is no such program."),
    "not_found": (404, "That session has ended."),
    "bad_name": (422, "A name is 1 to 40 letters, digits or spaces."),
    "bad_request": (422, "The shell did not understand that."),
    "bad_token": (422, "That is not an OmniKrux personal token."),
    "unreadable_settings": (409, "The program's settings file can't be read. Fix it first."),
    "disk_full": (507, "The agent terminal's home is almost full. Free some space first."),
}

router = APIRouter()


def fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


async def no_audit(request: Request, exc: AuditUnavailable):
    return await http_exception_handler(
        request, fail(503, "audit_unavailable", no_audit_message(exc))
    )


def _offered(agent: str) -> None:
    if agent == "claude-code":
        raise fail(409, "claude_code_not_offered", NOT_OFFERED)


def _refused(exc: ShellRefused) -> HTTPException:
    status, message = SHELL_REFUSALS.get(str(exc), (502, "The agent shell refused."))
    return fail(status, str(exc), message)


def _unreachable() -> HTTPException:
    return fail(503, "shell_unreachable", "The agent shell does not answer. Try again shortly.")


# --- who may act -----------------------------------------------------------------------------


def _admin(conn: HTTPConnection) -> Identity:
    """An OmniKrux admin signed in with a browser: never a token, never the assistant."""
    identity = identity_of(conn)
    if identity is None:
        raise signed_out()
    if identity.kind != "user":
        raise fail(403, "browser_only", "The agent terminal opens only in a browser signed in.")
    if not can(identity, HUB_APP, "admin"):
        raise forbidden(HUB_APP, "admin")
    return identity


def _unlocked(conn: HTTPConnection) -> bool:
    value = conn.headers.get(UNLOCK_HEADER)
    try:
        until = datetime.fromisoformat(value) if value else None
    except ValueError:
        return False
    return until is not None and until.tzinfo is not None and until > conn.app.state.clock()


def _need_unlocked(conn: HTTPConnection) -> None:
    if not _unlocked(conn):
        raise fail(403, "locked", "Give your password again to open the agent terminal.")


class Store:
    """The owner and each running session's open audit record, in one small file."""

    def __init__(self, path: Path) -> None:
        self.path = path
        try:
            data = json.loads(path.read_text())
        except FileNotFoundError:
            data = {}
        self.owner: dict | None = data.get("owner")
        self.open: dict[str, int] = data.get("open", {})
        # The id of the token this terminal last wrote into each program, so a new connection
        # can replace it. Only ids the terminal was told about are here: never a hand made token.
        self.tokens: dict[str, str] = data.get("tokens", {})
        # The owner's own programs: id, name, command, install. Taken over with the home.
        self.programs: list[dict] = data.get("programs", [])

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temp = self.path.with_suffix(".tmp")
        temp.write_text(
            json.dumps(
                {
                    "owner": self.owner,
                    "open": self.open,
                    "tokens": self.tokens,
                    "programs": self.programs,
                }
            )
        )
        os.replace(temp, self.path)


def _store(conn: HTTPConnection) -> Store:
    return conn.app.state.store


def _owner(conn: HTTPConnection) -> Identity:
    """The admin who owns the home: anyone else gets nothing of it."""
    identity = _admin(conn)
    owner = _store(conn).owner
    if owner is None:
        raise fail(409, "unclaimed", "Nobody has set up the agent terminal yet.")
    if owner["id"] != identity.id:
        raise fail(403, "not_owner", f"The agent terminal belongs to {owner['name']}.")
    return identity


async def _begin(conn: HTTPConnection, action: str, kind: str, name: str | None) -> int:
    entry = AppAuditEntry(
        actor=_admin(conn).actor, app="agents", action=action, kind=kind, name=name
    )  # type: ignore[arg-type]
    return await conn.app.state.audit.begin_app(entry)


async def settle(state, live: set[str]) -> None:
    """Close the audit record of every session the shell no longer runs."""
    gone = [sid for sid in state.store.open if sid not in live]
    for sid in gone:
        # Taken out before the wait: a status request and the loop may both settle one session.
        if (record := state.store.open.pop(sid, None)) is not None:
            await state.audit.finish(record, "ended", "The session ended.")
    if gone:
        state.store.save()


async def _settling(state) -> None:
    while True:
        await asyncio.sleep(SETTLE_SECONDS)
        try:
            answer = await state.shell.call("status")
            await settle(state, {s["id"] for s in answer["sessions"] if not s.get("ended")})
        except (ShellUnreachable, ShellRefused):
            pass
        except Exception:  # this loop must outlive one bad write
            log.exception("Closing the records of ended terminals failed.")


# --- routes ----------------------------------------------------------------------------------


@router.get("/api/agents/status")
async def status(request: Request) -> dict:
    identity = _admin(request)
    state = request.app.state
    owner = state.store.owner
    mine = owner is not None and owner["id"] == identity.id
    out = {
        "shell": "ready",
        "owner": {"name": owner["name"]} if owner else None,
        "mine": mine,
        "unlocked": _unlocked(request),
        "agents": [],
        "sessions": [],
        "programs": [],
    }
    try:
        answer = await state.shell.call("status")
    except (ShellUnreachable, ShellRefused):
        out["shell"] = "unreachable"
        return out
    await settle(state, {s["id"] for s in answer["sessions"] if not s.get("ended")})
    if mine:
        out["agents"] = [{"id": a, "title": TITLES[a], **answer["agents"][a]} for a in TITLES]
        out["sessions"] = answer["sessions"]
        if out["unlocked"]:
            out["programs"] = state.store.programs
    return out


@router.get("/api/agents/instructions")
async def instructions(request: Request) -> dict:
    """What a program is told at the start: the one text the shell writes into its file."""
    _admin(request)
    return {
        "text": INSTRUCTIONS,
        "begin": BEGIN,
        "end": END,
        "files": {a: f"~/{'/'.join(INSTRUCTION_FILES[a])}" for a in TITLES},
    }


@router.post("/api/agents/claim", status_code=201)
async def claim(request: Request) -> dict:
    identity = _admin(request)
    _need_unlocked(request)
    state = request.app.state
    async with state.changing:
        if state.store.owner is not None:
            raise fail(409, "owned", f"The agent terminal belongs to {state.store.owner['name']}.")
        record = await _begin(request, "agents_claim", "agent_terminal", identity.name)
        state.store.owner = {"id": identity.id, "name": identity.name}
        state.store.save()
    await state.audit.finish(record, "succeeded")
    return {"owner": {"name": identity.name}}


class TakeOverIn(BaseModel):
    confirm: str = Field(max_length=200)


@router.post("/api/agents/take-over")
async def take_over(body: TakeOverIn, request: Request) -> dict:
    identity = _admin(request)
    _need_unlocked(request)
    state = request.app.state
    async with state.changing:
        owner = state.store.owner
        if owner is None:
            raise fail(409, "unclaimed", "Nobody owns the agent terminal: set it up instead.")
        if owner["id"] == identity.id:
            raise fail(409, "mine", "The agent terminal is already yours.")
        if body.confirm != owner["name"]:
            raise fail(422, "confirm", f"Type {owner['name']} to take it over.")
        record = await _begin(request, "agents_take_over", "agent_terminal", owner["name"])
        try:
            await state.shell.call("wipe")
        except ShellRefused:
            await state.audit.finish(record, "failed", "The old home could not be deleted.")
            raise fail(502, "wipe_failed", "The previous owner's home could not be deleted.")
        except ShellUnreachable:
            await state.audit.finish(record, "failed", "The agent shell did not answer.")
            raise _unreachable() from None
        for sid in list(state.store.open):
            if (open_one := state.store.open.pop(sid, None)) is not None:
                await state.audit.finish(open_one, "ended", "Taken over.")
        state.store.programs = []
        state.store.tokens = {}  # the old home is gone; its tokens are the old owner's to remove
        state.store.owner = {"id": identity.id, "name": identity.name}
        state.store.save()
    await state.audit.finish(record, "succeeded", f"The home of {owner['name']} was deleted.")
    return {"owner": {"name": identity.name}}


async def _as_owner(request: Request, op: str, **ask) -> dict:
    """The shell call, after the owner check, both inside the take-over lock: a late request
    of the old owner never reaches the new owner's home."""
    state = request.app.state
    async with state.changing:
        _owner(request)
        return await state.shell.call(op, **ask)


def _program(request: Request, agent: str) -> dict | None:
    """The owner's own program behind `custom:<id>`, or None for a built in one."""
    if not agent.startswith("custom:"):
        return None
    for item in request.app.state.store.programs:
        if f"custom:{item['id']}" == agent:
            return item
    raise fail(404, "unknown_agent", "There is no such program.")


async def _start(request: Request, agent: str, *, install: bool) -> str:
    state = request.app.state
    action = "agents_install" if install else "agents_session"
    program = _program(request, agent)
    if install and program is not None and not program["install"]:
        raise fail(409, "no_install", "This program has no install command.")
    ask = (
        {}
        if program is None
        else {"program": {"command": program["command"], "install": program["install"]}}
    )
    record = await _begin(request, action, "agent", agent if program is None else program["name"])
    try:
        answer = await _as_owner(request, "start", agent=agent, install=install, **ask)
    except ShellRefused as exc:
        await state.audit.finish(record, "failed", str(exc))
        raise _refused(exc) from None
    except ShellUnreachable:
        await state.audit.finish(record, "failed", "The agent shell did not answer.")
        raise _unreachable() from None
    state.store.open[answer["id"]] = record
    state.store.save()
    return answer["id"]


@router.post("/api/agents/{agent}/install", status_code=201)
async def install(agent: str, request: Request) -> dict:
    _offered(agent)
    if not re.fullmatch(r"codex|opencode|custom:[0-9a-f]{8}", agent):
        raise fail(404, "unknown_agent", "There is no such program.")
    _owner(request)
    _need_unlocked(request)
    return {"session": await _start(request, agent, install=True)}


class ConnectIn(BaseModel):
    token: str = Field(min_length=16, max_length=512, repr=False)
    token_id: str | None = Field(
        default=None, max_length=128
    )  # the new token's id, to replace it next time


@router.post("/api/agents/{agent}/connect")
async def connect(agent: Program, body: ConnectIn, request: Request) -> dict:
    """OmniKrux's MCP address and the person's own token into the program's user settings."""
    _offered(agent)
    _owner(request)
    state = request.app.state
    record = await _begin(request, "agents_connect", "agent", agent)
    try:
        await _as_owner(request, "connect", agent=agent, token=body.token)
    except ShellRefused as exc:
        await state.audit.finish(record, "failed", str(exc))
        raise _refused(exc) from None
    except ShellUnreachable:
        await state.audit.finish(record, "failed", "The agent shell did not answer.")
        raise _unreachable() from None
    # Only now, with the new token written, may the old one go: the caller revokes `replaces`.
    replaces = None
    if body.token_id:
        replaces = state.store.tokens.get(agent)
        state.store.tokens[agent] = body.token_id
        state.store.save()
    await state.audit.finish(record, "succeeded")
    return {"connected": True, "replaces": replaces if replaces != body.token_id else None}


class SessionIn(BaseModel):
    agent: str = Field(pattern=AGENT_ID.pattern)


@router.post("/api/agents/sessions", status_code=201)
async def start_session(body: SessionIn, request: Request) -> dict:
    _offered(body.agent)
    _owner(request)
    _need_unlocked(request)
    return {"id": await _start(request, body.agent, install=False)}


class SessionPatch(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=40)
    position: int | None = Field(default=None, ge=0, le=1000)


@router.patch("/api/agents/sessions/{session_id}")
async def patch_session(session_id: str, body: SessionPatch, request: Request) -> dict:
    _owner(request)
    _need_unlocked(request)
    ask = body.model_dump(exclude_none=True)
    if "name" in ask and (not ask["name"].isprintable() or not ask["name"].strip()):
        raise _refused(ShellRefused("bad_name"))
    try:
        return await _as_owner(request, "patch", id=session_id, **ask)
    except ShellRefused as exc:
        raise _refused(exc) from None
    except ShellUnreachable:
        raise _unreachable() from None


class ProgramIn(BaseModel):
    name: str = Field(min_length=1, max_length=40)
    command: str = Field(min_length=1, max_length=500)
    install: str = Field(default="", max_length=500)


def _checked(body: ProgramIn) -> dict:
    for value in (body.name, body.command, body.install):
        if not value.isprintable():  # one line: no newline, no control character
            raise fail(422, "one_line", "A program is one line of plain text.")
    if not body.name.strip() or not body.command.strip():
        raise fail(422, "empty", "Give the program a name and a command.")
    if CLAUDE_WORD.search(body.command) or CLAUDE_WORD.search(body.install):
        raise fail(409, "claude_code_not_offered", NOT_OFFERED)
    return {
        "name": body.name.strip(),
        "command": body.command.strip(),
        "install": body.install.strip(),
    }


async def _program_change(request: Request, action: str, name: str, change) -> dict:
    """Owner, unlocked, audited by name (never the command), inside the take-over lock."""
    _owner(request)
    _need_unlocked(request)
    state = request.app.state
    async with state.changing:
        _owner(request)
        record = await _begin(request, action, "agent_program", name)
        try:
            out = change(state.store.programs)
        except HTTPException:
            await state.audit.finish(record, "failed", "Refused.")
            raise
        state.store.save()
    await state.audit.finish(record, "succeeded")
    return out


@router.post("/api/agents/programs", status_code=201)
async def add_program(body: ProgramIn, request: Request) -> dict:
    item = {"id": secrets.token_hex(4), **_checked(body)}

    def add(programs: list[dict]) -> dict:
        if len(programs) >= MAX_PROGRAMS:
            raise fail(
                409, "too_many_programs", f"At most {MAX_PROGRAMS} programs. Remove one first."
            )
        programs.append(item)
        return item

    return await _program_change(request, "agents_program_add", item["name"], add)


def _find(programs: list[dict], program_id: str) -> dict:
    for item in programs:
        if item["id"] == program_id:
            return item
    raise fail(404, "unknown_program", "There is no such program.")


@router.put("/api/agents/programs/{program_id}")
async def change_program(program_id: str, body: ProgramIn, request: Request) -> dict:
    new = _checked(body)

    def change(programs: list[dict]) -> dict:
        item = _find(programs, program_id)
        item.update(new)
        return item

    return await _program_change(request, "agents_program_change", new["name"], change)


@router.delete("/api/agents/programs/{program_id}")
async def remove_program(program_id: str, request: Request) -> dict:
    name = next(
        (p["name"] for p in request.app.state.store.programs if p["id"] == program_id), None
    )

    def remove(programs: list[dict]) -> dict:
        programs.remove(_find(programs, program_id))
        return {"removed": True}

    return await _program_change(request, "agents_program_remove", name or "program", remove)


@router.delete("/api/agents/sessions/{session_id}")
async def end_session(session_id: str, request: Request) -> dict:
    _owner(request)
    state = request.app.state
    try:
        await state.shell.call("end", id=session_id)
    except ShellRefused as exc:
        raise _refused(exc) from None
    except ShellUnreachable:
        raise _unreachable() from None
    record = state.store.open.pop(session_id, None)
    if record is not None:
        state.store.save()
        await state.audit.finish(record, "ended", "Ended by its owner.")
    return {"ended": True}


async def _close(websocket: WebSocket, message: str, code: int) -> None:
    with contextlib.suppress(*BROWSER_GONE, TimeoutError):
        async with asyncio.timeout(CLOSE_SECONDS):
            await websocket.send_text(json.dumps({"type": "error", "message": message}))
            await websocket.close(code=code)


@router.websocket("/api/agents/sessions/{session_id}/socket")
async def session_socket(websocket: WebSocket, session_id: str) -> None:
    """The pod terminal's frames. Closing the socket leaves the session running."""
    if is_cross_origin(websocket):
        await websocket.close(code=4403, reason="Cross-origin request refused")
        return
    await websocket.accept()
    try:
        _owner(websocket)
        _need_unlocked(websocket)
    except HTTPException as exc:
        await _close(websocket, exc.detail["message"], 4403)
        return
    try:
        channel = await websocket.app.state.shell.attach(session_id)
    except ShellRefused as exc:
        await _close(websocket, _refused(exc).detail["message"], 4404)
        return
    except ShellUnreachable:
        await _close(websocket, _unreachable().detail["message"], 1011)
        return
    await ExecBridge(channel).run(websocket)


# --- the app ---------------------------------------------------------------------------------


def create_app(
    settings: Settings | None = None, *, port: int = PORT, shell: Shell | None = None
) -> FastAPI:
    if settings is None:
        settings = load_settings(join_key=True)
    me = AppIdentity("agents", "Agent terminal", AGENTS_VERSION, NEEDS_HUB, PREFIXES)
    if shell is None:
        host, _, shell_port = os.environ.get(
            "OMNIKRUX_AGENTS_SHELL", "agents-shell:7681"
        ).rpartition(":")
        shell = Shell(host, int(shell_port))

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        hub_client = HubClient(settings.hub_url, settings.join_key or "")
        state = app.state
        state.hub = hub_client
        state.audit = RemoteAudit(hub_client, "agents")
        state.clock = lambda: datetime.now(UTC)
        state.shell = shell
        state.store = Store(settings.data_dir / "agents.json")
        state.changing = asyncio.Lock()
        settling = asyncio.create_task(_settling(state))
        try:
            async with heartbeat(hub_client, me, own_url(settings, port)):
                yield
        finally:
            settling.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await settling
            await hub_client.close()

    app = FastAPI(title="OmniKrux Agent terminal", lifespan=lifespan)
    app.state.settings = settings
    secure_app(app, settings)
    app.add_exception_handler(AuditUnavailable, no_audit)
    app.include_router(router)
    mount_ui(app, me.id, settings.static_dir)
    return app


def main() -> None:
    from omnikrux.serve import serve

    port = int(os.environ.get("OMNIKRUX_PORT", PORT))
    serve(create_app(port=port), [port])
