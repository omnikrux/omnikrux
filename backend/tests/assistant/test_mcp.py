"""MCP (D30): a personal token's agent gets the packs as tools, limited by its switches; reads are
masked like a turn's; a change is only ever a draft."""

import asyncio
from contextlib import AsyncExitStack

import httpx
import pytest
import pytest_asyncio
from sqlalchemy import select

from omnikrux.assistant.models import Connection, Draft
from omnikrux.security.identity import HEADER, Grant, Identity
from tests.assistant.conftest import KEY
from tests.assistant.test_turns import SCALE, serve

pytestmark = pytest.mark.asyncio


def token(role: str | None = "operator", owner: str = "u-ada", token_id: str = "t-1") -> dict:
    grants = (Grant(role, "assistant"),) if role else ()
    who = Identity("token", token_id, "laptop agent", f"token:{token_id}", "token", grants,
                   owner=owner)  # fmt: skip
    return {HEADER: who.encode()}


@pytest_asyncio.fixture
async def agent(asst):
    """A client calling with a personal token, as the hub sends it on."""
    async with AsyncExitStack() as stack:

        def make(**who) -> httpx.AsyncClient:
            client = httpx.AsyncClient(base_url=asst.base, timeout=30,
                                       headers={"X-OmniKrux-Join-Key": KEY, **token(**who)})  # fmt: skip
            stack.push_async_callback(client.aclose)
            return client

        yield make


async def rpc(client, method: str, params: dict | None = None, mid=1):
    r = await client.post("/api/assistant/mcp",
                          json={"jsonrpc": "2.0", "id": mid, "method": method,
                                "params": params or {}})  # fmt: skip
    return r


async def names(client) -> set[str]:
    r = await rpc(client, "tools/list")
    assert r.status_code == 200, r.text
    return {t["name"] for t in r.json()["result"]["tools"]}


async def switches(asst, groups: list[str], token_id="t-1", person="u-ada") -> None:
    async with asst.state.sessionmaker() as session:
        row = await session.get(Connection, (token_id, person))
        row.groups = groups
        await session.commit()


async def test_initialize_names_the_client_and_the_rules(asst, agent):
    client = agent()
    r = await rpc(
        client,
        "initialize",
        {"protocolVersion": "2025-06-18", "clientInfo": {"name": "Desk\x07 Agent", "version": "1"}},
    )
    body = r.json()["result"]
    assert body["protocolVersion"] == "2025-06-18"
    assert body["serverInfo"]["name"] == "omnikrux"
    assert "never look for another way around a change" in body["instructions"].replace("\n", " ")
    assert (await rpc(client, "initialize", {"protocolVersion": "1999-01-01"})).json()[
        "result"]["protocolVersion"] == "2025-11-25"  # fmt: skip
    async with asst.state.sessionmaker() as session:
        row = await session.get(Connection, ("t-1", "u-ada"))
    assert row.client == "Desk Agent"  # control characters dropped, the first name kept
    assert "read:email" not in row.groups and "changes" not in row.groups


async def test_protocol_edges(asst, agent):
    client = agent()
    note = await client.post(
        "/api/assistant/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"}
    )
    assert note.status_code == 202
    assert (await client.get("/api/assistant/mcp")).status_code == 405
    bad = await client.post("/api/assistant/mcp", content=b"{not json")
    assert bad.status_code == 400 and bad.json()["error"]["code"] == -32700
    assert (await rpc(client, "resources/list")).json()["error"]["code"] == -32601
    assert (await rpc(client, "ping")).json()["result"] == {}
    big = await client.post("/api/assistant/mcp", content=b" " * 300_000)
    assert big.status_code == 413
    deep = await client.post("/api/assistant/mcp", content=b"[" * 200_000)
    assert deep.status_code == 400 and deep.json()["error"]["code"] == -32700
    odd = await rpc(client, "initialize", {"clientInfo": "not an object"})
    assert odd.status_code == 200 and "result" in odd.json()


async def test_only_a_token_with_the_assistant_grant(asst, agent, as_role):
    assert (await rpc(agent(role=None), "ping")).status_code == 403
    person = await as_role("admin")
    r = await rpc(person, "ping")
    assert r.status_code == 403 and r.json()["detail"]["code"] == "token_only"


async def test_a_token_reaches_the_assistant_through_mcp_only(asst, agent):
    # its switches hold only there: no conversations, drafts, instructions or turns
    client = agent()
    for method, path in [("GET", "/conversations"), ("GET", "/proposals"), ("PUT", "/me"),
                         ("POST", "/turns"), ("GET", "/providers")]:  # fmt: skip
        r = await client.request(method, f"/api/assistant{path}", json={})
        assert r.status_code == 403 and r.json()["detail"]["code"] == "person_only", path
    assert (await rpc(client, "ping")).status_code == 200


async def test_switched_off_tools_are_not_listed_and_refused(asst, agent):
    serve(asst)
    client = agent()
    listed = await names(client)
    assert {"kubernetes__read_deployment", "secops__read_siem"} <= listed
    assert not any(n.startswith("email__") for n in listed)  # mail is off by default
    assert not any("__prepare_" in n for n in listed)  # changes off by default
    await switches(asst, ["read:secops"])
    assert not any(n.startswith("kubernetes__") for n in await names(client))
    r = await rpc(
        client,
        "tools/call",
        {"name": "kubernetes__read_deployment", "arguments": {"cluster": "c1", "name": "web"}},
    )
    assert r.status_code == 403 and r.json()["error"]["code"] == -32001
    off = await rpc(client, "tools/call", {"name": "kubernetes__prepare_scale", "arguments": SCALE})
    assert off.status_code == 403
    assert not any(c["path"].startswith("/api/kubernetes/clusters") for c in asst.hub.relayed)
    unknown = await rpc(client, "tools/call", {"name": "secops__nope", "arguments": {}})
    assert unknown.json()["error"]["code"] == -32602


async def test_a_read_is_masked_and_the_identity_goes_as_sent(asst, agent):
    serve(asst)
    sent = token()
    client = agent()
    r = await rpc(
        client,
        "tools/call",
        {"name": "kubernetes__read_deployment", "arguments": {"cluster": "c1", "name": "web"}},
    )
    text = r.json()["result"]["content"][0]["text"]
    assert "<data" in text and "hunter2-LEAK" not in text and "[hidden: secret]" in text
    secret = await rpc(
        client,
        "tools/call",
        {"name": "kubernetes__read_secret", "arguments": {"cluster": "c1", "name": "db"}},
    )
    assert "c2VjcmV0LUxFQUs=" not in secret.text
    relayed = [c for c in asst.hub.relayed if c["path"].endswith("/deployments/web")]
    assert relayed and relayed[0]["headers"][HEADER.lower()] == sent[HEADER]


async def test_a_change_is_only_a_draft_from_the_client(asst, agent):
    serve(asst)
    client = agent()
    await rpc(client, "initialize", {"clientInfo": {"name": "Desk Agent"}})
    await switches(asst, ["read:kubernetes", "changes"])
    assert "kubernetes__prepare_scale" in await names(client)
    r = await rpc(client, "tools/call", {"name": "kubernetes__prepare_scale", "arguments": SCALE})
    assert "Nothing changed" in r.json()["result"]["content"][0]["text"]
    posts = [c for c in asst.hub.relayed if c["method"] == "POST"]
    assert [c["path"] for c in posts] == ["/api/actions/plan"]  # planned, never applied
    async with asst.state.sessionmaker() as session:
        draft = (await session.scalars(select(Draft))).one()
    assert draft.person == "u-ada" and draft.source == "Desk Agent"
    assert draft.prepared_after[0]["source"] == "Desk Agent (your own agent)"
    assert draft.conversation_id is None
    asst.hub.answers[("kubernetes", "POST", "/api/actions/plan")] = (409, {"detail": "busy"})
    refused = await rpc(
        client, "tools/call", {"name": "kubernetes__prepare_scale", "arguments": SCALE}
    )
    assert refused.json()["result"]["isError"] is True


async def test_a_viewer_token_gets_no_change_tools(asst, agent):
    serve(asst)
    client = agent(role="viewer")
    await rpc(client, "ping")
    await switches(asst, ["read:kubernetes", "changes"])
    assert not any("__prepare_" in n for n in await names(client))
    r = await rpc(client, "tools/call", {"name": "kubernetes__prepare_scale", "arguments": SCALE})
    assert r.status_code == 403


async def test_switches_are_the_persons_own(asst, agent, as_role):
    serve(asst)
    ada = await as_role("viewer", "u-ada")
    r = await ada.put(
        "/api/assistant/connections/t-1", json={"client": "Desk", "groups": ["read:kubernetes"]}
    )
    assert r.status_code == 200 and r.json()["groups"] == ["read:kubernetes"]
    assert asst.hub.audit[-1]["action"] == "assistant_connection_change"
    client = agent()
    assert {n.split("__")[0] for n in await names(client)} == {
        "kubernetes",
        "docs_read",
        "docs_search",
    }
    listed = (await ada.get("/api/assistant/connections")).json()
    assert listed[0]["name"] == "laptop agent"  # the token's own name once it called
    # a token can never change its own switches
    own = await client.put(
        "/api/assistant/connections/t-1",
        json={"client": "x", "groups": ["read:kubernetes", "changes"]},
    )
    assert own.status_code == 403
    # a row someone else made for this token id never counts
    bob = await as_role("viewer", "u-bob")
    await bob.put("/api/assistant/connections/t-2", json={"client": "x", "groups": ["changes"]})
    other = agent(token_id="t-2")
    assert not any("__prepare_" in n for n in await names(other))
    assert [c["token_id"] for c in (await bob.get("/api/assistant/connections")).json()] == ["t-2"]
    assert {c["token_id"] for c in (await ada.get("/api/assistant/connections")).json()} == {
        "t-1", "t-2"}  # fmt: skip
    bad = await ada.put("/api/assistant/connections/t-1", json={"client": "x", "groups": ["all"]})
    assert bad.status_code == 422
    assert (await ada.delete("/api/assistant/connections/t-1")).status_code == 204
    assert [c["token_id"] for c in (await ada.get("/api/assistant/connections")).json()] == ["t-2"]


async def test_a_token_made_through_my_tokens_reaches_mcp(asst, agent, tmp_path):
    """The hub's own identity for a person's token, as it sends it on: Viewer gets no changes."""
    from tests.hub.conftest import _hub
    from tests.hub.test_my_tokens import person

    serve(asst)
    hubs = _hub(tmp_path / "hub", signed_in=True)  # kept: closing the generator stops the hub
    hub = next(hubs)
    uid = person(hub, "ada", Grant("viewer", "assistant"))
    made = hub.post("/api/hub/my-tokens", json={"name": "desk", "expires_in_days": 7}).json()
    who = hub.run(hub.app.state.people.token_identity(made["token"])).for_app("assistant")
    assert (who.kind, who.owner) == ("token", uid)
    client = httpx.AsyncClient(base_url=asst.base, timeout=30,
                               headers={"X-OmniKrux-Join-Key": KEY, HEADER: who.encode()})  # fmt: skip
    async with client:
        await rpc(client, "ping")
        await switches(asst, ["read:kubernetes", "changes"], token_id=who.id, person=who.owner)
        listed = await names(client)
        assert any(n.startswith("kubernetes__") for n in listed)
        assert not any("__prepare_" in n for n in listed)
    hubs.close()


async def test_draft_cap_holds_under_parallel_calls(asst, agent, monkeypatch):
    from omnikrux.assistant import loop

    monkeypatch.setattr(loop, "MAX_DRAFTS", 2)
    serve(asst)
    client = agent()
    await rpc(client, "ping")
    await switches(asst, ["read:kubernetes", "changes"])
    call = {"name": "kubernetes__prepare_scale", "arguments": SCALE}
    got = await asyncio.gather(*[rpc(client, "tools/call", call, mid=i) for i in range(8)])
    async with asst.state.sessionmaker() as session:
        assert len((await session.scalars(select(Draft))).all()) == 2
    said = [r.json()["result"]["content"][0]["text"] for r in got]
    assert sum("changes already wait" in t for t in said) == 6


async def test_failed_read_sets_is_error_and_old_protocol_is_refused(asst, agent):
    serve(asst)
    client = agent()
    asst.hub.answers[("kubernetes", "GET", "/api/kubernetes/clusters/c1/deployments/web")] = (
        503, {"detail": "down"})  # fmt: skip
    r = await rpc(
        client,
        "tools/call",
        {"name": "kubernetes__read_deployment", "arguments": {"cluster": "c1", "name": "web"}},
    )
    assert r.json()["result"]["isError"] is True
    old = await rpc(client, "initialize", {"protocolVersion": "2025-03-26"})
    assert old.json()["result"]["protocolVersion"] == "2025-11-25"
