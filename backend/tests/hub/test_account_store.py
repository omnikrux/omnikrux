"""The hub's account store: one row per provider and address."""

import asyncio

from omnikrux.hub.accounts.oauth import TokenSet


def _tokens(refresh: str = "rt") -> TokenSet:
    return TokenSet("unused", None, refresh)  # type: ignore[arg-type]


def test_signing_in_again_with_fewer_permissions_drops_the_old_ones(hub):
    store = hub.app.state.accounts.store
    hub.run(store.upsert_oauth("google", "ana@example.com", ["mail.read", "calendar"], _tokens()))
    account = hub.run(store.upsert_oauth("google", "ana@example.com", ["mail.read"], _tokens()))
    assert account.needs == ["mail.read"]
    assert hub.run(store.get(account.id)).needs == ["mail.read"]


def test_two_first_sign_ins_at_once_make_one_account(hub, monkeypatch):
    store = hub.app.state.accounts.store
    look = store._row

    async def slow_look(*args):
        row = await look(*args)
        await asyncio.sleep(0.05)  # both sign-ins see no row before either saves
        return row

    monkeypatch.setattr(store, "_row", slow_look)

    async def both():
        return await asyncio.gather(
            store.upsert_oauth("google", "ana@example.com", ["mail.read"], _tokens("rt-1")),
            store.upsert_oauth("google", "Ana@example.com", ["calendar"], _tokens("rt-2")),
        )

    first, second = hub.run(both())
    assert first.id == second.id
    (account,) = hub.run(store.list())
    assert account.id == first.id
