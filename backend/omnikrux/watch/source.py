from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from typing import Any, Literal, Protocol

from omnikrux.resources.rows import ResourceRow


@dataclass
class WatchEvent:
    type: Literal["ADDED", "MODIFIED", "DELETED"]
    object: dict


class Expired(Exception):
    """The watch's resourceVersion is too old (HTTP 410): relist."""


class ResourceSource(Protocol):
    def to_row(self, obj: dict, cluster_id: str) -> ResourceRow:
        """The row for one of this source's objects (it may raise for a malformed object)."""
        ...

    async def list(self, on_item: Callable[[dict], Any] | None = None) -> tuple[list, str]:
        """Return all items and the list's resourceVersion. With `on_item`, return what it
        made of each item instead (so a source can drop raw pages as it goes)."""
        ...

    def watch(self, resource_version: str) -> AsyncIterator[WatchEvent]:
        """Stream changes after `resource_version`.

        May raise `Expired`, or end normally when the server times the watch out.
        """
        ...
