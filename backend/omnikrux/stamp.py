"""A save that never silently replaces what someone else saved.

How to use: put `"version": stamp(<stored values>)` in the read answer; in the save, take
`guard(key)`, read the row inside it, call `check(body.version, stamp(<stored values>))`, write.
`version` is optional so scripts keep working; screens always send it. Never put a secret or
anything a read adds (counts, read-at, looked-up names) into the stamp."""

import asyncio
import hashlib
import json
from weakref import WeakValueDictionary

from fastapi import HTTPException

_locks: WeakValueDictionary[str, asyncio.Lock] = WeakValueDictionary()


def stamp(*values) -> str:
    """What a form started from: a hash of the stored values, no column and no migration."""
    return hashlib.sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()[:16]


def guard(key: str) -> asyncio.Lock:
    """One saver at a time per key (one process): the check and the write cannot be split."""
    lock = _locks.get(key)
    if lock is None:
        lock = _locks[key] = asyncio.Lock()
    return lock


def check(sent: str | None, now: str) -> None:
    """409 `changed`, nothing written, when the form started from something else than what is stored."""
    if sent is not None and sent != now:
        raise HTTPException(
            409,
            {"code": "changed", "message": "This was changed by someone else since you opened it."},
        )
