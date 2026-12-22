"""Addresses OmniKrux never connects to for a host a user typed: link-local ones and the cloud
metadata services, which hand out the machine's cloud credentials. Private networks stay
allowed (mail servers and receivers on a LAN, Proton Bridge on this machine)."""

import asyncio
import ipaddress

REFUSED = "OmniKrux doesn't connect to link-local or cloud metadata addresses."
_BLOCKED = tuple(
    ipaddress.ip_network(net)
    for net in (
        "169.254.0.0/16",
        "fe80::/10",
        "fd00:ec2::254/128",
        "100.100.100.200/32",
        "64:ff9b::a9fe:a9fe/128",
        "::a9fe:0/112",
    )
)


def is_blocked_ip(text: str) -> bool:
    try:
        ip = ipaddress.ip_address(text.strip("[]").split("%", 1)[0])
    except ValueError:
        return False
    if isinstance(ip, ipaddress.IPv6Address) and ip.ipv4_mapped is not None:
        ip = ip.ipv4_mapped
    return any(ip in net for net in _BLOCKED)


def loopback_hint(host: str) -> str:
    """In a container 127.0.0.1 is OmniKrux itself: the words that say what to type instead, or ""."""
    from omnikrux.config import get_settings

    name = host.lower().strip("[]")
    try:
        loopback = ipaddress.ip_address(name).is_loopback
    except ValueError:
        loopback = name == "localhost" or name.endswith(".localhost")
    if not loopback or not get_settings().in_container:
        return ""
    return (
        f" {host} is OmniKrux's own container, not this computer: "
        "to reach this computer, use host.docker.internal."
    )


class Blocked(Exception):
    """The host is, or resolves to, a blocked address."""

    def __init__(self) -> None:
        super().__init__(REFUSED)


async def _addresses(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    return [str(info[4][0]) for info in infos]


async def is_blocked(host: str) -> bool:
    """True when `host` is, or resolves to, a blocked address.

    shortcut: checked before connecting, so a name that changes its answer between the check
    and the connect (DNS rebinding) is not caught; use `pinned` where the caller can connect to
    an address."""
    if is_blocked_ip(host):
        return True
    try:
        return any(is_blocked_ip(address) for address in await _addresses(host))
    except (OSError, UnicodeError, ValueError):
        return False  # an unknown name: the connection itself reports it


async def pinned(host: str) -> list[str]:
    """The addresses to connect to for `host`, in order: looked up once and checked, so the name
    can't answer differently at connect time (DNS rebinding). Try them in turn (`localhost` gives
    ::1 first while many local servers listen on 127.0.0.1 only) and keep `host` for TLS.

    `Blocked` when any address is blocked; `OSError` when the name doesn't resolve (connecting
    anyway would look it up a second time, which is the rebinding this prevents)."""
    if is_blocked_ip(host):
        raise Blocked
    try:  # an address written out comes back as it is, with no DNS query
        addresses = await _addresses(host)
    except (UnicodeError, ValueError) as exc:
        raise OSError(f"{host} is not a valid host name") from exc
    if not addresses:
        raise OSError(f"{host} does not resolve to an address")
    if any(is_blocked_ip(address) for address in addresses):
        raise Blocked
    return addresses
