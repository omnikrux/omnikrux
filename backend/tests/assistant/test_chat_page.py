"""The chat page's backend (X201a): Just chat, private, files, replace, branch, shorten, search."""

import base64
import json

from sqlalchemy import func, select

from omnikrux.assistant import loop
from omnikrux.assistant.models import Conversation, Draft, File, Message, Usage
from tests.assistant.test_turns import (
    SCALE,
    events,
    kinds,
    provider,
    said,
    sent,
    serve,
)

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 40
URL = "/api/assistant/turns"


def file(name, data, kind=""):
    raw = data if isinstance(data, bytes) else data.encode()
    return {"name": name, "type": kind, "data": base64.b64encode(raw).decode()}


async def ask(client, pid, text="hi", model="fake-big", **extra):
    payload = {
        "text": text,
        "model_id": f"{pid}/{model}",
        "context": {"app": "kubernetes"},
        **extra,
    }
    return await client.post(URL, json=payload)


async def talk(client, pid, text="hi", model="fake-big", **extra):
    got = await ask(client, pid, text, model, **extra)
    assert got.status_code == 200, got.text
    return events(got.text)


async def count(asst, *tables):
    async with asst.state.sessionmaker() as s:
        return [await s.scalar(select(func.count()).select_from(t)) for t in tables]


async def fill(asst, person, n, text="line", model="x/fake-small"):
    """A chat of n alternating messages, stored as if the turns had happened."""
    async with asst.state.sessionmaker() as s:
        c = Conversation(id="c-long", person=person, title="Long")
        s.add(c)
        for i in range(n):
            s.add(Message(conversation_id=c.id, role="user" if i % 2 == 0 else "assistant",
                          text=f"{text} {i}", meta={"model_id": model}))  # fmt: skip
        await s.commit()
    return "c-long"


async def test_just_chat_sends_nothing_from_the_apps(asst, as_role):
    serve(asst)
    admin = await as_role()
    pid = await provider(asst, admin)
    await admin.put("/api/assistant/settings", json={"team_instructions": "Team says hi."})
    got = await talk(admin, pid, "Give me a pasta recipe", uses_apps=False)
    assert said(got).strip() and kinds(got)[-1] == "done"
    body = asst.llm.seen[-1]["body"]
    assert not body.get("tools") and "<data source" not in sent(asst)
    system = " ".join(m["content"] for m in body["messages"] if m["role"] == "system")
    assert "Team says hi." in system and "Uses my apps" in system
    assert "What the person has on screen" not in system and "docs_search" not in sent(asst)
    assert not [r for r in asst.hub.relayed]  # no pack, no read


async def test_uses_apps_is_saved_and_changes_in_the_middle(asst, as_role):
    serve(asst)
    admin = await as_role()
    pid = await provider(asst, admin)
    got = await talk(admin, pid, uses_apps=False)
    talk_id = got[-1][1]["conversation_id"]
    assert (await admin.get(f"/api/assistant/conversations/{talk_id}")).json()["uses_apps"] is False
    await talk(admin, pid, conversation_id=talk_id)  # back on: tools are offered again
    assert asst.llm.seen[-1]["body"]["tools"]
    assert (await admin.get(f"/api/assistant/conversations/{talk_id}")).json()["uses_apps"] is True


async def test_a_private_chat_leaves_nothing_but_usage(asst, as_role):
    serve(asst)
    admin = await as_role()
    pid = await provider(asst, admin)
    asst.llm.script = [{"calls": [{"name": "kubernetes__prepare_scale", "arguments": SCALE}]},
                       {"text": "Could not."}]  # fmt: skip
    got = await talk(admin, pid, private=True, files=[file("a.txt", "notes")],
                     earlier=[{"role": "user", "text": "before"},
                              {"role": "assistant", "text": "answer", "apps": []}])  # fmt: skip
    done = got[-1][1]
    assert done["conversation_id"] is None and done["message_id"] is None
    assert "proposal" not in kinds(got)
    assert not [r for r in asst.hub.relayed if r["method"] == "POST"]
    assert await count(asst, Conversation, Message, File, Draft) == [0, 0, 0, 0]
    assert (await count(asst, Usage))[0] >= 1
    assert "A private chat cannot prepare changes" in sent(asst)
    assert "before" in sent(asst)
    both = await ask(admin, pid, private=True, conversation_id="c1")
    assert both.status_code == 422


async def test_private_earlier_goes_through_the_consent_check(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    await talk(admin, pid, private=True,
               earlier=[{"role": "user", "text": "q"},
                        {"role": "assistant", "text": "Mail summary LEAK", "apps": ["email"]}])  # fmt: skip
    assert "Mail summary LEAK" not in sent(asst) and loop.LEFT_OUT in sent(asst)


async def test_a_refused_question_deletes_nothing(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin, cap_tokens=30)
    first = await talk(admin, pid, "one")
    talk_id = first[-1][1]["conversation_id"]
    detail = (await admin.get(f"/api/assistant/conversations/{talk_id}")).json()
    mine = detail["messages"][0]["id"]
    # past the cap: the replace and the edit are refused and the chat is as it was
    await talk(admin, pid, "two", conversation_id=talk_id)
    for extra in ({"replace_from": mine}, {}):
        refused = await ask(admin, pid, "three", conversation_id=talk_id, **extra)
        assert refused.status_code == 429
    after = (await admin.get(f"/api/assistant/conversations/{talk_id}")).json()
    assert [m["text"] for m in after["messages"] if m["role"] == "user"] == ["one", "two"]
    # a bad picture refuses too, before anything is written
    asst.llm.vision = {}
    await admin.patch(f"/api/assistant/providers/{pid}", json={"cap_tokens": 1000000})
    bad = await ask(admin, pid, "x", conversation_id=talk_id, replace_from=mine,
                    files=[file("n.pdf", b"%PDF-1.4")])  # fmt: skip
    assert bad.status_code == 422
    same = (await admin.get(f"/api/assistant/conversations/{talk_id}")).json()
    assert len(same["messages"]) == len(after["messages"])


async def test_replace_swaps_the_message_and_what_followed_but_keeps_applied(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    first = await talk(admin, pid, "one", files=[file("a.txt", "AAA"), file("b.txt", "BBB")])
    talk_id = first[-1][1]["conversation_id"]
    await talk(admin, pid, "two", conversation_id=talk_id)
    async with asst.state.sessionmaker() as s:
        s.add(Message(conversation_id=talk_id, role="applied", text="Scaled web", meta={}))
        await s.commit()
    detail = (await admin.get(f"/api/assistant/conversations/{talk_id}")).json()
    msg = detail["messages"][0]
    assert [f["name"] for f in msg["files"]] == ["a.txt", "b.txt"]
    keep = msg["files"][0]["id"]
    got = await talk(admin, pid, "one again", conversation_id=talk_id, replace_from=msg["id"],
                     keep_files=[keep])  # fmt: skip
    after = (await admin.get(f"/api/assistant/conversations/{talk_id}")).json()
    assert [(m["role"], m["text"]) for m in after["messages"]][:1] == [("applied", "Scaled web")]
    users = [m for m in after["messages"] if m["role"] == "user"]
    assert [m["text"] for m in users] == ["one again"]
    assert [f["name"] for f in users[0]["files"]] == ["a.txt"]
    assert got[-1][1]["user_message_id"] == users[0]["id"]
    assert (await count(asst, File)) == [1]
    # "two" no longer reaches the model
    assert "two" not in json.dumps(asst.llm.seen[-1]["body"]["messages"][1:-1])
    # a message that is not the person's own in this chat is not found
    assert (
        await ask(admin, pid, "z", conversation_id=talk_id, replace_from=99999)
    ).status_code == 404


async def test_other_peoples_chats_messages_and_files_are_not_found(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    got = await talk(admin, pid, "mine", files=[file("a.txt", "AAA")])
    talk_id = got[-1][1]["conversation_id"]
    mine = (await admin.get(f"/api/assistant/conversations/{talk_id}")).json()["messages"][0]
    bob = await as_role("operator", "u-bob")
    base = f"/api/assistant/conversations/{talk_id}"
    assert (await bob.get(base)).status_code == 404
    assert (await bob.patch(base, json={"favourite": True})).status_code == 404
    assert (await bob.post(f"{base}/branch", json={"message_id": mine["id"]})).status_code == 404
    assert (
        await bob.post(f"{base}/shorten", json={"model_id": f"{pid}/fake-big"})
    ).status_code == 404
    assert (await bob.get(f"/api/assistant/files/{mine['files'][0]['id']}")).status_code == 404
    assert (
        await ask(bob, pid, "x", conversation_id=talk_id, replace_from=mine["id"])
    ).status_code == 404
    ours = await admin.get(f"/api/assistant/files/{mine['files'][0]['id']}")
    assert ours.status_code == 200 and ours.content == b"AAA"
    assert ours.headers["x-content-type-options"] == "nosniff"
    assert ours.headers["content-security-policy"] == "sandbox"
    assert ours.headers["content-disposition"].startswith("attachment")


async def test_branch_copies_up_to_the_message_with_files_and_meta(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    first = await talk(admin, pid, "one", files=[file("a.txt", "AAA")])
    talk_id = first[-1][1]["conversation_id"]
    await talk(admin, pid, "two", conversation_id=talk_id)
    async with asst.state.sessionmaker() as s:
        s.add(Message(conversation_id=talk_id, role="applied", text="Scaled", meta={}))
        m = (
            (
                await s.execute(
                    select(Message).where(Message.role == "assistant").order_by(Message.id)
                )
            )
            .scalars()
            .first()
        )
        m.meta = {**m.meta, "apps": ["email"]}
        await s.commit()
    await admin.patch(f"/api/assistant/conversations/{talk_id}", json={"folder": "Work"})
    detail = (await admin.get(f"/api/assistant/conversations/{talk_id}")).json()
    upto = next(m for m in detail["messages"] if m["role"] == "assistant")["id"]
    made = await admin.post(
        f"/api/assistant/conversations/{talk_id}/branch", json={"message_id": upto}
    )
    assert made.status_code == 201
    copy = made.json()
    assert copy["title"].endswith(" (copy)") and copy["folder"] == "Work" and copy["id"] != talk_id
    got = (await admin.get(f"/api/assistant/conversations/{copy['id']}")).json()
    assert [m["role"] for m in got["messages"]] == ["user", "assistant"]  # no "two", no applied
    assert got["messages"][1]["meta"]["apps"] == ["email"]
    assert [f["name"] for f in got["messages"][0]["files"]] == ["a.txt"]
    assert got["messages"][0]["files"][0]["id"] != detail["messages"][0]["files"][0]["id"]
    # consent follows the copy: the answer built on mail does not reach this provider
    await talk(admin, pid, "next", conversation_id=copy["id"])
    assert loop.LEFT_OUT in sent(asst)
    applied = next(m for m in detail["messages"] if m["role"] == "applied")["id"]
    nope = await admin.post(
        f"/api/assistant/conversations/{talk_id}/branch", json={"message_id": applied}
    )
    assert nope.status_code == 404


async def test_consent_holds_through_history_and_summary(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    talk_id = await fill(asst, "u-ada", 10)
    async with asst.state.sessionmaker() as s:
        row = (
            (
                await s.execute(
                    select(Message).where(Message.role == "assistant").order_by(Message.id)
                )
            )
            .scalars()
            .first()
        )
        row.text, row.meta = "History LEAK", {"apps": ["email"]}
        await s.commit()
    asst.llm.script = [{"text": "Summary LEAK"}]
    done = await admin.post(f"/api/assistant/conversations/{talk_id}/shorten",
                            json={"model_id": f"{pid}/fake-big"})  # fmt: skip
    assert done.status_code == 200, done.text
    # the summary was written from a transcript where the mail answer was already left out
    assert "History LEAK" not in sent(asst)
    async with asst.state.sessionmaker() as s:
        c = await s.get(Conversation, talk_id)
        assert c.summary == "Summary LEAK" and c.summary_apps == ["email"]
    await talk(admin, pid, "go on", conversation_id=talk_id)
    body = json.dumps(asst.llm.seen[-1]["body"]["messages"])
    assert "Summary LEAK" not in body and loop.LEFT_OUT in body
    assert "History LEAK" not in body


async def test_a_long_chat_on_a_small_context_meters_shortens_and_stays_readable(asst, as_role):
    asst.llm.context = {"fake-small": 2000}
    admin = await as_role()
    pid = await provider(asst, admin, kind="ollama")
    talk_id = await fill(asst, "u-ada", 60, model=f"{pid}/fake-small")
    base = f"/api/assistant/conversations/{talk_id}"
    before = (await admin.get(base)).json()
    assert before["room"]["percent"] == 100 and before["room"]["context"] == 2000
    asst.llm.script = [{"text": "The short version."}]
    made = await admin.post(f"{base}/shorten", json={"model_id": f"{pid}/fake-small"})
    assert made.status_code == 200, made.text
    after = (await admin.get(base)).json()
    assert after["room"]["percent"] < 100 and after["summary_upto"] == made.json()["summary_upto"]
    assert len(after["messages"]) == 60  # the old messages stay readable
    assert made.json()["room"] == after["room"]
    await talk(admin, pid, "next", model="fake-small", conversation_id=talk_id)
    body = asst.llm.seen[-1]["body"]["messages"]
    summary = [m for m in body if "The short version." in json.dumps(m)]
    assert (
        len(summary) == 1
        and summary[0]["role"] == "assistant"
        and "<data source" in summary[0]["content"]
    )
    assert "line 0" not in json.dumps(body)  # before the summary: not sent
    again = await admin.post(f"{base}/shorten", json={"model_id": f"{pid}/fake-small"})
    assert again.status_code == 409 and again.json()["detail"]["code"] == "nothing_to_shorten"
    # shortening counts as usage
    assert (await count(asst, Usage))[0] >= 1


async def test_a_replaced_message_inside_the_summary_drops_it(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    talk_id = await fill(asst, "u-ada", 12)
    base = f"/api/assistant/conversations/{talk_id}"
    assert (
        await admin.post(f"{base}/shorten", json={"model_id": f"{pid}/fake-big"})
    ).status_code == 200
    first = (await admin.get(base)).json()["messages"][0]["id"]
    await talk(admin, pid, "again", conversation_id=talk_id, replace_from=first)
    got = (await admin.get(base)).json()
    assert got["summary_upto"] is None and [m["text"] for m in got["messages"]][-2] == "again"


async def test_pictures_and_text_files_reach_the_model_in_its_form(asst, as_role):
    asst.llm.vision = {"fake-big": True}
    admin = await as_role()
    pid = await provider(asst, admin, kind="ollama")
    chats = lambda: [s for s in asst.llm.seen if s["path"].endswith("completions")]
    await talk(admin, pid, "look", files=[file("p.png", PNG, "text/html"),
                                          file("a.log", "line <script>x</script>")])  # fmt: skip
    content = asst.llm.seen[-1]["body"]["messages"][-1]["content"]
    assert content[1]["image_url"]["url"].startswith("data:image/png;base64,")
    assert '<data source="a.log"' in content[0]["text"] and "<script>" not in content[0]["text"]
    asst.llm.vision = {}
    other = await provider(asst, admin, kind="ollama", name="Two")
    refused = await ask(admin, other, "look", files=[file("p.png", PNG)])
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "no_pictures"
    assert "cannot look at pictures" in refused.json()["detail"]["message"]
    assert len(chats()) == 1  # nothing was sent


async def test_a_picture_goes_to_an_openai_style_model_that_may_not_see(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)  # not known: it is sent
    await talk(admin, pid, "look", files=[file("p.png", PNG)])
    assert asst.llm.seen[-1]["body"]["messages"][-1]["content"][1]["type"] == "image_url"


async def test_files_are_checked_by_their_bytes_and_limits(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    pdf = await ask(admin, pid, files=[file("a.txt", b"%PDF-1.7 x")])
    assert pdf.status_code == 422 and "PDF files cannot be read yet" in pdf.text
    binary = await ask(admin, pid, files=[file("a.txt", b"abc\x00def")])
    assert binary.status_code == 422 and binary.json()["detail"]["code"] == "file_refused"
    many = await ask(admin, pid, files=[file(f"{i}.txt", "x") for i in range(6)])
    assert many.status_code == 422
    big = await ask(admin, pid, files=[file("a.txt", "x" * (5 * 1024 * 1024 + 1))])
    assert big.status_code == 413 and big.json()["detail"]["code"] == "too_large"
    pair = [file(f"{i}.txt", "x" * (4 * 1024 * 1024)) for i in range(3)]
    assert (await ask(admin, pid, files=pair)).status_code == 413
    svg = await talk(admin, pid, files=[file("a.svg", "<svg onload=x>")])  # text, never a picture
    assert kinds(svg)[-1] == "done"
    sent_text = asst.llm.seen[-1]["body"]["messages"][-1]["content"]
    assert isinstance(sent_text, str) and "&lt;svg" in sent_text or "\\u003c" in sent_text
    cut = await talk(admin, pid, files=[file("big.txt", "y" * 150_000)])
    assert cut[-1][1]["notes"] == ["big.txt: Only the first part was sent."]


async def test_the_store_is_capped_per_person(asst, as_role, monkeypatch):
    from omnikrux.assistant import files

    monkeypatch.setattr(files, "STORE_MAX", 10)
    admin = await as_role()
    pid = await provider(asst, admin)
    await talk(admin, pid, files=[file("a.txt", "12345678")])
    full = await ask(admin, pid, files=[file("b.txt", "12345678")])
    assert full.status_code == 422 and "Delete old chats" in full.text


async def test_one_answer_runs_per_chat(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    talk_id = (await talk(admin, pid))[-1][1]["conversation_id"]
    loop.BUSY.add(talk_id)
    try:
        busy = await ask(admin, pid, conversation_id=talk_id)
        assert busy.status_code == 409 and busy.json()["detail"]["code"] == "chat_busy"
        shorten = await admin.post(f"/api/assistant/conversations/{talk_id}/shorten",
                                   json={"model_id": f"{pid}/fake-big"})  # fmt: skip
        assert shorten.status_code == 409
    finally:
        loop.BUSY.discard(talk_id)
    assert not loop.BUSY
    await talk(admin, pid, conversation_id=talk_id)
    assert not loop.BUSY


async def test_the_message_alone_must_fit_the_model(asst, as_role):
    asst.llm.context = {"fake-small": 2000}
    admin = await as_role()
    pid = await provider(asst, admin, kind="ollama")
    big = await ask(admin, pid, "x" * 7000, "fake-small")
    assert big.status_code == 413 and big.json()["detail"]["code"] == "too_large"


async def test_done_carries_the_ids_and_the_room(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    got = await talk(admin, pid)
    done = got[-1][1]
    assert (
        done["message_id"]
        and done["user_message_id"]
        and done["message_id"] != done["user_message_id"]
    )
    assert (
        set(done["room"]) == {"percent", "tokens", "context"} and 0 < done["room"]["percent"] <= 100
    )


async def test_patch_list_and_search(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    a = (await talk(admin, pid, "100% sure about_it"))[-1][1]["conversation_id"]
    b = (await talk(admin, pid, "plain words"))[-1][1]["conversation_id"]
    stamp = (await admin.get("/api/assistant/conversations")).json()
    old = {c["id"]: c["updated_at"] for c in stamp}
    got = await admin.patch(f"/api/assistant/conversations/{a}",
                            json={"favourite": True, "folder": "Work", "archived": True, "uses_apps": False})  # fmt: skip
    assert got.json()["favourite"] and got.json()["folder"] == "Work" and got.json()["archived"]
    assert got.json()["updated_at"] == old[a]
    out = await admin.patch(f"/api/assistant/conversations/{a}", json={"folder": None})
    assert out.json()["folder"] is None and out.json()["favourite"] is True
    listed = {c["id"]: c for c in (await admin.get("/api/assistant/conversations")).json()}
    assert listed[a]["archived"] and listed[a]["uses_apps"] is False and b in listed
    found = (await admin.get("/api/assistant/conversations", params={"q": "100%"})).json()
    assert [c["id"] for c in found] == [a]
    assert [
        c["id"]
        for c in (await admin.get("/api/assistant/conversations", params={"q": "_it"})).json()
    ] == [a]
    assert (await admin.get("/api/assistant/conversations", params={"q": "100_"})).json() == []
    assert (
        await admin.get("/api/assistant/conversations", params={"q": "x" * 101})
    ).status_code == 422
    assert (
        await admin.patch(f"/api/assistant/conversations/{a}", json={"folder": "x" * 61})
    ).status_code == 422
    await talk(admin, pid, "back", conversation_id=a)  # a new message brings it back
    assert not (await admin.get(f"/api/assistant/conversations/{a}")).json()["archived"]


async def test_delete_removes_the_files_and_purge_follows_retention(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    talk_id = (await talk(admin, pid, files=[file("a.txt", "A")]))[-1][1]["conversation_id"]
    assert (await count(asst, File)) == [1]
    assert (await admin.delete(f"/api/assistant/conversations/{talk_id}")).status_code == 204
    assert (await count(asst, File)) == [0]
    await talk(admin, pid, files=[file("a.txt", "A")])
    from datetime import timedelta

    later = asst.state.clock() + timedelta(days=31)
    asst.state.clock = lambda: later
    assert (await admin.get("/api/assistant/conversations")).json() == []
    assert (await count(asst, File)) == [0]


async def test_the_model_list_says_context_and_pictures(asst, as_role):
    asst.llm.vision = {"fake-big": True}
    admin = await as_role()
    made = (await admin.post("/api/assistant/providers", json={
        "kind": "ollama", "name": "O", "base_url": asst.llm_url, "scope": "team",
        "on_network": True})).json()  # fmt: skip
    rows = {m["id"]: m for m in made["models"]}
    assert rows["fake-big"]["pictures"] is True and rows["fake-small"]["pictures"] is False
    assert "context" in rows["fake-big"]


async def test_a0006_keeps_the_chats_and_goes_back(tmp_path):
    from alembic import command
    from alembic.config import Config
    from sqlalchemy import create_engine, inspect, text

    from omnikrux.db import ASSISTANT_CHAIN, upgrade_chain

    engine = create_engine(f"sqlite:///{tmp_path / 'a.db'}")
    with engine.begin() as conn:
        upgrade_chain(conn, ASSISTANT_CHAIN, "a0005")
        conn.execute(
            text(
                "INSERT INTO assistant_conversations (id, person, title, created_at, "
                "updated_at) VALUES ('c1', 'u-ada', 'Old chat', '2026-12-01', '2026-12-01')"
            )
        )
        conn.execute(
            text(
                "INSERT INTO assistant_messages (conversation_id, role, text, meta, created_at) "
                "VALUES ('c1', 'user', 'hello', '{}', '2026-12-01')"
            )
        )
        upgrade_chain(conn, ASSISTANT_CHAIN)
        row = conn.execute(
            text(
                "SELECT favourite, archived, uses_apps, folder, summary, summary_upto "
                "FROM assistant_conversations"
            )
        ).one()
        assert tuple(row) == (0, 0, 1, None, None, None)
        assert "assistant_files" in inspect(conn).get_table_names()
        config = Config()
        config.set_main_option("script_location", str(ASSISTANT_CHAIN))
        config.attributes["connection"] = conn
        command.downgrade(config, "a0005")
        assert "assistant_files" not in inspect(conn).get_table_names()
        assert "favourite" not in {
            c["name"] for c in inspect(conn).get_columns("assistant_conversations")
        }
        assert (
            conn.execute(text("SELECT title FROM assistant_conversations")).scalar() == "Old chat"
        )
        assert conn.execute(text("SELECT text FROM assistant_messages")).scalar() == "hello"
    engine.dispose()


async def test_a_follow_up_keeps_the_apps_of_the_answers_it_repeats(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    talk_id = await fill(asst, "u-ada", 4)
    async with asst.state.sessionmaker() as s:
        row = (
            (await s.execute(select(Message).where(Message.role == "assistant"))).scalars().first()
        )
        row.meta = {"apps": ["kubernetes"]}
        await s.commit()
    got = await talk(admin, pid, "shorter", conversation_id=talk_id)
    done = got[-1][1]
    assert done["apps"] == ["kubernetes"]  # the browser sends it back for a private chat
    assert done["room"]["tokens"] > 0


async def test_files_of_earlier_private_messages_count_only_by_size(asst, as_role):
    admin = await as_role()
    pid = await provider(asst, admin)
    three = [file(f"{n}.txt", "a") for n in "abc"]
    earlier = [{"role": "user", "text": "one", "files": three}, {"role": "assistant", "text": "ok"},
               {"role": "user", "text": "two", "files": three}]  # fmt: skip
    got = await ask(admin, pid, "next", private=True, earlier=earlier)
    assert got.status_code == 200, got.text


async def test_a_message_that_leaves_no_room_beside_the_rules_deletes_nothing(asst, as_role):
    asst.llm.context = {"fake-small": 2000}
    admin = await as_role()
    pid = await provider(asst, admin, kind="ollama")
    talk_id = await fill(asst, "u-ada", 6, model=f"{pid}/fake-small")
    detail = (await admin.get(f"/api/assistant/conversations/{talk_id}")).json()
    first = detail["messages"][0]["id"]
    big = "word " * 1100  # fits alone, not beside the rules
    refused = await ask(admin, pid, big, "fake-small", conversation_id=talk_id, replace_from=first)
    assert refused.status_code == 413
    after = (await admin.get(f"/api/assistant/conversations/{talk_id}")).json()
    assert len(after["messages"]) == 6
    assert loop.BUSY == set() and loop.RUNNING == {}


async def test_shorten_waits_for_the_chat_and_trims_what_cannot_fit(asst, as_role):
    asst.llm.context = {"fake-small": 2000}
    admin = await as_role()
    pid = await provider(asst, admin, kind="ollama")
    talk_id = await fill(asst, "u-ada", 60, text="x" * 300, model=f"{pid}/fake-small")
    base = f"/api/assistant/conversations/{talk_id}/shorten"
    loop.BUSY.add(talk_id)
    try:
        busy = await admin.post(base, json={"model_id": f"{pid}/fake-small"})
        assert busy.status_code == 409
    finally:
        loop.BUSY.discard(talk_id)
    asst.llm.script = [{"text": "Short."}]
    made = await admin.post(base, json={"model_id": f"{pid}/fake-small"})
    assert made.status_code == 200, made.text
    assert loop.BUSY == set() and loop.RUNNING == {}
