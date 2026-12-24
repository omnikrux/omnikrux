import asyncio
import time

import pytest
from sqlalchemy import delete, select

from omnikrux.email import mail
from omnikrux.email.models import HeaderRow
from omnikrux.email.providers import Endpoints
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.signin import as_person

ADDRESS = "ops@northwind.example.com"

HTML_MAIL = (
    b"From: Ana <ana@example.com>\r\nTo: ops@northwind.example.com\r\nSubject: Quote\r\n"
    b"Date: Wed, 02 Dec 2026 09:00:00 +0000\r\nMIME-Version: 1.0\r\n"
    b'Content-Type: multipart/mixed; boundary="B"\r\n\r\n--B\r\n'
    b'Content-Type: text/html\r\n\r\n<p>Hello</p><img src="https://x.example.com/p.png">\r\n'
    b"--B\r\nContent-Type: application/pdf\r\n"
    b'Content-Disposition: attachment; filename="quote.pdf"\r\n'
    b"Content-Transfer-Encoding: base64\r\n\r\nSGVsbG8=\r\n--B--\r\n"
)


@pytest.fixture
async def graph_app(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        client.graph = graph
        yield client


async def synced(client):
    await client.email.state.sync.sync_account("acc_1")
    return (await client.get("/api/email/conversations")).json()["conversations"]


async def cached(client):
    async with client.email.state.sessionmaker() as session:
        return (await session.scalars(select(HeaderRow))).all()


async def test_open_thread_marks_read(graph_app):
    mid = graph_app.graph.add(_raw=HTML_MAIL)
    (row,) = await synced(graph_app)
    assert row["unread"]
    answer = (await graph_app.get(f"/api/email/threads/acc_1/{row['thread_id']}")).json()
    message = answer["messages"][0]
    assert message["blocked_images"] == 1 and "http" not in message["html"]
    assert message["attachments"] == [
        {"part": 2, "filename": "quote.pdf", "size": 5, "content_type": "application/pdf"}
    ]
    assert graph_app.graph.messages[mid]["isRead"] is False  # SA-26: a GET changes nothing
    assert (await cached(graph_app))[0].unread
    read = await graph_app.post(
        "/api/email/threads-read", json={"account_id": "acc_1", "thread_id": row["thread_id"]}
    )
    assert read.status_code == 200 and read.json() == {"done": 1}
    assert not (await cached(graph_app))[0].unread
    for _ in range(50):  # the server is told in the background
        if graph_app.graph.messages[mid]["isRead"]:
            break
        await asyncio.sleep(0.05)
    assert graph_app.graph.messages[mid]["isRead"] is True
    shown = (
        await graph_app.get(f"/api/email/threads/acc_1/{row['thread_id']}", params={"images": mid})
    ).json()
    assert shown["messages"][0]["blocked_images"] == 0
    assert "https://x.example.com/p.png" in shown["messages"][0]["html"]


async def test_attachment_served_sandboxed(graph_app):
    mid = graph_app.graph.add(_raw=HTML_MAIL)
    await synced(graph_app)
    response = await graph_app.get(f"/api/email/messages/acc_1/{mid}/parts/2")
    assert response.content == b"Hello"
    assert response.headers["content-disposition"].startswith("attachment")
    assert response.headers["content-security-policy"] == "sandbox"
    assert (await graph_app.get(f"/api/email/messages/acc_1/{mid}/parts/9")).status_code == 404


async def test_trash_audited_without_content(graph_app, fake_hub):
    mid = graph_app.graph.add(subject="Secret plans")
    await synced(graph_app)
    answer = await graph_app.post(
        "/api/email/messages/actions",
        json={"account_id": "acc_1", "message_ids": [mid], "action": "trash"},
    )
    assert answer.json() == {"done": 1}
    (record,) = fake_hub.audits
    assert record["action"] == "mail_trash" and record["app"] == "email"
    assert record["details"] == {"account": ADDRESS, "messages": 1}
    assert "Secret" not in str(record)
    assert fake_hub.audit_finishes[0][1]["outcome"] == "succeeded"


async def test_trash_refused_when_audit_cannot_be_written(graph_app, fake_hub):
    mid = graph_app.graph.add()
    await synced(graph_app)
    fake_hub.audit_refuses = True
    answer = await graph_app.post(
        "/api/email/messages/actions",
        json={"account_id": "acc_1", "message_ids": [mid], "action": "trash"},
    )
    assert answer.status_code == 503 and answer.json()["detail"]["code"] == "audit_unavailable"
    assert not any(path.endswith("/move") for _, path in graph_app.graph.requests)
    assert len(await cached(graph_app)) == 1


async def test_actions_change_cache_after_provider(graph_app):
    mid = graph_app.graph.add()
    await synced(graph_app)
    post = lambda action, **extra: graph_app.post(
        "/api/email/messages/actions",
        json={"account_id": "acc_1", "message_ids": [mid], "action": action, **extra},
    )
    assert (await post("read")).json() == {"done": 1}
    assert graph_app.graph.messages[mid]["isRead"] is True
    assert (await cached(graph_app))[0].unread is False
    await post("flag")
    assert (await cached(graph_app))[0].flagged is True
    graph_app.graph.fail_with = 500
    failed = await post("unflag")
    assert failed.status_code == 502 and failed.json()["detail"]["code"] == "provider_unreachable"
    assert (await cached(graph_app))[0].flagged is True  # the cache followed the provider
    graph_app.graph.fail_with = None
    await post("archive")
    assert await cached(graph_app) == []
    assert graph_app.graph.messages[f"{mid}-moved"]["_folder"] == "f-archive"


async def test_delete_and_missing_folders(graph_app, fake_hub):
    mid = graph_app.graph.add()
    await synced(graph_app)
    body = {"account_id": "acc_1", "message_ids": [mid]}
    gone = await graph_app.post(
        "/api/email/messages/actions", json={**body, "action": "move", "folder_id": "nope"}
    )
    assert gone.status_code == 409
    done = await graph_app.post("/api/email/messages/actions", json={**body, "action": "delete"})
    assert done.json() == {"done": 1} and fake_hub.audits[0]["action"] == "mail_delete"
    assert mid not in graph_app.graph.messages


NL = "\r\n"


def many_parts(count: int) -> bytes:
    html = "<p>" + "x" * 270_000 + "".join(f'<img src="cid:c{i}">' for i in range(0, count, 500))
    body = f"--B{NL}Content-Type: text/html{NL}{NL}{html}{NL}"
    body += "".join(
        f"--B{NL}Content-Type: image/png{NL}Content-ID: <c{i}>{NL}"
        f'Content-Disposition: inline; filename="a{i}.png"{NL}{NL}AAAA{NL}'
        for i in range(count)
    )
    head = f"From: a@example.com{NL}MIME-Version: 1.0{NL}"
    head += f'Content-Type: multipart/related; boundary="B"{NL}{NL}'
    return (head + body + f"--B--{NL}").encode()


def nested(depth: int) -> bytes:
    text = f"From: a@example.com{NL}MIME-Version: 1.0{NL}"
    text += "".join(
        f'Content-Type: multipart/mixed; boundary="b{i}"{NL}{NL}--b{i}{NL}' for i in range(depth)
    )
    text += f"Content-Type: text/plain{NL}{NL}hi{NL}"
    text += "".join(f"--b{i}--{NL}" for i in reversed(range(depth)))
    return text.encode()


def read(raw: bytes) -> dict:
    return mail.read_message(raw, account_id="a", message_id="m", allow_images=False)


def test_crafted_mime_is_refused_quickly():
    """SA-8: a mail with very many parts or very deep nesting is a per-message error, fast."""
    started = time.monotonic()
    wide = read(many_parts(20_000))
    assert time.monotonic() - started < 1
    deep = read(nested(3_000))
    assert wide["error"] and deep["error"] and wide["html"] is None and deep["text"] is None
    bare_cr = read(many_parts(20_000).replace(b"\r\n", b"\r"))  # the parser ends lines at a CR too
    assert time.monotonic() - started < 2 and bare_cr["error"]
    ordinary = read(many_parts(300))  # a large but real mail still reads, with its inline pictures
    assert ordinary["error"] is None and len(ordinary["attachments"]) == 299
    assert read(nested(150))["text"].strip() == "hi"


async def test_thread_with_a_crafted_mail_still_opens(graph_app):
    graph_app.graph.add(_raw=HTML_MAIL)
    bad = graph_app.graph.add(_raw=nested(3_000))
    rows = await synced(graph_app)
    for row in rows:
        got = await graph_app.get(f"/api/email/threads/acc_1/{row['thread_id']}")
        assert got.status_code == 200
        for message in got.json()["messages"]:
            assert bool(message["error"]) == (message["message_id"] == bad)
    part = await graph_app.get(f"/api/email/messages/acc_1/{bad}/parts/1")
    assert part.status_code == 404


def test_attachment_size_comes_from_the_base64_text():
    shown = mail.read_message(
        HTML_MAIL, account_id="a", message_id="m", allow_images=False, own_addr=""
    )
    assert shown["attachments"][0]["size"] == 5 and shown["bcc"] == []
    unreadable = mail.read_message(
        b"Content-Type: multipart/mixed; boundary=B\r\n\r\n" + b"--B\r\n" * 2000,
        account_id="a",
        message_id="m",
        allow_images=False,
    )
    assert unreadable["bcc"] == []


async def test_a_thread_lists_bcc_and_shows_images_of_every_listed_message(graph_app):
    raw = HTML_MAIL.replace(b"Subject: Quote", b"Subject: Quote\r\nBcc: boss@example.com")
    a = graph_app.graph.add(_raw=raw, conversationId="c1")
    b = graph_app.graph.add(_raw=raw, conversationId="c1")
    await synced(graph_app)
    plain = await graph_app.get("/api/email/threads/acc_1/c1")
    assert [m["blocked_images"] for m in plain.json()["messages"]] == [1, 1]
    assert plain.json()["messages"][0]["bcc"] == ["boss@example.com"]
    both = await graph_app.get("/api/email/threads/acc_1/c1", params=[("images", a), ("images", b)])
    assert [m["blocked_images"] for m in both.json()["messages"]] == [0, 0]
    one = await graph_app.get("/api/email/threads/acc_1/c1", params={"images": a})
    assert sorted(m["blocked_images"] for m in one.json()["messages"]) == [0, 1]


def test_text_of_a_crlf_mail_keeps_the_signature_line():
    # a reopened draft finds its signature by "\n-- \n": with CRLF it was added a second time
    raw = b"From: a@example.com\r\nContent-Type: text/plain\r\n\r\nHi\r\n\r\n-- \r\nSig\r\n"
    shown = mail.read_message(raw, account_id="acc_1", message_id="m", allow_images=False)
    assert shown["text"] == "Hi\n\n-- \nSig\n"


async def test_a_viewer_opening_a_shared_mailbox_marks_nothing_read(graph_app, fake_hub):
    graph_app.graph.add(subject="Shared")
    (row,) = await synced(graph_app)
    body = {"account_id": "acc_1", "thread_id": row["thread_id"]}
    viewer = as_person("email", "viewer")
    fake_hub.accounts[0]["mine"] = False  # shared with this person by its owner
    assert (await graph_app.post("/api/email/threads-read", json=body, headers=viewer)).json() == {
        "done": 0
    }
    assert (await cached(graph_app))[0].unread
    fake_hub.accounts[0]["mine"] = True  # their own mailbox still marks read
    assert (await graph_app.post("/api/email/threads-read", json=body, headers=viewer)).json() == {
        "done": 1
    }


async def test_an_operator_on_a_shared_mailbox_still_marks_read(graph_app, fake_hub):
    graph_app.graph.add(subject="Shared")
    (row,) = await synced(graph_app)
    body = {"account_id": "acc_1", "thread_id": row["thread_id"]}
    fake_hub.accounts[0]["mine"] = False
    assert (
        await graph_app.post(
            "/api/email/threads-read", json=body, headers=as_person("email", "operator")
        )
    ).json() == {"done": 1}


def test_a_body_the_library_cannot_read_says_so():
    raw = b"From: a@example.com\r\nContent-Type: ]*0/;..*0*\r\n\r\nBody\r\n"
    out = mail.read_message(raw, account_id="a", message_id="m", allow_images=False)
    assert out["error"] is None and out["text"].strip() == "Body"


async def test_a_deleted_mail_does_not_block_its_conversation(graph_app):
    keep = graph_app.graph.add(conversationId="c-one")
    gone = graph_app.graph.add(conversationId="c-one")
    await synced(graph_app)
    graph_app.graph.delete(gone)  # deleted on the phone; the local row is still there
    answer = await graph_app.get("/api/email/threads/acc_1/c-one")
    assert answer.status_code == 200, answer.text
    assert [m["message_id"] for m in answer.json()["messages"]] == [keep]
    assert [r.message_id for r in await cached(graph_app)] == [keep]


async def test_an_old_search_hit_is_read_with_its_conversation(graph_app):
    newer = graph_app.graph.add(conversationId="c-two")
    older = graph_app.graph.add(conversationId="c-two")
    await synced(graph_app)
    async with graph_app.email.state.sessionmaker() as session, session.begin():
        await session.execute(delete(HeaderRow).where(HeaderRow.message_id == older))
    answer = await graph_app.get("/api/email/threads/acc_1/c-two", params={"ids": older})
    assert {m["message_id"] for m in answer.json()["messages"]} == {newer, older}


async def test_a_partly_moved_batch_keeps_the_mails_that_stayed(graph_app):
    kept = graph_app.graph.add("inbox")
    moved = graph_app.graph.add("inbox")
    stuck = graph_app.graph.add("inbox")
    await synced(graph_app)
    graph_app.graph.fail_ids.add(stuck)
    answer = await graph_app.post(
        "/api/email/messages/actions",
        json={"account_id": "acc_1", "message_ids": [moved, stuck], "action": "trash"},
    )
    assert answer.status_code == 502 and answer.json()["detail"]["code"] == "partly_moved"
    assert "1 of 2" in answer.json()["detail"]["message"]
    assert {row.message_id for row in await cached(graph_app)} == {kept, stuck}


def test_a_huge_content_header_is_cut_and_a_broken_one_keeps_its_fields():
    many = ", ".join(f"a{i}@example.com" for i in range(1000))
    raw = f"To: {many}\r\nContent-Disposition: inline; x={'a' * 20_000}\r\n\r\nhi".encode()
    msg = mail.parse(raw)
    assert len(msg["Content-Disposition"]) < 10_010  # the library may add quotes
    assert len(mail.addresses(msg, "To")) == 1000
    raw_broken = b"Content-Disposition: " + b"(" * 5000 + b"\r\n\r\nhi"
    broken = mail.parse(raw_broken)
    assert not broken.get_content_disposition()
    shown = mail.read_message(raw_broken, account_id="acc_1", message_id="m1", allow_images=False)
    assert shown
