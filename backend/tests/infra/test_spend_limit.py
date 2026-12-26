"""The spending limit: how much is used, one notice per step and month, and no notice that holds
a name or an amount."""

import asyncio
from datetime import UTC, datetime

import pytest

from omnikrux.infra.cost import spend
from omnikrux.infra.models import Spend, SpendLimit, SpendSource
from tests.infra.conftest import NOW

AZ = {"id": "az1", "provider": "azure", "name": "Contoso Secret", "scope": "t"}
URL = "/api/infra/spend/az1/limit"


async def _seed(infra, month_total: float | None, currency="EUR") -> None:
    infra.hub.accounts = [AZ]
    async with infra.app.state.sessionmaker() as s:
        s.add(SpendSource(account_id="az1", currency=currency, tried_at=NOW,
                          fetched_at=None if month_total is None else NOW))  # fmt: skip
        if month_total is not None:
            s.add(
                Spend(account_id="az1", day="2026-12-03", kind="total", name="", amount=month_total)
            )
        await s.commit()


async def _limit(infra, amount=100.0, currency="EUR"):
    got = await infra.client.put(URL, json={"amount": amount, "currency": currency})
    assert got.status_code == 200, got.text


async def _set_total(infra, amount: float) -> None:
    async with infra.app.state.sessionmaker() as s:
        row = await s.get(Spend, ("az1", "2026-12-03", "total", ""))
        row.amount = amount
        await s.commit()


async def _account(infra) -> dict:
    return (await infra.client.get("/api/infra/spend")).json()["accounts"][0]


async def _tell(infra, when=NOW) -> int:
    await spend.tell_limits(infra.app.state, when)
    return len(infra.hub.notices)


@pytest.mark.parametrize(
    ("total", "state", "titles"),
    [(79.9, "ok", 0), (80, "near", 1), (100, "over", 1), (250, "over", 1)],
)
async def test_the_steps_and_the_states(infra, total, state, titles):
    await _seed(infra, total)
    await _limit(infra)
    shown = (await _account(infra))["limit"]
    assert shown["state"] == state and shown["percent"] == pytest.approx(total, abs=0.05)
    assert await _tell(infra) == titles


async def test_each_step_is_told_once_a_month_and_a_jump_tells_once(infra):
    await _seed(infra, 50)
    await _limit(infra)
    assert await _tell(infra) == 0
    await _set_total(infra, 85)
    assert await _tell(infra) == 1
    assert await _tell(infra) == 1  # not again
    await _set_total(infra, 120)
    assert await _tell(infra) == 2 and await _tell(infra) == 2
    assert "over its spending limit" in infra.hub.notices[-1]["title"]
    infra.hub.notices.clear()
    await _limit(infra, 1000)  # raised: no longer reached, so it starts again
    await _tell(infra)
    await _limit(infra, 100)
    assert await _tell(infra) == 1  # straight to 100: one notice, for 100


async def test_spend_that_dips_and_rises_again_tells_nothing_twice(infra):
    await _seed(infra, 120)
    await _limit(infra)
    assert await _tell(infra) == 1
    await _set_total(infra, 90)  # a credit was applied
    await _tell(infra)
    await _set_total(infra, 130)
    assert await _tell(infra) == 1


async def test_a_new_month_starts_again(infra):
    await _seed(infra, 120)
    await _limit(infra)
    await _tell(infra)
    async with infra.app.state.sessionmaker() as s:
        s.add(Spend(account_id="az1", day="2027-01-02", kind="total", name="", amount=120))
        await s.commit()
    assert await _tell(infra, datetime(2027, 1, 5, tzinfo=UTC)) == 2


async def test_a_notice_the_hub_did_not_take_is_tried_again(infra):
    await _seed(infra, 85)
    await _limit(infra)
    taken = infra.app.state.hub_cloud.notify

    async def down(*a, **k):
        return False

    infra.app.state.hub_cloud.notify = down
    await spend.tell_limits(infra.app.state, NOW)
    async with infra.app.state.sessionmaker() as s:
        assert (await s.get(SpendLimit, "az1")).told_step == 0
    infra.app.state.hub_cloud.notify = taken
    assert await _tell(infra) == 1


async def test_spend_that_was_not_read_is_unknown_and_tells_nothing(infra):
    await _seed(infra, 500)
    await _limit(infra)
    async with infra.app.state.sessionmaker() as s:
        (await s.get(SpendSource, "az1")).fetched_at = None
        await s.commit()
    assert (await _account(infra))["limit"]["state"] == "unknown"
    assert await _tell(infra) == 0


async def test_a_changed_currency_stops_the_limit(infra):
    await _seed(infra, 500)
    await _limit(infra)
    async with infra.app.state.sessionmaker() as s:
        (await s.get(SpendSource, "az1")).currency = "USD"
        await s.commit()
    shown = (await _account(infra))["limit"]
    assert shown["state"] == "currency_changed" and shown["percent"] is None
    assert await _tell(infra) == 0


async def test_two_turns_at_once_tell_once(infra):
    await _seed(infra, 90)
    await _limit(infra)
    await asyncio.gather(_tell(infra), _tell(infra))
    assert len(infra.hub.notices) == 1


async def test_a_notice_holds_no_name_no_amount_and_no_environment(infra):
    await _seed(infra, 90)
    await _limit(infra, 100)
    await _tell(infra)
    notice = infra.hub.notices[0]
    assert "environment" not in notice and notice["link"] == "/#/infra/spend"
    assert not any(word in str(notice) for word in ("Contoso", "90", "100"))
    assert notice["level"] == "warning"


async def test_the_limit_needs_spend_the_right_currency_and_is_audited(infra):
    await _seed(infra, None)
    assert (await infra.client.put(URL, json={"amount": 5, "currency": "EUR"})).status_code == 409
    async with infra.app.state.sessionmaker() as s:
        source = await s.get(SpendSource, "az1")
        source.fetched_at = NOW
        s.add(Spend(account_id="az1", day="2026-12-03", kind="total", name="", amount=10))
        await s.commit()
    assert (await infra.client.put(URL, json={"amount": 5, "currency": "USD"})).status_code == 422
    assert (await infra.client.put(URL, json={"amount": 0, "currency": "EUR"})).status_code == 422
    await _limit(infra, 12.345)
    assert (await _account(infra))["limit"]["amount"] == 12.35
    assert (await infra.client.delete(URL)).status_code == 200
    assert (await _account(infra))["limit"] is None
    assert [a["action"] for a in infra.hub.audit] == [
        "infra_spend_limit_set",
        "infra_spend_limit_remove",
    ]
    assert "Contoso" not in str(infra.hub.audit)


async def test_a_stale_limit_form_is_refused(infra):
    await _seed(infra, 10)
    await _limit(infra)
    late = await infra.client.put(URL, json={"amount": 9, "currency": "EUR", "version": "none"})
    assert late.status_code == 409 and late.json()["detail"]["code"] == "changed"


async def test_the_limit_goes_with_the_account(infra):
    await _seed(infra, 10)
    await _limit(infra)
    await infra.app.state.syncer.forget_unlisted(set(), {"az1"})
    async with infra.app.state.sessionmaker() as s:
        assert await s.get(SpendLimit, "az1") is None


async def test_the_state_follows_the_rounded_percent(infra):
    await _seed(infra, 999.6)
    await _limit(infra, amount=1000.0)
    shown = (await _account(infra))["limit"]
    assert shown["percent"] == 100.0 and shown["state"] == "over"
