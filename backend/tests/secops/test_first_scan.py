"""A live scan that could not reach an app runs again soon by itself (X191b)."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import select

from omnikrux.secops import scanner
from omnikrux.secops.models import Scan
from tests.secops.conftest import settled
from tests.secops.test_clusters import serve_cluster

BOOT = datetime(2026, 1, 1, tzinfo=UTC)


@pytest.fixture
async def booted(sec, app_for):
    """A fresh install with one cluster, the Kubernetes app not yet registered with the hub."""
    client = await app_for()
    serve_cluster(sec, [])
    sec.hub.infra = {}
    sec.hub.kube_error = (404, "app_not_installed")
    return client


async def tick_at(sec, minutes: int) -> int:
    """The scheduled tick at so many minutes after the start; how many live scans there are."""
    sec.state.clock = lambda: BOOT + timedelta(minutes=minutes)
    await scanner.tick(sec.state)
    await asyncio.gather(*sec.state.scans.values())
    async with sec.state.sessionmaker() as session:
        query = select(Scan.id).where(Scan.connection_id == scanner.IMAGES)
        return len((await session.scalars(query)).all())


async def unread(client) -> list:
    return (await client.get("/api/secops/clusters")).json()["partial"]


async def test_the_second_try_reads_the_app_that_was_not_up(sec, booted):
    assert await tick_at(sec, 0) == 1
    assert await unread(booted)
    assert await tick_at(sec, 1) == 1
    sec.hub.kube_error = None
    assert await tick_at(sec, 2) == 2
    assert not await unread(booted)
    assert await tick_at(sec, 60) == 2


async def test_it_stops_after_the_last_try_and_keeps_the_daily_rhythm(sec, booted):
    sec.hub.kube_error = (503, "app_not_responding")
    for minutes, scans in [(0, 1), (1, 1), (2, 2), (11, 2), (12, 3), (42, 4), (600, 4), (1481, 4)]:
        assert await tick_at(sec, minutes) == scans, minutes
    assert await tick_at(sec, 1482) == 5  # the next day, with its own tries
    assert await tick_at(sec, 1484) == 6


async def test_scan_now_works_in_between(sec, booted):
    await tick_at(sec, 0)

    async def scan_now(minutes):
        sec.state.clock = lambda: BOOT + timedelta(minutes=minutes)
        answer = await booted.post("/api/secops/scans", json={})
        assert answer.status_code == 202, answer.text
        await settled(booted, answer.json()["scans"][0]["id"])

    await scan_now(1)  # still down: the automatic try stays
    assert await tick_at(sec, 2) == 3
    sec.hub.kube_error = None
    await scan_now(3)  # read: nothing left to retry
    assert await tick_at(sec, 60) == 4


async def test_a_real_refusal_is_not_retried(sec, booted):
    sec.hub.kube_error = (403, "forbidden")
    assert await tick_at(sec, 0) == 1
    assert await tick_at(sec, 2) == 1


async def test_the_screen_learns_what_scan_now_would_accept(sec, app_for):
    client = await app_for("viewer")

    async def state():
        return (await client.get("/api/secops/scans")).json()

    assert await state() == {"can_scan": False, "live": None}
    sec.hub.identity = {"accounts": [{"id": "a1"}]}
    assert (await state())["can_scan"]
    sec.hub.identity = None
    serve_cluster(sec, [])
    assert (await state())["can_scan"]
    await tick_at(sec, 0)
    assert (await state())["live"]["state"] == "done"
