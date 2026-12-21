"""The shared blocklist: cloud metadata addresses stay refused in every spelling."""

import pytest

from omnikrux import blocked_hosts
from omnikrux.blocked_hosts import is_blocked_ip


@pytest.mark.parametrize(
    "ip",
    [
        "169.254.169.254",
        "::ffff:169.254.169.254",
        "64:ff9b::a9fe:a9fe",  # NAT64 form of the metadata address
        "::a9fe:a9fe",  # IPv4-compatible form
    ],
)
def test_metadata_address_is_blocked_in_every_form(ip):
    assert is_blocked_ip(ip)


def test_an_ordinary_address_is_not_blocked():
    assert not is_blocked_ip("93.184.216.34")


def _answers(*replies):
    """A resolver that gives each reply in turn and counts the lookups."""
    calls = []

    async def lookup(host):
        calls.append(host)
        reply = replies[min(len(calls), len(replies)) - 1]
        if isinstance(reply, Exception):
            raise reply
        return reply

    return lookup, calls


async def test_pinned_address_literal_is_itself():
    assert await blocked_hosts.pinned("127.0.0.1") == ["127.0.0.1"]
    assert await blocked_hosts.pinned("::1") == ["::1"]
    with pytest.raises(blocked_hosts.Blocked):
        await blocked_hosts.pinned("169.254.169.254")


async def test_pinned_name_gives_every_checked_address_in_order(monkeypatch):
    lookup, calls = _answers(["203.0.113.5", "203.0.113.6"])
    monkeypatch.setattr(blocked_hosts, "_addresses", lookup)
    assert await blocked_hosts.pinned("mail.example.com") == ["203.0.113.5", "203.0.113.6"]
    assert calls == ["mail.example.com"]


async def test_pinned_refuses_when_any_address_is_blocked(monkeypatch):
    lookup, _ = _answers(["203.0.113.5", "169.254.169.254"])
    monkeypatch.setattr(blocked_hosts, "_addresses", lookup)
    with pytest.raises(blocked_hosts.Blocked) as got:
        await blocked_hosts.pinned("mail.example.com")
    assert str(got.value) == blocked_hosts.REFUSED


@pytest.mark.parametrize("reply", [OSError("no such name"), UnicodeError("bad"), []])
async def test_pinned_unknown_name_is_not_connected_to(monkeypatch, reply):
    lookup, _ = _answers(reply)
    monkeypatch.setattr(blocked_hosts, "_addresses", lookup)
    with pytest.raises(OSError):
        await blocked_hosts.pinned("nowhere.example.com")
