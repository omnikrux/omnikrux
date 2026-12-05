"""The shared blocklist: cloud metadata addresses stay refused in every spelling."""

import pytest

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
