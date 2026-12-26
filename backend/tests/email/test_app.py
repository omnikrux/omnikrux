import asyncio
import time

import httpx
import pytest
from sqlalchemy import inspect

from omnikrux.db import EMAIL_CHAIN, init_db, make_engine
from omnikrux.hub import KNOWN_APPS


async def test_health_and_join_key(email_app):
    assert (await email_app.get("/api/health")).status_code == 200
    bare = httpx.AsyncClient(transport=email_app._transport, base_url="http://testserver")
    assert (await bare.get("/api/email/accounts")).status_code == 401


async def test_migrations_create_email_tables_only(tmp_path):
    engine = make_engine(f"sqlite+aiosqlite:///{tmp_path}/e.db")
    await init_db(engine, (EMAIL_CHAIN,))
    async with engine.connect() as conn:
        tables = set(await conn.run_sync(lambda c: inspect(c).get_table_names()))
    await engine.dispose()
    assert tables == {
        "email_folder",
        "email_header",
        "email_sync",
        "email_template",
        "email_signature",
        "email_invite_answer",
        "email_invite_fact",
        "email_sender",
        "email_claim",
        "email_job",
        "alembic_version_email",
    }


@pytest.mark.skip("waits for X8: AppIdentity.needs")
async def test_heartbeat_declares_needs(email_app, fake_hub):
    for _ in range(50):
        if fake_hub.heartbeats:
            break
        await asyncio.sleep(0.05)
    beat = fake_hub.heartbeats[0]
    assert beat["id"] == "email"
    assert beat["prefixes"] == ["/api/email"]
    assert beat["needs"] == ["mail.read", "mail.send", "calendar"]


async def test_heartbeat_registers(email_app, fake_hub):
    for _ in range(50):
        if fake_hub.heartbeats:
            break
        await asyncio.sleep(0.05)
    assert fake_hub.heartbeats[0]["id"] == "email"
    assert fake_hub.heartbeats[0]["prefixes"] == ["/api/email"]


async def test_forget_answers_204_fast(email_app):
    started = time.monotonic()
    answer = await email_app.post("/internal/accounts/acc_1/forget")
    assert answer.status_code == 204
    assert time.monotonic() - started < 3


def test_hub_knows_email():
    assert KNOWN_APPS["email"] == "Email"


async def _signatures(app) -> set[str]:
    from sqlalchemy import select

    from omnikrux.email.models import SignatureRow

    async with app.email.state.sessionmaker() as session:
        return set((await session.execute(select(SignatureRow.account_id))).scalars())


async def test_start_forgets_accounts_the_hub_removed_while_away(
    start_email, fake_hub, monkeypatch
):
    """The hub asks once; an app that was down then catches up from the hub's list (CA-158)."""
    from omnikrux.email import app as email_app
    from omnikrux.email.models import SignatureRow
    from tests.email.fakehub import account

    monkeypatch.setattr(email_app, "HUB_RETRY_SECONDS", 0.05)
    fake_hub.accounts += [
        account("acc_kept", "microsoft", "ana@example.com"),
        account("acc_gone", "google", "bo@example.com"),
    ]
    async with start_email() as first, first.email.state.sessionmaker() as session:
        session.add_all([SignatureRow(account_id=i, text="Hi") for i in ("acc_kept", "acc_gone")])
        await session.commit()
    del fake_hub.accounts[1]
    fake_hub.down = True  # the hub can't answer yet: nothing is dropped on a guess
    async with start_email() as second:
        await asyncio.sleep(0.2)
        assert await _signatures(second) == {"acc_kept", "acc_gone"}
        fake_hub.down = False
        for _ in range(100):
            if await _signatures(second) == {"acc_kept"}:
                break
            await asyncio.sleep(0.05)
        assert await _signatures(second) == {"acc_kept"}
