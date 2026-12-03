import asyncio
from datetime import UTC, date, datetime, timedelta

import pytest
from pydantic import ValidationError

from omnikrux.calendar.providers import EventIn, ProviderError
from tests.calendar.conftest import NOW


def oauth(token: str, expires_at: datetime) -> dict:
    return {
        "kind": "oauth",
        "provider": "google",
        "access_token": token,
        "expires_at": expires_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "address": "ana@example.com",
    }


async def test_token_cached_until_60s_before_expiry(cal):
    cal.hub.creds["acc_g"] = oauth("tok-1", NOW + timedelta(minutes=10))
    accounts = cal.app.state.accounts
    await accounts.creds("acc_g")
    await accounts.creds("acc_g")
    assert len(cal.hub.credential_calls) == 1
    assert cal.hub.credential_calls[0] == {"id": "acc_g", "app": "calendar", "need": "calendar"}
    cal.app.state.clock = lambda: NOW + timedelta(minutes=9, seconds=1)
    await accounts.creds("acc_g")
    assert len(cal.hub.credential_calls) == 2


async def test_expired_sign_in_keeps_hub_message(cal):
    message = "Microsoft sign-in for ana@example.com expired. Sign in again in Settings."
    cal.hub.creds["acc_m"] = (409, {"code": "sign_in_expired", "message": message})
    with pytest.raises(ProviderError) as err:
        await cal.app.state.accounts.creds("acc_m")
    assert (err.value.code, err.value.message) == ("sign_in_expired", message)


async def test_need_not_granted_is_need_missing(cal):
    cal.hub.creds["acc_m"] = (403, {"code": "need_not_granted", "message": "Sign in again."})
    with pytest.raises(ProviderError) as err:
        await cal.app.state.accounts.creds("acc_m")
    assert err.value.code == "need_missing"


async def test_forget_drops_cached_password(cal):
    cal.hub.creds["acc_d"] = {
        "kind": "password",
        "provider": "caldav",
        "username": "ana",
        "password": "x",
    }
    accounts = cal.app.state.accounts
    await accounts.creds("acc_d")
    await accounts.creds("acc_d")
    assert len(cal.hub.credential_calls) == 1
    accounts.forget("acc_d")
    await accounts.creds("acc_d")
    assert len(cal.hub.credential_calls) == 2


async def test_parallel_asks_make_one_hub_call(cal):
    cal.hub.creds["acc_g"] = oauth("tok-1", NOW + timedelta(minutes=10))
    got = await asyncio.gather(*(cal.app.state.accounts.creds("acc_g") for _ in range(20)))
    assert len(cal.hub.credential_calls) == 1
    assert {g["access_token"] for g in got} == {"tok-1"}


async def test_a_password_is_asked_for_again_after_a_few_minutes(cal):
    cal.hub.creds["acc_d"] = {"kind": "password", "provider": "caldav", "username": "a"}
    accounts = cal.app.state.accounts
    await accounts.creds("acc_d")
    cal.app.state.clock = lambda: NOW + timedelta(minutes=6)
    await accounts.creds("acc_d")
    assert len(cal.hub.credential_calls) == 2


async def test_lists_accounts_for_calendar(cal):
    cal.hub.accounts.append({"id": "acc_g", "provider": "google"})
    assert [a["id"] for a in await cal.app.state.accounts.list()] == ["acc_g"]


def test_event_in_rejects_end_before_start():
    t = datetime(2026, 12, 2, 9, tzinfo=UTC)
    with pytest.raises(ValidationError):
        EventIn(title="a", start=t, end=t, all_day=False)
    with pytest.raises(ValidationError):
        EventIn(
            title="a", start=datetime(2026, 12, 2, 9), end=datetime(2026, 12, 2, 10), all_day=False
        )
    with pytest.raises(ValidationError):
        EventIn(title="a", start=date(2026, 12, 2), end=date(2026, 12, 2), all_day=True)


def test_all_day_event_takes_dates_from_json():
    e = EventIn.model_validate(
        {"title": "a", "start": "2026-12-08", "end": "2026-12-09", "all_day": True}
    )
    assert e.start == date(2026, 12, 8)
