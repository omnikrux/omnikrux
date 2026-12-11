"""Open proxied streams (WebSockets and streamed answers) and who opened them: each closes within
a minute of its session ending, its token being revoked or its grants on that app changing."""

import asyncio
import logging
from collections.abc import Callable
from contextlib import suppress
from dataclasses import dataclass, field

from omnikrux.hub.people.store import People
from omnikrux.security.identity import Grant, Identity

log = logging.getLogger(__name__)
CHECK_SECONDS = 30


@dataclass(eq=False)
class Stream:
    credential: tuple[str, str]
    app: str
    grants: frozenset[Grant]
    close: Callable[[], None]


@dataclass
class Streams:
    people: People
    open: set[Stream] = field(default_factory=set)
    _soon: set[asyncio.Task] = field(default_factory=set)

    def add(self, identity: Identity | None, app: str, close: Callable[[], None]) -> Stream | None:
        if identity is None or identity.credential is None:
            return None
        stream = Stream(identity.credential, app, frozenset(identity.for_app(app).grants), close)
        self.open.add(stream)
        return stream

    def remove(self, stream: Stream | None) -> None:
        self.open.discard(stream)  # type: ignore[arg-type]

    async def check(self) -> None:
        """Close every stream whose caller is gone or whose grants on its app changed."""
        now: dict[tuple[str, str], Identity | None] = {}
        for stream in list(self.open):
            if stream.credential not in now:
                now[stream.credential] = await self.people.by_credential(stream.credential)
            identity = now[stream.credential]
            if identity is None or frozenset(identity.for_app(stream.app).grants) != stream.grants:
                self.open.discard(stream)
                stream.close()

    def check_soon(self) -> None:
        """After a sign-out, a grant change or a revoked token: don't wait for the next round."""
        task = asyncio.create_task(self.check())
        self._soon.add(task)
        task.add_done_callback(self._soon.discard)

    async def run(self) -> None:
        while True:
            await asyncio.sleep(CHECK_SECONDS)
            try:
                await self.check()
            except Exception:
                log.exception("Couldn't check the open streams")

    async def close(self) -> None:
        for task in self._soon:
            task.cancel()
        with suppress(Exception):
            await asyncio.gather(*self._soon, return_exceptions=True)
