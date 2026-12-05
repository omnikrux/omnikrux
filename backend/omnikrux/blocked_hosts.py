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


async def _addresses(host: str) -> list[str]:
    infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    return [str(info[4][0]) for info in infos]


async def is_blocked(host: str) -> bool:
    """True when `host` is, or resolves to, a blocked address.

    shortcut: checked before connecting, so a name that changes its answer between the check
    and the connect (DNS rebinding) is not caught; pin the resolved address if that matters."""
    if is_blocked_ip(host):
        return True
    try:
        return any(is_blocked_ip(address) for address in await _addresses(host))
    except (OSError, UnicodeError, ValueError):
        return False  # an unknown name: the connection itself reports it
