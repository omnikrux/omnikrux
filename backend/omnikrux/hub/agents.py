"""The agent terminal's unlock (X155): the password (and code) again before an administrator
claims it, takes it over or starts a session, unless given in the last 12 hours for this
browser session. Signing in does not count: sessions last 12 hours by default, so it would
never ask. The hub answers it, since only the hub holds passwords; the app is told the answer
in `UNLOCK_HEADER` on every call the hub passes it."""

from datetime import datetime, timedelta

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from omnikrux.hub.apps import utcnow
from omnikrux.hub.people.store import LOCAL_ISSUER, actor_of_user
from omnikrux.security.identity import Identity

UNLOCK_HEADER = "x-omnikrux-unlocked-until"
UNLOCK_FOR = timedelta(hours=12)

router = APIRouter()


class Unlocks:
    """When each browser session last gave its password again, by session key.

    shortcut: kept in memory, so a hub restart asks for the password again, never the reverse;
    a table if that ever bothers anyone."""

    def __init__(self) -> None:
        self._given: dict[str, datetime] = {}

    def give(self, key: str, when: datetime) -> None:
        self._given[key] = when
        cutoff = when - UNLOCK_FOR
        for old in [k for k, at in self._given.items() if at < cutoff]:
            del self._given[old]

    def until(self, identity: Identity | None) -> datetime | None:
        """Until when this browser session is unlocked; None when it never was."""
        cred = identity.credential if identity else None
        if identity is None or identity.kind != "user" or not cred or cred[0] != "session":
            return None
        given = self._given.get(cred[1])
        return None if given is None else given + UNLOCK_FOR


class UnlockIn(BaseModel):
    password: str = Field(default="", max_length=200)
    code: str = Field(default="", max_length=10)


@router.post("/api/agents/unlock")
async def unlock(body: UnlockIn, request: Request) -> dict[str, str]:
    # Imported here: the people routes import this module's neighbours at load.
    from omnikrux.hub.people.routes import (
        _check_password,
        _event,
        _fail,
        _session_caller,
        check_code,
    )

    state = request.app.state
    if state.directory.get("agents") is None:
        raise _fail(404, "app_not_installed", "The agent terminal is not installed.")
    who, key = _session_caller(request)
    user = await state.people.user(who.id)
    if user is None or user.issuer != LOCAL_ISSUER:
        # shortcut: the hub can't ask the company's sign-in for the password again, so single
        # sign-on people can't unlock; ask the provider with prompt=login if anyone needs it.
        raise _fail(
            403,
            "sso_account",
            "The agent terminal asks for your password again, and you sign in with single "
            "sign-on, so OmniKrux can't check it. Use an OmniKrux account with a password.",
        )
    await _check_password(request, user, body.password, action="agents_unlock")
    await check_code(request, user, body.code, "agents_unlock")
    now = utcnow()
    state.unlocks.give(key, now)
    await _event(request, actor_of_user(user), "agents_unlock", user.subject, "succeeded")
    return {"unlocked_until": (now + UNLOCK_FOR).isoformat()}
