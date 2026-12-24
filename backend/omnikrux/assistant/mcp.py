"""`POST /api/assistant/mcp`: the packs as MCP tools for a person's own agent (D30).

Streamable HTTP, answered as plain JSON (no stream, no session id): `initialize`, `ping`,
`tools/list` and `tools/call`. It is reached only with a personal token that has a grant on the
assistant app; the hub has already cut that token's grants to its maker's. Each token has a
connection row with its tool switches: a switched off tool is not listed and a call to it gets
403. The tools run through `loop.Turn`, so reads and plans go through the hub with the identity
header exactly as the hub sent it and every answer is masked and wrapped like a turn's. A change
tool only prepares a draft ("From <client>") that the person reviews in the window; nothing here
applies anything. No model is called: the agent is the person's own."""

import json
from datetime import timedelta
from typing import Annotated

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert

from omnikrux.assistant import consent
from omnikrux.assistant.loop import BASE_RULES, REVIEW, Turn, iso, utcnow, wrap
from omnikrux.assistant.models import Connection, Draft
from omnikrux.assistant.packs import APPS
from omnikrux.assistant.router import WRITE, audited, fail, refuse_cross_origin, signed_in
from omnikrux.security.identity import HEADER as IDENTITY_HEADER
from omnikrux.security.identity import Identity, can, identity_of
from omnikrux.stamp import check, guard, stamp

router = APIRouter(
    prefix="/api/assistant", dependencies=[Depends(refuse_cross_origin), Depends(signed_in)]
)

PROTOCOLS = ("2025-11-25", "2025-06-18")  # newest first; 2025-03-26 allowed batches, not served
BODY_BYTES = 256_000
CHANGES = "changes"
GROUPS = {f"read:{a}" for a in APPS} | {CHANGES}
# Mail and calendar stay off until the person turns them on, like consent for a provider.
DEFAULT_GROUPS = [f"read:{a}" for a in APPS if a not in consent.SENSITIVE]
SWITCHED_OFF = -32001  # JSON-RPC server error: the tool exists, the connection has it off
STATUS = "change_status"
STATUS_TOOL = {
    "name": STATUS,
    "description": "What became of a change you prepared: waiting, applied, dismissed or expired, "
    "and the id and name of what applying it made.",
    "inputSchema": {"type": "object", "additionalProperties": False, "required": ["id"],
                    "properties": {"id": {"type": "string", "maxLength": 64}}},
}  # fmt: skip
SWITCH = "Settings, Assistant, Connect your own agent: this agent's Prepare changes switch"
WITH_CHANGES = f"""

Changes over this connection: a change tool prepares a draft and answers its id. Tell the person \
to review and apply it. {REVIEW} Then ask {STATUS} with that id. Once it is applied, \
go on with the next step; if it was dismissed or expired, ask the person before preparing it again. \
One exception to never saying a change happened: if the person turned off asking before applying \
changes for this connection (Settings, the connection's switch), a change tool's answer may say \
applied, with what it made. Only then say it is done, and what changed. If it says it waits, tell \
the person why and where, as it says."""
NO_CHANGES = f"""

Changes are switched off for this connection, so you can only read. If the person wants a change \
prepared, tell them where to turn it on in OmniKrux: {SWITCH}."""
NOT_ALLOWED = """

This person's role in OmniKrux only reads, so you can't prepare changes for them. If they want \
one, they ask an OmniKrux admin for a role that may make changes in the assistant."""


def cleaned(name: object) -> str:
    return "".join(c for c in name if c.isprintable()).strip()[:80] if isinstance(name, str) else ""


def connection_out(c: Connection) -> dict:
    return {"token_id": c.token_id, "client": c.client, "name": c.name, "groups": c.groups,
            "version": stamp(c.client, sorted(c.groups)),
            "created_at": iso(c.created_at),
            "last_used_at": iso(c.last_used_at) if c.last_used_at else None}  # fmt: skip


async def connection_of(state, me: Identity, client: str) -> Connection:
    """This token's row, made on first use with the default switches. It writes only when
    something changed: `last_used_at` moves at most once a minute, `name` follows the token."""
    moment = utcnow(state)
    async with state.sessionmaker() as session:
        row = await session.get(Connection, (me.id, me.person))
        if row is None:
            new = insert(Connection).values(
                token_id=me.id, person=me.person, client=client or me.name, name=me.name,
                groups=DEFAULT_GROUPS, created_at=moment, last_used_at=moment,
            )  # fmt: skip
            await session.execute(new.on_conflict_do_nothing())  # two first calls at once
            row = await session.get(Connection, (me.id, me.person))
        elif (row.name != me.name or row.last_used_at is None
              or moment - row.last_used_at > timedelta(minutes=1)):  # fmt: skip
            row.name, row.last_used_at = me.name, moment
        else:
            return row
        await session.commit()
        return row


class McpTurn(Turn):
    """A turn without a model: the agent picks the tools, the connection's switches limit them."""

    def __init__(self, request: Request, row: Connection):
        self.state = request.app.state
        self.me = identity_of(request)
        self.identity = request.headers.get(IDENTITY_HEADER) or ""  # as the hub sent it
        on = set(row.groups)
        self.operator = CHANGES in on and can(self.me, "assistant", "operator")
        self.on = [a for a in APPS if f"read:{a}" in on]
        self.short_docs = False
        self.small = True  # every switched on app at once, so no `open_app_tools`
        self.packs, self.open = {}, []
        self.read, self.used_tools, self.apps = [], [], set()
        # The agent may have read anything first, so every draft is marked as made after it (D28).
        self.before = [{"source": f"{row.client} (your own agent)", "at": iso(utcnow(self.state))}]
        self.conversation_id = None
        self.source = row.client
        self.token = row.token_id

    async def load(self) -> None:
        hub = self.state.assistant_hub
        self.packs, _ = await hub.packs_for(f"token:{self.me.id}", self.identity, self.on)
        self.open = list(self.packs)

    def switched_off(self, name: str) -> bool:
        app, _, tool = name.partition("__")
        if app not in APPS:
            return False
        return app not in self.on or (tool.startswith("prepare_") and not self.operator)

    def listed(self) -> list[dict]:
        return [{"name": t["name"], "description": t["description"], "inputSchema": t["parameters"]}
                for t in self.offered()] + ([STATUS_TOOL] if self.operator else [])  # fmt: skip

    def instructions(self, groups: list[str]) -> str:
        if self.operator:
            return BASE_RULES + WITH_CHANGES
        # The role first: turning the switch on would give a person who only reads nothing.
        return BASE_RULES + (
            NOT_ALLOWED if not can(self.me, "assistant", "operator") else NO_CHANGES
        )

    async def status(self, args: dict) -> tuple[str, bool]:
        """A draft's state, for this person's own drafts only (anyone else's reads as unknown)."""
        moment = utcnow(self.state)
        async with self.state.sessionmaker() as session:
            d = (
                await session.get(Draft, str(args.get("id"))[:64])
                if isinstance(args, dict)
                else None
            )
        if d is None or d.person != self.me.person:
            return "No change with that id is known: it may be past its 24 hours.", True
        state = "expired" if d.state == "waiting" and d.expires_at <= moment else d.state
        said = {"id": d.id, "title": d.title, "app": d.app, "state": state, "made": d.made,
                "then": d.next_step, "expires_at": iso(d.expires_at),
                "warnings": d.plan.get("warnings")}  # "not known whether it was applied" is one  # fmt: skip
        return wrap(STATUS, iso(moment), said), False


def answer(mid, result: dict) -> JSONResponse:
    return JSONResponse({"jsonrpc": "2.0", "id": mid, "result": result})


def error(mid, code: int, message: str, status: int = 200) -> JSONResponse:
    said = {"jsonrpc": "2.0", "id": mid, "error": {"code": code, "message": message}}
    return JSONResponse(said, status_code=status)


async def body_of(request: Request) -> bytes:
    raw = b""
    async for chunk in request.stream():
        raw += chunk
        if len(raw) > BODY_BYTES:
            raise fail(413, "too_large", "That request is too large.")
    return raw


@router.post("/mcp")
async def mcp(request: Request):
    me = identity_of(request)
    if me.kind != "token":
        raise fail(403, "token_only", "MCP is reached with a personal token, not a session.")
    try:
        msg = json.loads(await body_of(request))
    except (ValueError, RecursionError):  # RecursionError: nested past the parser's depth
        return error(None, -32700, "Parse error", 400)
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return error(None, -32600, "Invalid request", 400)
    if "method" not in msg or "id" not in msg:  # a notification or a response: nothing to answer
        return Response(status_code=202)
    mid, method, params = msg["id"], msg["method"], msg.get("params") or {}
    if (not isinstance(mid, (str, int)) or isinstance(mid, bool) or not isinstance(method, str)
            or not isinstance(params, dict)):  # fmt: skip
        return error(None, -32600, "Invalid request", 400)
    info = params.get("clientInfo")
    client = cleaned(info.get("name")) if method == "initialize" and isinstance(info, dict) else ""
    row = await connection_of(request.app.state, me, client)
    if method == "initialize":
        asked = params.get("protocolVersion")
        return answer(mid, {
            "protocolVersion": asked if asked in PROTOCOLS else PROTOCOLS[0],
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "omnikrux", "version": request.app.version},
            "instructions": McpTurn(request, row).instructions(row.groups),
        })  # fmt: skip
    if method == "ping":
        return answer(mid, {})
    turn = McpTurn(request, row)
    if method == "tools/list":
        await turn.load()
        return answer(mid, {"tools": turn.listed()})
    if method != "tools/call":
        return error(mid, -32601, f"Method not found: {method[:100]}")
    name, args = params.get("name"), params.get("arguments", {})
    if not isinstance(name, str):
        return error(mid, -32602, "The tool name is missing.")
    if name == STATUS:
        if not turn.operator:
            return error(mid, SWITCHED_OFF, "This tool is switched off for this connection.", 403)
        text, failed = await turn.status(args)
        return answer(mid, {"content": [{"type": "text", "text": text}], "isError": failed})
    if turn.switched_off(name):
        return error(mid, SWITCHED_OFF, "This tool is switched off for this connection.", 403)
    turn.on = [a for a in turn.on if a == name.partition("__")[0]]  # only this tool's pack
    await turn.load()
    found = turn.tools().get(name)
    if found is None:
        return error(mid, -32602, f"Unknown tool: {name[:100]}")
    kind, app, spec = found
    if kind == "docs":
        text = turn.docs_tool(name, args)[0]
        failed = (
            not text.startswith("<data") or '\n{"error":' in text
        )  # a bad call comes back as plain text
    elif kind == "read":
        text = (await turn.read_tool(name, app, spec, args))[0]
        failed = not text.startswith("<data") or '\n{"error":' in text  # a failed read says so
    else:
        text, draft = await turn.change_tool(name, app, spec, args)
        failed = draft is None
    return answer(mid, {"content": [{"type": "text", "text": text}], "isError": failed})


# --- the person's own connections (the window's settings, X82) -------------------------------


def person_of(request: Request) -> Identity:
    """Switches are the person's: a token can never change its own."""
    me = identity_of(request)
    if me.kind != "user":
        raise fail(403, "person_only", "Only the person who made the token changes its switches.")
    return me


class ConnectionIn(BaseModel):
    client: str = Field(min_length=1, max_length=80)
    groups: list[Annotated[str, Field(max_length=40)]] = Field(max_length=len(GROUPS))
    version: str | None = None  # what the form was opened with; the switches are a list


@router.get("/connections")
async def connections(request: Request) -> list[dict]:
    me = person_of(request)
    async with request.app.state.sessionmaker() as session:
        found = await session.scalars(
            select(Connection).where(Connection.person == me.person).order_by(Connection.created_at)
        )
        return [connection_out(c) for c in found]


@router.put("/connections/{token_id}", dependencies=WRITE)
async def put_connection(token_id: str, body: ConnectionIn, request: Request) -> dict:
    me = person_of(request)
    if unknown := set(body.groups) - GROUPS:
        raise fail(422, "unknown_group", f"Unknown switches: {', '.join(sorted(unknown))}.")
    client, groups = cleaned(body.client), sorted(set(body.groups))
    if not client or len(token_id) > 64:
        raise fail(422, "invalid", "Give the connection a name.")

    async def work():
        async with request.app.state.sessionmaker() as session:
            # Set before the agent's first call or after it; keyed by its maker (see model).
            put = insert(Connection).values(
                token_id=token_id, person=me.person, client=client, name=client, groups=groups,
                created_at=utcnow(request.app.state),
            )  # fmt: skip
            await session.execute(put.on_conflict_do_update(
                index_elements=["token_id", "person"], set_={"client": client, "groups": groups}
            ))  # fmt: skip
            await session.commit()
            return connection_out(await session.get(Connection, (token_id, me.person)))

    details = {"client": client, "groups": groups}
    async with guard(f"connection:{me.person}:{token_id}"):
        if body.version is not None:  # checked before anything is written or audited
            async with request.app.state.sessionmaker() as session:
                row = await session.get(Connection, (token_id, me.person))
            if (
                row is None and body.version != "none"
            ):  # "none": the form was opened before any switch was saved
                raise fail(404, "gone", "This was deleted by someone else.")
            check(body.version, "none" if row is None else connection_out(row)["version"])
        return await audited(request, "assistant_connection_change", "connection", token_id,
                             details, work)  # fmt: skip


@router.delete("/connections/{token_id}", status_code=204, dependencies=WRITE)
async def forget_connection(token_id: str, request: Request) -> Response:
    """Forgets the switches; revoking the token itself is the hub's. Call it only after the hub
    revoked the token: a live token gets the default switches back on its next call."""
    me = person_of(request)

    async def work():
        async with request.app.state.sessionmaker() as session:
            mine = (Connection.token_id == token_id) & (Connection.person == me.person)
            await session.execute(delete(Connection).where(mine))
            await session.commit()

    await audited(request, "assistant_connection_change", "connection", token_id,
                  {"forgotten": True}, work)  # fmt: skip
    return Response(status_code=204)
