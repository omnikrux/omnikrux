"""People an app can give work to (X158): the hub's list, an owner checked against it, and the
one-time match of an old typed owner. Shared by Compliance, Security and Calendar; the hub is the
only place that knows who exists, so an owner id is never trusted before it is looked up."""

from typing import Any

from fastapi import HTTPException

from omnikrux.appkit import HubAnswered, HubUnreachable


def _fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status, {"code": code, "message": message})


async def people(hub: Any) -> list[dict]:
    """Everyone not removed, with name and email (for matching only: never sent on)."""
    try:
        return (await hub.call("GET", "/internal/team"))["people"]
    except (HubUnreachable, HubAnswered, KeyError, TypeError) as exc:
        raise _fail(
            503, "people_unknown", "OmniKrux couldn't read who is in the team. Try again."
        ) from exc


async def resolve(hub: Any, owner_id: str | None) -> tuple[str | None, str | None]:
    """(id, name) of the person to store, from the hub's own list; (None, None) for nobody."""
    if not owner_id:
        return None, None
    for person in await people(hub):
        if person["id"] == owner_id:
            name = person["name"]
            # an SSO name that is only the address must not leave as a name
            return owner_id, "Unnamed person" if not name or name == person["email"] else name
    raise _fail(422, "unknown_owner", "That person is not in OmniKrux. Pick one from the list.")


def match(text: str | None, everyone: list[dict]) -> dict | None:
    """The one person whose name or email is exactly `text`, else None (two people: nobody)."""
    wanted = (text or "").strip().casefold()
    found = [
        p
        for p in everyone
        if wanted and wanted in {(p["name"] or "").casefold(), (p["email"] or "").casefold()}
    ]
    return found[0] if len(found) == 1 else None


async def backfill(state: Any, session: Any, rows: list, *, all_rows: bool = True) -> None:
    """Give each row with a typed `owner` and no `owner_id` the person it exactly names, once.
    A row nobody matches keeps its text and shows as "not a person in OmniKrux"."""
    loose = [r for r in rows if (r.owner or "").strip() and not r.owner_id]
    if not loose or getattr(state, "owners_matched", False):
        return
    try:
        everyone = await people(state.hub)
    except HTTPException:
        return  # read again next time; nothing is lost meanwhile
    for row in loose:
        if person := match(row.owner, everyone):
            row.owner_id, row.owner = person["id"], person["name"] or row.owner
    await session.commit()
    state.owners_matched = all_rows  # one task read says nothing about the others
