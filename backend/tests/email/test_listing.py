import time
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import event

from omnikrux.email.models import FolderRow, HeaderRow
from tests.email.fakehub import account

ADDRESS = "ops@northwind.example.com"


@pytest.fixture
async def seeded(start_email, fake_hub):
    async with start_email() as client:
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        start = datetime(2026, 12, 1, tzinfo=UTC).replace(tzinfo=None)
        async with client.email.state.sessionmaker() as session, session.begin():
            session.add(
                FolderRow(
                    account_id="acc_1", folder_id="inbox", name="Inbox", role="inbox", parent=None
                )
            )
            session.add_all(
                HeaderRow(
                    account_id="acc_1", folder_id="inbox", message_id=f"m{n}",
                    thread_id=f"t{n // 2}", from_name="a", from_addr="a@x", to_count=1,
                    subject="s", sent_at=start - timedelta(minutes=n), unread=n % 2 == 0,
                    flagged=False, has_attachment=False, invite=False, labels=[],
                )
                for n in range(20000)
            )  # fmt: skip
        yield client


async def test_the_list_reads_one_page_of_threads_not_every_row(seeded):
    loaded = 0
    engine = seeded.email.state.sessionmaker.kw["bind"].sync_engine

    def count(conn, cursor, statement, parameters, context, many):
        nonlocal loaded
        if statement.lstrip().upper().startswith("SELECT") and "email_header" in statement:
            loaded += 1

    event.listen(engine, "before_cursor_execute", count)
    started = time.monotonic()
    first = (await seeded.get("/api/email/conversations")).json()
    assert time.monotonic() - started < 2
    assert len(first["conversations"]) == 50 and first["next"]
    assert loaded <= 2 and first["conversations"][0]["count"] == 2
    second = (await seeded.get("/api/email/conversations", params={"before": first["next"]})).json()
    assert len(second["conversations"]) == 50
    assert not {c["thread_id"] for c in first["conversations"]} & {
        c["thread_id"] for c in second["conversations"]
    }
    unread = (await seeded.get("/api/email/conversations", params={"filter": "unread"})).json()
    assert all(c["unread"] for c in unread["conversations"])
    assert [c["count"] for c in unread["conversations"]][:3] == [1, 1, 1]


async def test_equal_times_at_a_page_edge_are_never_skipped(start_email, fake_hub):
    async with start_email() as client:
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        same = datetime(2026, 12, 1, tzinfo=UTC).replace(tzinfo=None)
        async with client.email.state.sessionmaker() as session, session.begin():
            session.add(
                FolderRow(
                    account_id="acc_1", folder_id="inbox", name="Inbox", role="inbox", parent=None
                )
            )
            session.add_all(
                HeaderRow(
                    account_id="acc_1", folder_id="inbox", message_id=f"m{n}", thread_id=f"t{n:03}",
                    from_name="a", from_addr="a@x", to_count=1, subject="s", sent_at=same,
                    unread=False, flagged=False, has_attachment=False, invite=False, labels=[],
                )
                for n in range(120)
            )  # fmt: skip
        seen, before = [], None
        while True:
            params = {"before": before} if before else {}
            page = (await client.get("/api/email/conversations", params=params)).json()
            seen += [c["thread_id"] for c in page["conversations"]]
            before = page["next"]
            if not before:
                break
        assert sorted(seen) == [f"t{n:03}" for n in range(120)] and len(seen) == 120
