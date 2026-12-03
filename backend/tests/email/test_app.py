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
