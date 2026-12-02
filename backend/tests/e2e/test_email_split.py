"""Email next to the real hub. It needs the hub's accounts routes (X8), so it skips until they
exist on this branch."""

import aiohttp
import pytest

from tests.hub.split import split


def hub_has_accounts() -> bool:
    from omnikrux.hub import internal

    return any(getattr(r, "path", "") == "/internal/accounts" for r in internal.router.routes)


@pytest.mark.skipif(not hub_has_accounts(), reason="waits for X8: the hub's accounts routes")
async def test_email_registers_and_is_served(tmp_path):
    async with split(tmp_path, apps=("email",)) as s, aiohttp.ClientSession() as http:
        async with http.get(f"{s.public}/api/hub/apps") as r:
            body = await r.json()
        assert [(a["id"], a["state"]) for a in body["apps"]] == [("email", "running")]
        async with http.get(f"{s.public}/api/email/accounts") as r:
            assert r.status == 200
