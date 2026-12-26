"""The instructions link of an incident: read live from its rule or check, never a copy."""

from __future__ import annotations

from typing import TYPE_CHECKING

from omnikrux.monitoring.alerts.store import UnknownRule
from omnikrux.monitoring.checks.store import KEY as CHECK
from omnikrux.monitoring.models import IncidentRow

if TYPE_CHECKING:
    from omnikrux.monitoring.services import MonitoringServices

ROOM = 200  # the hub's limit for a notice title
LEAST = 60  # the title keeps at least this much of itself beside the link


async def instructions_for(services: MonitoringServices, row: IncidentRow) -> str | None:
    """None when the rule or check is gone, or holds no link."""
    if row.target_id and row.target_id.startswith(CHECK):
        check = await services.checks.get(row.target_id.split(":")[1])
        return check.instructions_url if check else None
    if row.rule_id:
        try:
            rule = await services.alerts.get_rule(row.rule_id)
            return None if rule.deleted_at else rule.instructions_url
        except UnknownRule:
            return None
    return None


def with_instructions(title: str, url: str | None, proof: str | None = None) -> str:
    """The notice title, then the proof words, then ` Instructions: <link>`, on one line (the title
    is a mail subject). The proof words are cut first, the title next. A link too long for the
    title is left out (shortcut: the hub takes 200 characters, raise it with a hub that takes
    more); the incident page still shows it."""
    tail = f" Instructions: {url}" if url else ""
    if ROOM - len(tail) < LEAST:
        tail = ""
    room = ROOM - len(tail)
    text = title[:room]
    if proof:
        text += f" {proof}"[: room - len(text)]
    return text + tail
