from datetime import UTC, datetime, timedelta

import pytest

from omnikrux.appkit import HubClient
from omnikrux.email.accounts import AccountProblem, HubAccounts
from tests.email.fakehub import KEY, oauth_creds, password_creds


@pytest.fixture
async def accounts(fake_hub, clock):
    hub = HubClient(fake_hub.url, KEY)
    yield HubAccounts(hub, now=clock)
    await hub.close()


async def test_creds_cached_until_60s_before_expiry(accounts, fake_hub, clock):
    answer = oauth_creds("microsoft", "ana@example.com", minutes=10)
    fake_hub.credentials["acc_1"] = answer
    await accounts.creds("acc_1", "mail.read")
    await accounts.creds("acc_1", "mail.read")
    assert len(fake_hub.credential_calls) == 1
    expires = datetime.fromisoformat(answer["expires_at"])
    clock.t = expires - timedelta(seconds=59)
    await accounts.creds("acc_1", "mail.read")
    assert len(fake_hub.credential_calls) == 2


async def test_password_cached_ten_minutes(accounts, fake_hub, clock):
    fake_hub.credentials["acc_1"] = password_creds()
    await accounts.creds("acc_1", "mail.read")
    clock.advance(minutes=9)
    await accounts.creds("acc_1", "mail.read")
    assert len(fake_hub.credential_calls) == 1
    clock.advance(minutes=2)
    await accounts.creds("acc_1", "mail.read")
    assert len(fake_hub.credential_calls) == 2


async def test_creds_errors_map_to_problems(accounts, fake_hub):
    message = "Google sign-in for ana@example.com expired. Sign in again in Settings."
    fake_hub.credentials["acc_1"] = (409, {"code": "sign_in_expired", "message": message})
    with pytest.raises(AccountProblem) as caught:
        await accounts.creds("acc_1", "mail.read")
    assert caught.value.code == "sign_in_expired"
    assert caught.value.message == message
    with pytest.raises(AccountProblem) as missing:
        await accounts.creds("acc_unknown", "mail.read")
    assert missing.value.code == "account_not_found"


async def test_hub_down_is_hub_unreachable(accounts, fake_hub):
    fake_hub.down = True
    with pytest.raises(AccountProblem) as caught:
        await accounts.list()
    assert caught.value.code == "hub_unreachable"
    assert caught.value.message == "OmniKrux could not reach the hub. Try again in a moment."


async def test_forget_drops_tokens(email_app, fake_hub):
    fake_hub.credentials["acc_1"] = password_creds()
    state = email_app.email.state
    await state.accounts.creds("acc_1", "mail.read")
    await state.accounts.creds("acc_1", "mail.read")
    assert len(fake_hub.credential_calls) == 1
    assert (await email_app.post("/internal/accounts/acc_1/forget")).status_code == 204
    await state.accounts.creds("acc_1", "mail.read")
    assert len(fake_hub.credential_calls) == 2


async def test_notify_sends_no_content(accounts, fake_hub):
    await accounts.notify("Not sent: it was due at 09:00", link="/#/email/scheduled")
    sent = fake_hub.notices[0]
    assert sent == {
        "app": "email",
        "title": "Not sent: it was due at 09:00",
        "when": None,
        "link": "/#/email/scheduled",
        "level": "info",
        "channels": None,
        "late": False,
        "account": None,
        "bell_only": False,
    }
    # about one account: only its users see it, so never the shared default channel
    await accounts.notify("Sent late", link=None, account="acc_1")
    assert fake_hub.notices[1]["account"] == "acc_1"
    assert fake_hub.notices[1]["bell_only"] is True


async def test_notify_swallows_failure(accounts, fake_hub):
    fake_hub.down = True
    await accounts.notify("x", link=None, when=datetime.now(UTC))


async def test_forgetting_an_account_drops_its_locks(accounts, fake_hub):
    fake_hub.credentials["acc_1"] = password_creds()
    await accounts.creds("acc_1", "mail.read")
    assert accounts._locks
    accounts.drop("acc_1")
    assert not accounts._locks
