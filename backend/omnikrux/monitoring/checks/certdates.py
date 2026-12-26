"""A certificate's end date as a Calendar key date (X231), through the hub's relay. Off unless a
person turns it on for a check. Calendar being off, slow or old never touches a check run:
`send` runs on its own, answers what Calendar saved, and what it did not save is tried again."""

from __future__ import annotations

import logging
from typing import Any

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.monitoring.models import CheckRow

log = logging.getLogger(__name__)

PATH = "/internal/relay/calendar/managed-dates"
MOST = 5  # checks in one call
LINK = "#/monitoring/alerts"


def item(row: CheckRow) -> dict:
    """What Calendar needs: no owner after the first send (a person may have changed it there)."""
    if row.cert_owner_id is None:
        return {"source_id": row.id, "date": None}  # the owner was taken away: the date goes
    body = {
        "source_id": row.id,
        "name": f"Certificate of {row.name}",
        "date": row.cert_date_next,
        "link": LINK,
    }
    if row.cert_date_sent is None:
        body["owner_id"] = row.cert_owner_id
    return body


async def send(hub: Any, items: list[dict]) -> list[str] | None:
    """The `source_id`s Calendar saved, or None when it could not be asked (not installed, off,
    old, slow)."""
    try:
        return (await hub.call("POST", PATH, {"items": items}))["saved"]
    except (HubUnreachable, HubAnswered, KeyError, TypeError) as exc:
        log.info("The certificate dates were not sent to Calendar: %s", type(exc).__name__)
        return None
