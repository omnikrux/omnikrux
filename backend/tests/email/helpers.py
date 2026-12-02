import asyncio
import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import func, select

from omnikrux.email.models import HeaderRow


async def until(check, timeout: float = 3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if found := await check():
            return found
        await asyncio.sleep(0.05)
    raise AssertionError("did not happen in time")


def minutes_ago(n: int) -> str:
    return (datetime.now(UTC) - timedelta(minutes=n)).strftime("%Y-%m-%dT%H:%M:%SZ")


async def header_count(client) -> int:
    async with client.email.state.sessionmaker() as session:
        return await session.scalar(select(func.count()).select_from(HeaderRow))
