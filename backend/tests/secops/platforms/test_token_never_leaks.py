"""The token appears in the auth header only: never in a URL, a log line, an error or a repr."""

import base64
import logging
from datetime import UTC, datetime

import httpx
import pytest

from omnikrux.secops.platforms import PlatformError, Repo
from omnikrux.secops.platforms.azure import AzureDevOps
from omnikrux.secops.platforms.github import GitHub
from omnikrux.secops.platforms.gitlab import GitLab

from .fakeweb import TOKEN

REPO = Repo("1", "a/b/c", "main", "sha", True, False, "https://x.example/a/b/c")
BASIC = base64.b64encode(f":{TOKEN}".encode()).decode()
MAKERS = [
    lambda t: GitHub(TOKEN, transport=t),
    lambda t: GitLab(TOKEN, transport=t),
    lambda t: AzureDevOps(TOKEN, "https://dev.azure.com/acme", transport=t),
]


@pytest.mark.parametrize("make", MAKERS)
@pytest.mark.parametrize("status", [401, 403, 404, 409, 429, 500, "network"])
async def test_nothing_leaks_on_any_call_or_error(make, status, caplog):
    caplog.set_level(logging.DEBUG)
    urls = []

    def hostile(request):
        urls.append(str(request.url))
        if status == "network":  # httpx errors may quote the address and more
            raise httpx.ConnectError(f"cannot connect {request.url} {TOKEN}", request=request)
        # A hostile server echoes the token back in its answer.
        return httpx.Response(status, json={"message": f"bad {TOKEN} {BASIC}"})

    p = make(httpx.MockTransport(hostile))
    texts = [repr(p), str(p)]
    calls = (
        p.repos,
        lambda: p.tree(REPO),
        lambda: p.read(REPO, "f"),
        lambda: p.can_write(REPO),
        lambda: p.open_fix(REPO, "b", "t", "b", {"f": "x"}),
        lambda: p.fix_state(REPO, "1"),
        lambda: p.settings(REPO),
        p.orgs,
        lambda: anext(p.runs(REPO, datetime(2026, 1, 1, tzinfo=UTC))),
    )
    failed = 0
    for call in calls:
        try:
            await call()
        except PlatformError as e:
            failed += 1
            texts += [str(e), repr(e), repr(e.args), repr(e.__cause__), repr(e.__context__)]
    await p.aclose()
    assert failed >= 6 and urls
    texts += [caplog.text, *urls]
    assert not [t for t in texts if TOKEN in t or BASIC in t]
