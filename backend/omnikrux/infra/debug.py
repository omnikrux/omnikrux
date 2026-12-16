"""Debug routes (L2): what changed, health, access, path check and canvas. Each reads the cloud
live through the account's debug reader (`providers/<cloud>_debug.py`), keeps its last good
answer, and shows that answer with its age when the cloud fails. Errors are {code, message}."""

import asyncio
import json
import logging
from collections import Counter
from dataclasses import asdict
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.cloud.http import CloudError
from omnikrux.infra import net
from omnikrux.infra.models import Change, Properties, Read, Resource
from omnikrux.infra.providers.base import Access, Block, Canvas, Line, Stored, Unsupported
from omnikrux.infra.routes import (
    GUARDS,
    NO_ENV,
    Session,
    View,
    _resource,
    fail,
    iso,
    view,
)
from omnikrux.infra.sync import failure
from omnikrux.security.identity import identity_of, scopes

READ_SECONDS = 30.0
MAX_BLOCKS = 300
MAX_GRANTS = 1000
MAX_NETWORKS = (
    10  # shortcut: an environment canvas draws its first 10 networks, raise if users hit it
)
ENDS = ("vm", "database", "lb")
FRAMES = ("network", "subnet", "gateway", "peer")  # what stays drawn when a canvas is grouped
LOOSE = "loose"  # the block holding what sits in no network
CLOUDS = {"aws": "AWS", "azure": "Azure", "gcp": "Google Cloud", "oci": "Oracle Cloud",
          "hetzner": "Hetzner", "digitalocean": "DigitalOcean", "cloudflare": "Cloudflare",
          "proxmox": "Proxmox", "vsphere": "VMware"}  # fmt: skip
SAW = {"appeared": "OmniKrux saw it appear", "disappeared": "OmniKrux saw it disappear"}

router = APIRouter(prefix="/api/infra", dependencies=GUARDS)
log = logging.getLogger(__name__)


class Failed(Exception):
    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.error = {"code": code, "message": message}


def _stored(row: Resource) -> Stored:
    return Stored(row.native_id, row.name, row.type, row.kind, row.scope, row.region)


async def _ask(request: Request, v: View, row: Resource, what: str, *args: Any) -> Any:
    """One read of `row`'s cloud through its debug reader. Raises Failed in plain words, or
    Unsupported when the read does not apply to this kind of resource."""
    state = request.app.state
    account = next(a for a in v.listed if a["id"] == row.account_id)
    reader = state.debuggers.get(row.provider)
    if reader is None:
        raise Unsupported(f"OmniKrux can't read logs or metrics from {CLOUDS[row.provider]} yet.")
    try:
        call = getattr(reader, what, None)
        if call is None:
            raise Unsupported(f"OmniKrux can't read {what} from {CLOUDS[row.provider]} yet.")
        return await asyncio.wait_for(call(state.syncer.ctx(account), *args), READ_SECONDS)
    except (Unsupported, Failed):
        raise
    except CloudError as exc:
        raise Failed(failure(exc, row.provider)["code"], exc.message) from None
    except TimeoutError:
        raise Failed("timeout", "The cloud didn't answer within 30 s.") from None
    except Exception as exc:  # noqa: BLE001 (said in words; logged by type, never the reply)
        log.error("A %s %s read failed: %s", row.provider, what, type(exc).__name__)
        raise Failed("unreadable", "OmniKrux couldn't read this cloud's answer.") from None


async def _settled(*reads) -> list[Any]:
    """Runs the cloud reads side by side; each result is the answer or its Failed/Unsupported."""
    got = await asyncio.gather(*reads, return_exceptions=True)
    for item in got:
        if isinstance(item, BaseException) and not isinstance(item, Failed | Unsupported):
            raise item
    return got


async def _kept(request: Request, session: AsyncSession, key: str | None, got: Any, shape,
                empty: dict) -> dict:  # fmt: skip
    """The answer as the UI gets it: `shape(got)` kept under `key`, or on failure the last kept
    answer with its age and the error. Unsupported is a calm `note`, never an error."""
    base = {**empty, "note": None, "fetched_at": None, "error": None}
    if isinstance(got, Unsupported):
        return base | {"note": str(got)}
    if isinstance(got, Failed):
        # a kept answer may have been built by someone who sees every environment
        whole = scopes(identity_of(request), "infra").all
        saved = await session.get(Read, key) if key and whole else None
        if saved is None:
            return base | {"error": got.error}
        return base | saved.body | {"fetched_at": iso(saved.fetched_at), "error": got.error}
    body = await shape(got)
    now = request.app.state.clock()
    if key:
        row = {"body": body, "fetched_at": now}  # an upsert: two first reads of a key never clash
        await session.execute(insert(Read).values(key=key, **row).on_conflict_do_update(
            index_elements=[Read.key], set_=row))  # fmt: skip
        await session.commit()
    return base | body | {"fetched_at": iso(now)}


async def _local(session: AsyncSession, account_ids: list[str], native_ids) -> dict[str, str]:
    """Native ids that the local copy lists, mapped to their resource ids (for links). Matched
    without case: Azure's direct reads and Resource Graph spell the same id in different cases."""
    given: dict[str, list[str]] = {}
    for n in set(native_ids):
        if n:
            given.setdefault(n.lower(), []).append(n)
    if not given:
        return {}
    found = await session.execute(
        select(Resource.id, Resource.native_id).where(
            Resource.account_id.in_(account_ids), func.lower(Resource.native_id).in_(given)
        )
    )
    return {n: rid for rid, native in found for n in given[native.lower()]}


# ---------------------------------------------------------------- what changed


def _seen(c: Change) -> dict:
    text = SAW.get(c.change) or f"OmniKrux saw its state change from {c.before} to {c.after}"
    return {"at": iso(c.at), "text": text}


NO_HISTORY = {"events": [], "next": None, "window": None}


async def history_body(history) -> dict:
    """A page of a resource's activity log as kept and shown (also read by drift decisions)."""
    events = [
        {"at": iso(e.at), "who": e.who, "action": e.action, "source_ip": e.source_ip,
         "raw": e.raw, "failed": e.failed}
        for e in history.events
    ]  # fmt: skip
    return {"events": events, "next": history.next, "window": history.window}


@router.get("/resources/{resource_id}/changes")
async def changes(
    resource_id: str,
    request: Request,
    session: Session,
    cursor: Annotated[str | None, Query(max_length=4000)] = None,
) -> dict:
    v = await view(request, session)
    row = await _resource(session, v, resource_id)
    (got,) = await _settled(_ask(request, v, row, "history", _stored(row), cursor))
    key = None if cursor else f"changes:{row.id}"
    out = await _kept(request, session, key, got, history_body, NO_HISTORY)
    seen = [] if cursor else await session.scalars(
        select(Change).where(Change.resource_id == row.id).order_by(Change.id.desc()).limit(50)
    )  # fmt: skip
    return out | {"seen": [_seen(c) for c in seen]}


# ---------------------------------------------------------------- health


@router.get("/resources/{resource_id}/health")
async def health(resource_id: str, request: Request, session: Session) -> dict:
    v = await view(request, session)
    row = await _resource(session, v, resource_id)
    (got,) = await _settled(_ask(request, v, row, "health", _stored(row)))

    async def shape(h) -> dict:
        return {"state": h.state, "checks": [asdict(c) for c in h.checks]}

    return await _kept(request, session, f"health:{row.id}", got, shape,
                       {"state": row.state, "checks": []})  # fmt: skip


# ---------------------------------------------------------------- access


REACH_BUCKET = {
    True: "Anyone on the internet can reach it.",
    False: "Not public. Only identities under Who can act on it can reach it.",
    None: "OmniKrux can't tell whether it is public: nothing read from the cloud says either "
    "way. Open the bucket again to retry, or block public access on it to be sure.",
}


@router.get("/resources/{resource_id}/access")
async def access(resource_id: str, request: Request, session: Session) -> dict:
    v = await view(request, session)
    row = await _resource(session, v, resource_id)
    stored = _stored(row)
    bucket = row.kind == "bucket"  # no network path: the scan's own public fact answers
    reads = [] if bucket else [_ask(request, v, row, "endpoint", stored)]
    *ends, grants = await _settled(*reads, _ask(request, v, row, "access", stored))

    async def reach_shape(got: list[net.End]) -> dict:
        lines: list[dict] = []
        for end in got:
            lines += [line for line in net.reach(end) if line not in lines]
        local = await _local(session, [row.account_id], [line["native_id"] for line in lines])
        return {"lines": [line | {"resource_id": local.get(line["native_id"])} for line in lines]}

    async def act_shape(got: Access) -> dict:
        local = await _local(session, [row.account_id], [g.native_id for g in got.grants])
        shown = [
            asdict(g) | {"resource_id": local.get(g.native_id)} for g in got.grants[:MAX_GRANTS]
        ]
        return {"grants": shown, "total": len(got.grants), "notes": got.notes}

    if bucket:
        public = row.facts.get("public")
        if row.provider == "azure" and public:
            public = None  # Azure only says a container may be made public, not that one is
        note = REACH_BUCKET.get(public, REACH_BUCKET[None])
        reach = {"lines": [], "note": note, "fetched_at": iso(row.last_seen), "error": None}
    else:
        key = f"reach:{row.id}"
        reach = await _kept(request, session, key, ends[0], reach_shape, {"lines": []})
    return {
        "reach": reach,
        "act": await _kept(request, session, f"act:{row.id}", grants, act_shape,
                           {"grants": [], "total": 0, "notes": []}),
    }  # fmt: skip


# ---------------------------------------------------------------- path check


class PathIn(BaseModel):
    a: str = Field(max_length=200)  # a resource id, or "internet"
    b: str = Field(max_length=200)
    port: int = Field(default=443, ge=1, le=65535)
    protocol: Literal["tcp", "udp"] = "tcp"


def _who(row: Resource | None) -> dict:
    if row is None:
        return {"id": "internet", "name": "the internet", "kind": "internet", "provider": None}
    return {"id": row.id, "name": row.name, "kind": row.kind, "provider": row.provider}


@router.post("/paths")
async def path(body: PathIn, request: Request, session: Session) -> dict:
    v = await view(request, session)
    a = None if body.a == "internet" else await _resource(session, v, body.a)
    b = await _resource(session, v, body.b)
    for row in (a, b):
        if row is not None and row.kind not in ENDS:
            raise fail(422, "unsupported", "A path check runs from a VM, a load balancer or the "
                                           "internet to a VM, a database or a load balancer.")  # fmt: skip
    if a is not None and a.id == b.id:
        raise fail(422, "same_resource", "Pick two different resources.")
    if a is not None and a.provider != b.provider:
        sentence = f"OmniKrux isn't sure {a.name} can reach {b.name} on {body.protocol.upper()} {body.port}."
        why = (f"{a.name} is in {CLOUDS[a.provider]} and {b.name} in {CLOUDS[b.provider]}. Traffic "
               "between clouds goes over the internet or a VPN, which OmniKrux can't see into.")  # fmt: skip
        answer = {"verdict": "unsure", "sentence": sentence, "reasons": [why], "hops": []}
        return answer | {"a": _who(a), "b": _who(b), "protocol": body.protocol, "port": body.port,
                         "note": None, "fetched_at": iso(request.app.state.clock()), "error": None}  # fmt: skip
    rows = [r for r in (a, b) if r is not None]
    got = await _settled(*(_ask(request, v, r, "endpoint", _stored(r)) for r in rows))
    trouble = next((g for g in got if isinstance(g, Failed | Unsupported)), None)
    if isinstance(trouble, Unsupported):  # the reader can't model this resource's network
        trouble = Failed("unsupported", str(trouble))
    froms = [net.THE_INTERNET] if a is None else got[0]
    if not trouble:
        for row, ends in zip(rows, got, strict=True):
            if not ends:
                raise fail(422, "unsupported", f"OmniKrux found no network address for {row.name}.")

    async def shape(_: Any) -> dict:
        answer = net.check(froms, got[-1], body.protocol, body.port)
        local = await _local(
            session, [r.account_id for r in rows], [h.native_id for h in answer.hops]
        )
        hops = [asdict(h) | {"resource_id": local.get(h.native_id)} for h in answer.hops]
        return {"verdict": answer.verdict, "sentence": answer.sentence, "reasons": answer.reasons,
                "hops": hops}  # fmt: skip

    key = f"path:{body.a}:{b.id}:{body.protocol}:{body.port}"
    empty = {"verdict": None, "sentence": "", "reasons": [], "hops": []}
    out = await _kept(request, session, key, trouble or got, shape, empty)
    return out | {"a": _who(a), "b": _who(b), "protocol": body.protocol, "port": body.port}


# ---------------------------------------------------------------- canvas


def _grouped(blocks: list[Block], lines: list[Line]) -> tuple[list[Block], list[Line], bool]:
    """Above MAX_BLOCKS: keep networks, subnets and gateways; count the rest into their subnet."""
    if len(blocks) <= MAX_BLOCKS:
        return blocks, lines, False
    frames = {b.id: b for b in blocks if b.kind in FRAMES or b.id == LOOSE}
    owner = {b.id: b.id if b.id in frames else b.parent if b.parent in frames else None
             for b in blocks}  # fmt: skip
    counts = Counter(b.parent for b in blocks if b.id not in frames and owner[b.id])
    kept = [Block(f.id, f"{f.name} ({counts[f.id]} resources)" if counts[f.id] else f.name,
                  f.kind, f.parent) for f in frames.values()]  # fmt: skip
    joined: dict[tuple, Line] = {}
    for line in lines:
        a, b = owner.get(line.a), owner.get(line.b)
        if a and b and a != b:
            joined.setdefault((a, b, line.kind), Line(a, b, line.kind))
    return kept, list(joined.values()), True


def _block_kind(kind: str | None) -> str:
    return kind if kind in ("network", "subnet", "vm", "database", "lb", "gateway") else "other"


SYNCING = ("A sync is running, so this is drawn from the last scan, without routes or rules. "
           "Try again when it finishes.")  # fmt: skip


async def _scanned(session: AsyncSession, network: Resource) -> Canvas:
    """A network as the last scan left it: what names it, or one of its subnets, sits in it."""
    query = select(Resource, Properties.doc).outerjoin(
        Properties, Properties.resource_id == Resource.id
    ).where(Resource.account_id == network.account_id,
            Resource.kind.in_(("subnet", "vm", "database", "lb", "gateway")))  # fmt: skip
    if network.region != "global":  # a GCP network spans regions
        query = query.where(Resource.region == network.region)
    rows = [(r, json.dumps(doc)) for r, doc in await session.execute(query.order_by(Resource.name))]

    def names(r: Resource, doc: str, other: str, kind: str) -> bool:
        short = other.rsplit("/", 1)[-1]  # AWS names its own by the id at the end of the ARN
        return (r.native_id.startswith(f"{other}/")
                or f'"{other}"' in doc or f'"{short}"' in doc
                or f'/{kind}/{short}"' in doc)  # GCP names its own by URL  # fmt: skip

    subnets = [
        r for r, doc in rows if r.kind == "subnet" and names(r, doc, network.native_id, "networks")
    ]
    blocks = [Block(network.native_id, network.name, "network")]
    blocks += [Block(s.native_id, s.name, "subnet", network.native_id) for s in subnets]
    for r, doc in rows:
        if r.kind == "subnet":
            continue
        home = next(
            (s.native_id for s in subnets if names(r, doc, s.native_id, "subnetworks")), None
        )
        if home or names(r, doc, network.native_id, "networks"):
            blocks.append(Block(r.native_id, r.name, r.kind, home or network.native_id))
    return Canvas(blocks, [], [])


async def _network(request, session, v: View, row: Resource) -> Any:
    """Live from the cloud; from the scan while a sync holds the cloud's rate limit."""
    if row.account_id in request.app.state.syncer.running:
        return await _scanned(session, row)
    (got,) = await _settled(_ask(request, v, row, "canvas", _stored(row)))
    return got


async def _env_canvas(request, session, v: View, service: str, env: str) -> tuple[Any, list[str]]:
    """One suggested environment: each of its networks drawn by its cloud, the rest of its
    resources in a block of their own."""
    rows = list(await session.scalars(
        select(Resource).where(Resource.account_id.in_(v.ids), Resource.service == service,
                               Resource.environment == (None if env == NO_ENV else env))
        .order_by(Resource.name)
    ))  # fmt: skip
    if not rows:
        raise fail(404, "not_found", "This service and environment have no resources now.")
    networks = [r for r in rows if r.kind == "network"][:MAX_NETWORKS]
    # one at a time when from the scan: they share the session
    if any(r.account_id in request.app.state.syncer.running for r in networks):
        got = [await _network(request, session, v, r) for r in networks]
    else:
        got = await _settled(*(_ask(request, v, r, "canvas", _stored(r)) for r in networks))
    notes, blocks, lines = [], {}, {}
    for row, canvas in zip(networks, got, strict=True):
        if isinstance(canvas, Failed | Unsupported):
            text = canvas.error["message"] if isinstance(canvas, Failed) else str(canvas)
            notes.append(f"{row.name} isn't drawn: {text}")
            continue
        notes += canvas.notes
        blocks.update({b.id: b for b in canvas.blocks})
        lines.update({(ln.a, ln.b, ln.kind): ln for ln in canvas.lines})
    if networks and len(notes) == len(networks) and not blocks:
        failed = next(g for g in got if isinstance(g, Failed | Unsupported))
        return failed, []
    loose = [r for r in rows if r.native_id not in blocks and r.kind != "network"]
    if loose:
        blocks[LOOSE] = Block(LOOSE, "Not in a drawn network", "other")
        for r in loose:
            kind = r.kind or r.type.split(":")[-1].split("/")[-1].replace("-", " ")
            kind = "other" if kind in FRAMES else kind  # a loose block never draws as a frame
            blocks[r.native_id] = Block(r.native_id, r.name, kind, LOOSE)
    if not networks:
        notes.append("No network carries this service and environment's tags, so OmniKrux "
                     "shows its resources without their connections.")  # fmt: skip
    return Canvas(list(blocks.values()), list(lines.values()), notes), [r.account_id for r in rows]


@router.get("/canvas")
async def canvas(
    request: Request,
    session: Session,
    resource: Annotated[str | None, Query(max_length=200)] = None,
    service: Annotated[str | None, Query(max_length=500)] = None,
    env: Annotated[str | None, Query(max_length=500)] = None,
) -> dict:
    v = await view(request, session)
    if resource is not None:
        row = await _resource(session, v, resource)
        if row.kind != "network":
            raise fail(422, "unsupported", "The canvas draws one network (a VPC, VNet or VCN) "
                                           "or one suggested environment.")  # fmt: skip
        got = await _network(request, session, v, row)
        key, accounts, title = f"canvas:{row.id}", [row.account_id], row.name
    elif service:
        env = env or NO_ENV
        got, accounts = await _env_canvas(request, session, v, service, env)
        key, title = f"canvas:env:{service}:{env}", f"{service}, {env}"
    else:
        raise fail(422, "missing", "Pick a network or a service and environment.")

    syncing = any(a in request.app.state.syncer.running for a in accounts)

    async def shape(c: Canvas) -> dict:
        blocks, lines, grouped = _grouped(c.blocks, c.lines)
        # one refused read, said once for all networks
        notes = list(dict.fromkeys(([SYNCING] if syncing else []) + c.notes))
        if grouped:
            notes.insert(0, f"This view has {len(c.blocks)} parts, more than {MAX_BLOCKS}, so "
                            "OmniKrux groups resources by subnet.")  # fmt: skip
        local = await _local(session, accounts, [b.id for b in blocks])
        return {
            "title": title,
            "blocks": [asdict(b) | {"resource_id": local.get(b.id)} for b in blocks],
            "lines": [asdict(ln) for ln in lines],
            "notes": notes,
            "grouped": grouped,
            "syncing": syncing,
        }

    empty = {"title": title, "blocks": [], "lines": [], "notes": [], "grouped": False,
             "syncing": syncing}  # fmt: skip
    # a drawing from the scan is not kept: the live one kept before has the routes and rules
    return await _kept(request, session, None if syncing else key, got, shape, empty)
