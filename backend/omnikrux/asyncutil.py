"""Small asyncio helpers every process uses."""

import asyncio
from collections.abc import Awaitable


async def finish_even_if_cancelled(work: Awaitable[None]) -> None:
    """Run `work` to the end even if the caller is cancelled meanwhile (a cleanup must not be
    cut short); a cancellation that arrived is raised once it is done."""
    task = asyncio.ensure_future(work)
    cancelled = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            if task.done():  # the work itself was cancelled (the loop is closing)
                raise
            cancelled = True
    task.result()
    if cancelled:
        raise asyncio.CancelledError
