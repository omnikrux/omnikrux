import re

from omnikrux.appkit_assistant import pack_path, validate_pack
from omnikrux.email.assistant_pack import PACK
from omnikrux.email.providers import Endpoints
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.email.test_mail import ADDRESS, HTML_MAIL, synced


async def test_the_pack_is_valid_served_and_every_tool_is_a_get_route(email_app):
    pack = validate_pack(PACK)
    assert len(pack.changes) == 7 and pack.related is None
    served = {
        re.sub(r"\{[^}]+\}", "{}", p)
        for p, ops in email_app.email.openapi()["paths"].items()
        if "get" in ops
    }
    for tool in pack.tools:
        assert re.sub(r"\{[^}]+\}", "{}", tool.path) in served, tool.path
    posts = {
        re.sub(r"\{[^}]+\}", "{}", p)
        for p, ops in email_app.email.openapi()["paths"].items()
        if "post" in ops
    }
    for change in pack.changes:
        assert re.sub(r"\{[^}]+\}", "{}", change.plan.path) in posts, change.kind
    assert (await email_app.get(pack_path("email"))).json() == PACK


async def test_lists_carry_no_text_and_only_the_thread_tool_returns_it(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url, gmail="http://127.0.0.1:1")) as client,
    ):
        fake_hub.accounts += [
            account("acc_1", "microsoft", ADDRESS),
            account("acc_2", "google", "ana@example.com"),
        ]
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        fake_hub.credentials["ana@example.com"] = oauth_creds("google", "ana@example.com")
        graph.add(_raw=HTML_MAIL, subject="Quote")
        (row,) = await synced(client)
        listed = (await client.get("/api/email/conversations")).json()
        searched = (await client.get("/api/email/search", params={"q": "quote"})).json()
        for answer in (listed, searched):
            assert (
                "html" not in str(answer["conversations"])
                and "text" not in answer["conversations"][0]
            )
        assert isinstance(listed["partial"], list)
        assert [p["name"] for p in searched["partial"]] == ["ana@example.com"]
        got = (
            await client.get(
                "/api/email/assistant/thread",
                params={"account": "acc_1", "thread_id": row["thread_id"]},
            )
        ).json()
        (message,) = got["messages"]
        assert "text" in message and "html" not in message and got["partial"] == []
        assert (
            await client.get(
                "/api/email/assistant/thread", params={"account": "nope", "thread_id": "x"}
            )
        ).status_code == 404
        assert message["text"], "an HTML-only mail still has text"


async def test_thread_last_must_be_positive(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url, gmail="http://127.0.0.1:1")) as client,
    ):
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        graph.add(_raw=HTML_MAIL, subject="Quote")
        (row,) = await synced(client)
        url = f"/api/email/threads/acc_1/{row['thread_id']}"
        for bad in ("-1", "0", "201"):
            assert (await client.get(url, params={"last": bad})).status_code == 422
        assert (await client.get(url, params={"last": "1"})).status_code == 200
