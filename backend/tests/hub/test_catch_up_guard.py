"""A hub that lists no accounts at all (a fresh or restored volume) never makes an app drop
everything it holds; a hub that lists some still lets the app forget the rest."""

import pytest

from omnikrux.calendar import app as calendar_app
from omnikrux.email import app as email_app


class Accounts:
    def __init__(self, listed):
        self.listed = listed

    async def list(self):
        return [{"id": i} for i in self.listed]


class State:
    def __init__(self, listed):
        self.accounts = Accounts(listed)


@pytest.fixture
def dropped(monkeypatch):
    seen = []

    async def forget_account(state, account_id):
        seen.append(account_id)

    for module in (email_app, calendar_app):
        monkeypatch.setattr(module, "forget_account", forget_account)
    return seen


@pytest.mark.parametrize("module", [email_app, calendar_app])
async def test_an_empty_hub_list_forgets_nothing(module, dropped, caplog):
    state = State([])
    await module.forget_removed(state, {"acc_1", "acc_2"})
    assert dropped == []
    assert "lists no accounts" in caplog.text


@pytest.mark.parametrize("module", [email_app, calendar_app])
async def test_a_partial_hub_list_forgets_the_rest(module, dropped):
    state = State(["acc_1"])
    await module.forget_removed(state, {"acc_1", "acc_2"})
    assert dropped == ["acc_2"]
