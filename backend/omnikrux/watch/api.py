import asyncio
import contextlib
import json
import logging

from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect

from omnikrux.actions import authz
from omnikrux.security.identity import Identity, Scopes, identity_of, scopes
from omnikrux.watch.cache import Message
from omnikrux.watch.hub import Subscription
from omnikrux.web_security import is_cross_origin

logger = logging.getLogger(__name__)

router = APIRouter()


@router.websocket("/api/watch")
async def watch(websocket: WebSocket, kind: str) -> None:
    if is_cross_origin(websocket):
        await websocket.close(
            code=4403, reason="Cross-origin request refused"
        )  # before accept: HTTP 403
        return
    await websocket.accept()
    try:
        sub = await websocket.app.state.hub.subscribe(kind)
    except KeyError:
        await websocket.close(code=4404, reason="Unknown kind")
        return
    try:
        sender = asyncio.create_task(_send_all(websocket, sub, identity_of(websocket)))
        receiver = asyncio.create_task(_until_disconnect(websocket))
        behind = asyncio.create_task(sub.overflowed.wait())
        tasks = (sender, receiver, behind)
        try:
            await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
        finally:
            for task in tasks:
                task.cancel()
            await asyncio.wait(
                tasks
            )  # never raises the tasks' exceptions or swallows our cancellation
        if sub.overflowed.is_set():  # too far behind: the browser reconnects for a fresh snapshot
            with contextlib.suppress(Exception):
                await websocket.close(code=1013, reason="Too slow, reconnect")
        for task in tasks:
            if (
                not task.cancelled()
                and (exc := task.exception())
                and not isinstance(exc, WebSocketDisconnect)
            ):
                logger.warning("watch socket for %s failed", kind, exc_info=exc)
    finally:
        await sub.close()


def _visible(
    msg: dict, identity: Identity, seen: Scopes, kind_key: str, sent: set[str]
) -> dict | None:
    """The message as this caller may see it: nothing from a cluster they can't see, rows only
    in namespaces they see. A delete carries only an uid: it goes only for a row they were sent
    (`sent`, kept up to date here), so it never tells of objects elsewhere."""
    cluster_id = msg["cluster_id"]
    if not seen.sees_cluster(cluster_id):
        return None
    if msg["type"] == "snapshot":
        rows = [r for r in msg["rows"] if authz.sees_row(identity, cluster_id, kind_key, r)]
        sent.update(r["uid"] for r in rows if r.get("uid"))
        return {**msg, "rows": rows}
    if msg["type"] == "upsert":
        if not authz.sees_row(identity, cluster_id, kind_key, msg["row"]):
            return None
        sent.add(msg["row"].get("uid"))
    if msg["type"] == "delete":
        if msg["uid"] not in sent:
            return None
        sent.discard(msg["uid"])
    return msg


async def _send_all(websocket: WebSocket, sub: Subscription, identity: Identity | None) -> None:
    seen = scopes(identity, authz.APP)
    everything = identity is None or seen.all
    sent: set[str] = set()
    async for msg in sub:
        if not everything and (msg := _visible(msg, identity, seen, sub.kind_key, sent)) is None:
            continue
        await websocket.send_text(msg.text() if isinstance(msg, Message) else json.dumps(msg))


async def _until_disconnect(websocket: WebSocket) -> None:
    """Return once the client goes away; incoming messages are ignored."""
    while (await websocket.receive())["type"] != "websocket.disconnect":
        pass
