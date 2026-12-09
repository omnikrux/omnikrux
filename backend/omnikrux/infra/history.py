"""One row per plan, apply or drift check, kept 100 to an environment. Its output and message
have every secret value of the environment hidden, the way Build hides them."""

import uuid
from collections import Counter
from datetime import datetime

from sqlalchemy import delete, select

from omnikrux.infra.models import History, Secret

KEEP = 100
AUTOMATIC = "Automatic"
SHORTEST_SECRET = 6  # shorter values match too much code to look for
RESULTS = {"ready": "done", "applied": "done", "failed": "failed", "cancelled": "cancelled"}


def redact(text: str, values: set[str]) -> str:
    """Provider words can quote the value they refused: never one of the secrets seen."""
    for value in sorted(values, key=len, reverse=True):
        if len(value) >= SHORTEST_SECRET:
            text = text.replace(value, "(secret)")
    return text


def counts(listed: list[dict]) -> tuple[int, int, int]:
    """Added, changed, removed, the way OpenTofu counts them: a replace adds and removes."""
    actions = Counter(c["action"] for c in listed)
    return (
        actions["create"] + actions["replace"],
        # an import that would also change fields counts as a change; a bare import does not
        actions["update"] + sum(1 for c in listed if c["action"] == "import" and c.get("fields")),
        actions["delete"] + actions["replace"],
    )


async def hidden(state, session, environment_id: str) -> set[str]:
    rows = await session.scalars(
        select(Secret.value).where(Secret.environment_id == environment_id)
    )
    return {state.box.decrypt(value).decode() for value in rows}


async def record(
    state,
    session,
    *,
    environment_id: str,
    kind: str,
    actor: str | None,
    started: datetime,
    result: str,
    changes: list[dict],
    output: list[str],
    message: str | None = None,
    plan_id: str | None = None,
) -> History:
    """Adds the row and drops the environment's oldest past KEEP; the caller commits."""
    values = await hidden(state, session, environment_id)
    differs = [c for c in changes if c["action"] != "none"]
    added, changed, removed = counts(differs)
    row = History(
        id=uuid.uuid4().hex,
        environment_id=environment_id,
        kind=kind,
        plan_id=plan_id,
        actor=actor or "Unknown",
        started_at=started,
        finished_at=state.clock(),
        result=result,
        added=added,
        changed=changed,
        removed=removed,
        message=redact(message, values) if message else None,
        changes=differs,
        output=[redact(line, values) for line in output],
    )
    session.add(row)
    await session.flush()
    kept = (
        select(History.id)
        .where(History.environment_id == environment_id)
        .order_by(History.finished_at.desc(), History.started_at.desc())
        .limit(KEEP)
    )
    await session.execute(
        delete(History).where(History.environment_id == environment_id, History.id.not_in(kept))
    )
    return row
