"""The only way the Assistant reaches a model provider (spec D10).

A provider URL is an outbound request the server makes, so it must never become a way into the
cloud metadata service or the machine's own network. Per call: resolve the host once, check every
address, connect to a checked address with the original name (for TLS and the Host header), and
never follow a redirect. `is_blocked` alone is not enough: it checks a name before connecting, so a
name could answer differently at connect time (DNS rebinding). Here nothing resolves twice."""

import asyncio
import ipaddress
import socket
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from urllib.parse import urlsplit

import aiohttp
from aiohttp.abc import AbstractResolver

from omnikrux.blocked_hosts import REFUSED as BLOCKED
from omnikrux.blocked_hosts import is_blocked_ip

Resolver = Callable[[str], Awaitable[list[str]]]
READ_LIMIT = 2_000_000  # a model list or a probe answer; a chat stream is read as it comes
SECONDS = 30
CONNECT_SECONDS = 8  # a server that is there answers a connect at once


class EgressRefused(Exception):
    """The call was not made; `args[0]` is a sentence for the person who set the provider up."""


async def system_resolver(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None, type=socket.SOCK_STREAM)
    return list(dict.fromkeys(str(info[4][0]).split("%", 1)[0] for info in infos))


@dataclass(frozen=True)
class Target:
    scheme: str
    host: str
    port: int
    addresses: tuple[str, ...]  # every address the one lookup gave, all checked


def split_url(url: str) -> tuple[str, str, int]:
    """(scheme, host, port) of a provider URL, or `EgressRefused`."""
    try:
        parts = urlsplit(url.strip())
        host, port = parts.hostname, parts.port
    except ValueError:
        raise EgressRefused("That address is not a valid web address.") from None
    if parts.scheme not in ("http", "https") or not host:
        raise EgressRefused("The address must start with http:// or https:// and name a host.")
    if parts.username is not None or parts.password is not None:
        raise EgressRefused("Leave the user name and password out of the address.")
    if parts.query or parts.fragment:
        raise EgressRefused("The address takes no query or fragment.")
    return parts.scheme, host.lower(), port or (443 if parts.scheme == "https" else 80)


def _ip(text: str) -> ipaddress._BaseAddress:
    ip = ipaddress.ip_address(text.split("%", 1)[0])
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        return ip.ipv4_mapped
    return ip


def check_address(address: str, *, on_network: bool) -> None:
    """Metadata and link-local always refused; non-public addresses (loopback, private, LAN,
    carrier-grade) only when the admin said this server is on the team's network."""
    if is_blocked_ip(address):
        raise EgressRefused(BLOCKED)
    ip = _ip(address)
    if isinstance(ip, ipaddress.IPv6Address) and ip.sixtofour is not None:
        ip = ip.sixtofour  # 2002:a9fe:a9fe:: is the metadata address in disguise
        if is_blocked_ip(str(ip)):
            raise EgressRefused(BLOCKED)
    if (
        ip.is_unspecified
        or ip.is_multicast
        or ip.is_link_local
        or (ip.is_reserved and not ip.is_loopback)
    ):
        raise EgressRefused("That address is not one OmniKrux connects to.")
    if not ip.is_global and not on_network:
        raise EgressRefused(
            "That server runs on this machine or your own network. An admin allows it by choosing "
            "where it runs in the provider form."
        )


async def resolve(url: str, *, on_network: bool, resolver: Resolver = system_resolver) -> Target:
    """Look the host up once and check every address it gave."""
    scheme, host, port = split_url(url)
    try:
        addresses = [str(_ip(host))]  # an address written out needs no lookup
    except ValueError:
        try:
            addresses = await resolver(host)
        except (OSError, UnicodeError):
            addresses = []
        if not addresses:
            raise EgressRefused(f"{host} does not resolve to an address.") from None
    for address in addresses:
        check_address(address, on_network=on_network)
    return Target(scheme, host, port, tuple(addresses))


def reach(base_url: str, on_network: bool = False) -> str:
    """Where the address points, from the address itself: machine, network or remote. A name
    other than this machine's is network when the admin said so: unticked, only a public one works."""
    try:
        host = split_url(base_url)[1]
    except EgressRefused:
        return "remote"
    if host in ("localhost", "host.docker.internal") or host.endswith(".localhost"):
        return "machine"
    try:
        ip = _ip(host)
    except ValueError:
        return "network" if on_network else "remote"
    return "machine" if ip.is_loopback else "remote" if ip.is_global else "network"


def unreachable(target: Target, exc: BaseException) -> str:
    """A plain sentence for a call that never got an answer, with what to type when it can tell."""
    where = f"{target.host}:{target.port}"
    if isinstance(exc, aiohttp.ClientSSLError):
        return f"{where} answered, but its TLS certificate is not one OmniKrux trusts."
    if isinstance(exc, aiohttp.ServerDisconnectedError):
        return f"{where} closed the connection without answering."
    if isinstance(exc, aiohttp.SocketTimeoutError):
        return f"{where} stopped answering."
    if isinstance(exc, aiohttp.ClientPayloadError):  # it answered, then broke off
        return f"{where} broke off its answer."
    said = f"Nothing answered at {where}. Is the server running, and can OmniKrux reach it?"
    host = f"[{target.host}]" if ":" in target.host else target.host  # an IPv6 address
    if reach(f"{target.scheme}://{host}") == "machine":
        if target.host == "host.docker.internal":
            return (
                f"{said} host.docker.internal is this computer: check the server listens on "
                "that port (on Linux, also on the Docker bridge, for Ollama OLLAMA_HOST=0.0.0.0)."
            )
        return (
            f"{said} {target.host} is the OmniKrux assistant's own container, not this computer: "
            f"to reach a server on this computer, type host.docker.internal:{target.port}."
        )
    return said


class _Pinned(AbstractResolver):
    """Answers the one lookup this call already made; never asks the network again."""

    def __init__(self, host: str, addresses: tuple[str, ...]) -> None:
        self._host, self._addresses = host, addresses

    async def resolve(self, host, port=0, family=socket.AF_INET):
        if host.encode("idna").decode() != self._host.encode("idna").decode():
            raise OSError(f"{host} is not the provider's host")
        return [
            {
                "hostname": host,
                "host": address,
                "port": port,
                "family": socket.AF_INET6 if ":" in address else socket.AF_INET,
                "proto": 0,
                "flags": socket.AI_NUMERICHOST,
            }
            for address in self._addresses
        ]

    async def close(self) -> None:
        return None


class Egress:
    """`resolver` is replaced in tests (no real name lookups there)."""

    def __init__(self, resolver: Resolver = system_resolver) -> None:
        self.resolver = resolver

    async def check(self, url: str, *, on_network: bool) -> Target:
        return await resolve(url, on_network=on_network, resolver=self.resolver)

    @asynccontextmanager
    async def open(
        self,
        method: str,
        url: str,
        *,
        on_network: bool,
        headers: dict[str, str] | None = None,
        json: object = None,
        form: dict[str, str] | None = None,
        seconds: float = SECONDS,
    ) -> AsyncIterator[aiohttp.ClientResponse]:
        """The response of one call to exactly `url`. A redirect is refused, not followed."""
        target = await self.check(url, on_network=on_network)
        connector = aiohttp.TCPConnector(
            resolver=_Pinned(target.host, target.addresses), force_close=True
        )
        timeout = aiohttp.ClientTimeout(total=None, connect=CONNECT_SECONDS, sock_read=seconds)
        async with aiohttp.ClientSession(
            connector=connector, timeout=timeout, cookie_jar=aiohttp.DummyCookieJar()
        ) as session:
            try:
                async with session.request(
                    method, url, headers=headers, json=json, data=form, allow_redirects=False
                ) as response:
                    if 300 <= response.status < 400:
                        raise EgressRefused("The provider tried to send us somewhere else.")
                    yield response
            except (aiohttp.ClientError, TimeoutError, OSError) as exc:
                raise EgressRefused(unreachable(target, exc)) from None

    async def get_json(self, url: str, *, on_network: bool, headers=None) -> object:
        return await self.json("GET", url, on_network=on_network, headers=headers)

    async def json(self, method, url, *, on_network, headers=None, body=None) -> object:
        """A small JSON answer; a 4xx or 5xx, an oversized or a non-JSON body is a refusal."""
        async with self.open(method, url, on_network=on_network, headers=headers, json=body) as r:
            if r.status >= 400:
                raise EgressRefused(f"The provider answered HTTP {r.status}.")
            data = b""
            async for chunk in r.content.iter_any():  # read returns what is buffered, not the body
                data += chunk
                if len(data) > READ_LIMIT:
                    raise EgressRefused("The provider's answer was too large.")
            try:
                import json as _json

                return _json.loads(data)
            except ValueError:
                raise EgressRefused("The provider's answer was not JSON.") from None
