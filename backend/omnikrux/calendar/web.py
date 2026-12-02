"""What every Calendar route shares: plain-word errors, a session, same-origin reads."""

import secrets
from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Depends, HTTPException, Request
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.web_security import is_cross_origin


def fail(status: int, code: str, message: str) -> HTTPException:
    return HTTPException(status_code=status, detail={"code": code, "message": message})


async def refuse_cross_origin(request: Request) -> None:
    """Reads too: another site's page must not read events, tasks or notes."""
    if is_cross_origin(request):
        raise fail(403, "cross_origin", "Cross-origin request refused")


async def db(request: Request) -> AsyncIterator[AsyncSession]:
    async with request.app.state.sessionmaker() as session:
        yield session


def new_id(prefix: str) -> str:
    return f"{prefix}_{secrets.token_hex(6)}"


Session = Annotated[AsyncSession, Depends(db)]
