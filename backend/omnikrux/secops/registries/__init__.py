"""Registry clients (GHCR, Docker Hub, Harbor, ACR) behind one small shape: list repositories and tags.

The token goes only in the auth header (and `auth()` for Trivy and cosign's child environment):
never in a URL, a log line, an exception message or a repr.
"""

from __future__ import annotations

import base64
import functools
from typing import Any, Literal, Protocol

from ..imagefacts import ImageRef
from ..platforms import PlatformError
from ..platforms._http import Client

Kind = Literal["ghcr", "dockerhub", "harbor", "acr"]
ErrorCode = Literal["auth", "forbidden", "not_found", "rate_limited", "unreachable"]


class RegistryError(Exception):
    """Only our own short text: never a response body, a URL or the token."""

    def __init__(self, code: ErrorCode, message: str = "", retry_after: float | None = None):
        super().__init__(message or code)
        self.code: ErrorCode = code
        self.retry_after = retry_after


class Registry(Protocol):
    kind: Kind

    async def repositories(self) -> list[str]: ...
    async def tags(self, repository: str) -> list[ImageRef]: ...  # newest first
    def auth(self) -> tuple[str, str] | None: ...
    async def aclose(self) -> None: ...


def basic(user: str, token: str) -> str:
    return "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()


def newest_first(refs: list[ImageRef]) -> list[ImageRef]:
    # No push time sorts last; sorted() is stable so the registry's own order holds among those.
    return sorted(
        refs, key=lambda r: r.pushed.timestamp() if r.pushed else float("-inf"), reverse=True
    )


def _wrap(fn: Any) -> Any:
    @functools.wraps(fn)
    async def wrapped(self: Any, *a: Any, **kw: Any) -> Any:
        err: RegistryError | None = None
        try:
            return await fn(self, *a, **kw)
        except PlatformError as e:
            err = RegistryError(
                "unreachable" if e.code == "conflict" else e.code, str(e), e.retry_after
            )
        except (KeyError, IndexError, TypeError, ValueError):
            err = RegistryError("unreachable", f"{self.kind}: unexpected answer")
        raise err  # outside the except block: no __context__, whose text can carry the address

    return wrapped


class _Reg(Client):
    """Shared plumbing: errors of the HTTP layer and odd answers become RegistryError."""

    def __init_subclass__(cls, **kw: Any) -> None:
        super().__init_subclass__(**kw)
        for name in ("repositories", "tags"):
            if name in cls.__dict__:
                setattr(cls, name, _wrap(cls.__dict__[name]))


def make_registry(
    kind: Kind, token: str, base_url: str | None = None, username: str | None = None
) -> Registry:
    if not token:
        raise ValueError("a token is needed")
    if kind == "ghcr":
        from .ghcr import Ghcr

        return Ghcr(token, None, username)  # GHCR exists only on github.com
    if kind == "dockerhub":
        from .dockerhub import DockerHub

        return DockerHub(token, username)
    if kind == "harbor":
        from .harbor import Harbor

        return Harbor(token, base_url, username)
    if kind == "acr":
        from .acr import Acr

        return Acr(token, base_url, username)
    raise ValueError(f"unknown registry {kind!r}")
