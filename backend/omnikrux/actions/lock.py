"""A cluster an admin marked "Read only until someone unlocks it": every change goes through here.

Only the hub knows who unlocked what (`hub/unlocks.py`), so the app asks it each time, for the
person whose request this is. Tokens, agents and the Assistant never pass, nor does a call with no
person behind it."""

import logging

from fastapi import HTTPException

from omnikrux.audit.store import LOCAL_ACTOR, Action, AuditEntry, AuditUnavailable
from omnikrux.clusters.registry import ClusterInfo
from omnikrux.kube.tokens import ClusterUnavailable
from omnikrux.security.identity import ACTING

log = logging.getLogger(__name__)
LOCKED = "{name} is read only until someone unlocks it. Unlock it for yourself, then try again."
LOCKED_NOT_A_PERSON = (
    "{name} is read only until a person unlocks it. The assistant, agents and API tokens can't "
    "unlock it, and a person's unlock doesn't open it for them."
)


async def may_change(state, info: ClusterInfo) -> bool:
    if not info.read_only:
        return True
    who, ask = ACTING.get(), getattr(state.registry, "unlocked", None)
    if ask is None or who is None or who.kind != "user" or who.ref is None:
        return False
    return await ask(info.id, who.ref)


async def refuse_if_locked(
    state, info: ClusterInfo, action: Action, namespace: str | None, kind: str, name: str | None
) -> None:
    """423 when the caller may not change this cluster now (the refusal is audited), 503 when the
    hub can't say."""
    try:
        if await may_change(state, info):
            return
    except ClusterUnavailable as exc:
        raise HTTPException(503, {"code": "hub_unreachable", "message": exc.message}) from None
    who = ACTING.get()
    words = LOCKED if who is None or who.kind == "user" else LOCKED_NOT_A_PERSON
    message = words.format(name=info.name)
    actor = who.actor if who is not None else LOCAL_ACTOR
    try:
        record = await state.audit.begin(AuditEntry(actor, action, info.id, namespace, kind, name))
        await state.audit.finish(record, "failed", message)
    except AuditUnavailable as exc:  # refused all the same
        log.warning("Could not record a refused change (%s)", exc.reason)
    raise HTTPException(423, {"code": "cluster_locked", "message": message})
