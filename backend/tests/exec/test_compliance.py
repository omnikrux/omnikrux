"""With compliance mode on, a shell asks a reason; a node shell pod's also needs Admin."""

from omnikrux.security.identity import SCOPE_KEY, Grant, Identity
from tests.exec.test_audit import app, fake_channel, records, start  # noqa: F401
from tests.exec.test_debug import node_shell
from tests.exec.test_session import BrowserSocket
from tests.logs.test_stream import pod

NODE_POD = "omnikrux-node-shell-abcde"


def switch(app_, on: bool) -> None:
    async def compliance_on() -> bool:
        return on

    app_.state.compliance_on = compliance_on


def socket(app_, role: str, cluster_id: str) -> BrowserSocket:
    ws = BrowserSocket(app_)
    grant = Grant(role, "kubernetes", cluster=cluster_id)
    ws.scope = {SCOPE_KEY: Identity("user", "p1", "Pat", "pat@example.test", "sso", (grant,))}
    return ws


async def test_a_shell_without_a_reason_is_refused(app, fake_api, fake_channel):  # noqa: F811
    switch(app[0], True)
    fake_api.pods[("demo", "web-a")] = pod("web-a")
    for reason in (None, "  "):
        ws = BrowserSocket(app[0])
        await start(app, ws, "web-a", reason=reason)
        assert ws.closed == (4422, None), ws.sent
    assert await records(app) == []


async def test_a_shell_keeps_its_reason(app, fake_api, fake_channel):  # noqa: F811
    switch(app[0], True)
    fake_api.pods[("demo", "web-a")] = pod("web-a")
    ws = BrowserSocket(app[0])
    handler = start(app, ws, "web-a", reason=" debug a crash ")
    ws.leave()
    await handler
    [record] = await records(app)
    assert record.details["reason"] == "debug a crash"


async def test_a_node_shell_pod_needs_admin(app, fake_api, fake_channel):  # noqa: F811
    switch(app[0], True)
    fake_api.pods[("default", NODE_POD)] = node_shell()
    ws = socket(app[0], "operator", app[1])
    params = {"reason": "why"}
    await start(app, ws, NODE_POD, namespace="default", **params)
    assert ws.closed == (4403, None) and "Admin" in ws.sent[0]["message"], ws.sent
    assert await records(app) == []


async def test_without_compliance_a_node_shell(app, fake_api, fake_channel):  # noqa: F811
    switch(app[0], False)
    fake_api.pods[("default", NODE_POD)] = node_shell()
    ws = BrowserSocket(app[0])
    grant = Grant("operator", "kubernetes", cluster=app[1], namespace="default")
    ws.scope = {SCOPE_KEY: Identity("user", "p1", "Pat", "pat@example.test", "sso", (grant,))}
    await start(app, ws, NODE_POD, namespace="default")
    assert ws.closed == (4403, None), ws.sent
    ws = socket(app[0], "operator", app[1])
    handler = start(app, ws, NODE_POD, namespace="default")
    ws.leave()
    await handler
    assert len(await records(app)) == 1
    fake_api.pods[("default", NODE_POD)] = pod(NODE_POD)  # its label taken off
    ws = BrowserSocket(app[0])
    ws.scope = {SCOPE_KEY: Identity("user", "p1", "Pat", "pat@example.test", "sso", (grant,))}
    await start(app, ws, NODE_POD, namespace="default")
    assert ws.closed == (4403, None), ws.sent
