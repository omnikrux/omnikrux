"""The OmniKrux guides as two read tools: search finds the right page, read has limits, a person
with no app access can ask, and an agent over MCP gets them read only."""

import re

import pytest

from omnikrux.assistant import docs
from omnikrux.assistant.loop import BASE_RULES
from tests.assistant.test_mcp import agent, names, rpc, switches  # noqa: F401
from tests.assistant.test_turns import events, provider, said

pytestmark = pytest.mark.asyncio

# question -> pages any of which is acceptable; one must be among the first 3 results
QUESTIONS = [
    ("How do I link my SIEM?", {"security"}),
    ("How do I add a cluster?", {"getting-started"}),
    ("I forgot my password", {"sign-in"}),
    ("How do I link Wazuh?", {"security"}),
    ("How do I restore a backup?", {"compliance/backup-and-restore"}),
    ("How do I reset a password?", {"sign-in"}),
    ("How do I silence an alert?", {"monitoring/alerts"}),
    ("How do I connect Ollama?", {"assistant"}),
    ("How do I connect my own agent over MCP?", {"assistant"}),
    ("How do I back up OmniKrux?", {"compliance/backup-and-restore"}),
    ("How do I set up a project in Monitoring?", {"monitoring/set-up-a-project"}),
    ("How do I invite someone?", {"sign-in"}),
    ("How do I export a dashboard?", {"monitoring/export-and-import"}),
    ("How do I add an email account?", {"email"}),
    ("How do I install Prometheus and Grafana?", {"monitoring/installing-the-tools"}),
    ("Where is the audit log?", {"compliance/audit-log", "audit-and-settings"}),
    ("How do I turn on two-factor sign in?",
     {"compliance/hardening", "compliance/process", "sign-in"}),
    ("How do I start a port-forward to a pod?", {"kubernetes"}),
]  # fmt: skip


@pytest.mark.parametrize(("question", "pages"), QUESTIONS)
async def test_the_right_page_is_in_the_first_three(question, pages):
    top = [r["id"].split("#")[0] for r in docs.search(question)[:3]]
    assert pages & set(top), top


async def test_every_section_has_its_own_id_and_the_site_anchor():
    ids = [s.id for s in docs.sections()]
    assert len(ids) == len(set(ids))
    assert docs.slug("The Security app's checks") == "the-security-apps-checks"
    assert docs.slug("Contact points and OmniKrux\u2019s own Alertmanager") == (
        "contact-points-and-omnikruxs-own-alertmanager"
    )
    # a `# comment` inside a code block is no heading: the restore steps after it stay reachable
    assert not [s for s in ids if "restore-yaml" in s]
    assert "# restore.yaml" in docs.read("compliance/backup-and-restore#with-helm")["text"]


async def test_the_copied_guides_hold_no_relative_link():
    for path in docs.GUIDES.rglob("*.md"):
        text = path.read_text(encoding="utf-8")
        assert not re.findall(r"\]\((?!https?:|mailto:|#)", text), path.name


async def test_search_and_read_limits():
    full, small = docs.search("alert"), docs.search("alert", small=True)
    assert len(full) == 5 and len(small) == 3
    assert all(len(r["text"]) <= docs.FULL[2] for r in full)
    assert all(len(r["text"]) <= docs.SMALL[2] for r in small)
    assert docs.search("the of and") == []
    big = max(docs.sections(), key=lambda s: len(s.text))
    assert len(docs.read(big.id)["text"]) <= docs.FULL[1]
    assert len(docs.read(big.id, small=True)["text"]) <= docs.SMALL[1]
    assert docs.read("no/such#section") is None
    assert docs.read(big.id)["link"].startswith("https://omnikrux.com/docs/user/")


async def test_the_prompt_sends_questions_to_the_guides():
    assert BASE_RULES.startswith("You are the OmniKrux assistant")
    assert "docs_search" in BASE_RULES and "never invent a button" in BASE_RULES


async def test_a_model_without_tools_is_not_told_to_call_one(asst, as_role):
    from tests.assistant.test_turns import serve, turn

    serve(asst)
    admin = await as_role()
    pid = await provider(asst, admin)
    await admin.put(
        f"/api/assistant/providers/{pid}/models/fake-small/override", json={"tools": "none"}
    )
    await turn(admin, f"{pid}/fake-small")
    system = asst.llm.seen[-1]["body"]["messages"][0]["content"]
    assert system.startswith("You are the OmniKrux assistant") and "docs_search" not in system


async def test_a_person_with_no_app_access_asks_the_guides(asst, as_role):
    admin = await as_role()  # the fake hub has no packs: no app tools at all
    pid = await provider(asst, admin)
    asst.llm.script = [
        {"calls": [{"name": "docs_search", "arguments": {"query": "link my SIEM"}}]},
        {"text": "Open Security."},
    ]
    answer = await admin.post(
        "/api/assistant/turns",
        json={
            "text": "How do I link my SIEM?",
            "model_id": f"{pid}/fake-big",
            "context": {"app": "hub"},
        },
    )
    got = events(answer.text)
    tool = next(d for k, d in got if k == "tool")
    assert tool["name"] == "docs_search" and tool["read_from"] == "the OmniKrux documentation"
    assert said(got).strip() == "Open Security."
    offered = {t["function"]["name"] for t in asst.llm.seen[-2]["body"]["tools"]}
    assert {"docs_search", "docs_read"} <= offered
    result = next(m for m in asst.llm.seen[-1]["body"]["messages"] if m["role"] == "tool")
    assert "https://omnikrux.com/docs/user/security" in result["content"]
    assert all(r["path"].endswith("/pack") for r in asst.hub.relayed)  # no app was read


async def test_an_agent_over_mcp_reads_the_guides_with_every_switch_off(asst, agent):  # noqa: F811
    client = agent()
    await names(client)  # the connection exists
    await switches(asst, [])
    assert {"docs_search", "docs_read"} <= await names(client)
    r = await rpc(
        client, "tools/call", {"name": "docs_search", "arguments": {"query": "silence an alert"}}
    )
    body = r.json()["result"]
    assert body["isError"] is False and "monitoring/alerts#silences" in body["content"][0]["text"]
    r = await rpc(client, "tools/call", {"name": "docs_read", "arguments": {"id": "nope"}})
    assert r.json()["result"]["isError"] is True
    r = await rpc(client, "tools/call", {"name": "docs_read", "arguments": {"query": "x"}})
    assert "Unknown arguments" in r.json()["result"]["content"][0]["text"]
    assert r.json()["result"]["isError"] is True  # a bad call is not an answer
