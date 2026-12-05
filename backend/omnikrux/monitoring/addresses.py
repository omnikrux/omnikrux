"""Addresses OmniKrux never sends to: cloud metadata and link-local (169.254.0.0/16, fe80::/10).
Everything else stays allowed, because tools on a private network are the normal case."""

import asyncio
import socket
import time
from urllib.parse import urlsplit

from omnikrux.blocked_hosts import is_blocked_ip

BLOCKED = "That address is a cloud metadata or link-local address. Use the tool's normal address."
LOOKUP_SECONDS = 5
_TTL = 30
_cache: dict[str, tuple[float, bool]] = {}  # host -> (when it was looked up, resolves blocked)


def bare_host_url(host: str) -> str:
    """A host as written in an email setting (an IPv6 literal may come without brackets) as a
    URL the checks below can read."""
    return f"//[{host}]" if ":" in host and not host.startswith("[") else f"//{host}"


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def literal_blocked(url: str) -> bool:
    """True when the URL's host is a blocked IP, or a well known metadata name (no lookup)."""
    host = host_of(url)
    return is_blocked_ip(host) or host in ("metadata.google.internal", "metadata")


async def resolves_blocked(url: str) -> bool:
    """True when the URL names a blocked address, after looking up its host name. A name that
    doesn't resolve is left to the connection to fail on its own."""
    if literal_blocked(url):
        return True
    host = host_of(url)
    if not host or is_blocked_ip(host):
        return False
    seen = _cache.get(host)
    if seen and time.monotonic() - seen[0] < _TTL:
        return seen[1]
    try:
        found = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM),
            LOOKUP_SECONDS,
        )
    except (OSError, TimeoutError):
        return False
    # shortcut: the connection looks the name up again, so a rebinding DNS can still switch
    # the answer between this check and the connect; pin the address when that matters.
    blocked = any(is_blocked_ip(str(item[4][0])) for item in found)
    if len(_cache) > 512:
        _cache.clear()
    _cache[host] = (time.monotonic(), blocked)
    return blocked
