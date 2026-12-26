"""The addresses an account may send from: its own first, then Google's accepted "send mail as"
list, or the ones typed by hand for the other providers."""

import re

from sqlalchemy import delete, select

from omnikrux.email.models import SenderRow
from omnikrux.email.providers import ProviderError
from omnikrux.mailsend import MailSendError

MAX = 20
ADDRESS = re.compile(r"[^@\s<>,;\"']+@[^@\s<>,;\"']+\.[^@\s<>,;\"']+")
NAME = re.compile(r"[^\r\n<>@,;\"]{0,80}")
NOT_YOURS = "That address is not one you can send this account's mail from."


class SenderNotYours(MailSendError):
    """The From address of a draft is not in the account's list at this moment."""

    def __init__(self) -> None:
        super().__init__("rejected", NOT_YOURS)


async def listed(
    state, account_id: str, provider: str, address: str, name: str, soft: bool = True
) -> list[dict]:
    """`[{"address", "name"}]`, the account's own address first. `soft`: when Google does not answer,
    only the own address is listed; otherwise the `ProviderError` goes on (a send must not be
    refused for a short outage)."""
    out = [{"address": address, "name": name}]
    if provider == "google":
        try:
            found = await state.sync.use(account_id, lambda p: p.send_as())
        except ProviderError:
            if not soft:
                raise
            found = []
    else:
        async with state.sessionmaker() as session:
            rows = await session.scalars(
                select(SenderRow)
                .where(SenderRow.account_id == account_id)
                .order_by(SenderRow.position)
            )
            found = [{"address": r.address, "name": r.name} for r in rows]
    seen = {address.lower()}
    for item in found:
        if item["address"].lower() not in seen:
            seen.add(item["address"].lower())
            out.append(item)
    return out


async def check(state, account_id: str, provider: str, address: str, name: str, used: str) -> None:
    """Raises `SenderNotYours` unless `used` is one of the account's addresses right now."""
    if used.lower() != address.lower() and used.lower() not in {
        s["address"].lower()
        for s in await listed(state, account_id, provider, address, name, soft=False)
    }:
        raise SenderNotYours


def clean(items: list[dict], own: str) -> list[dict] | None:
    """The typed list without its duplicates and the account's own address, or None when one entry
    is not an address or its name holds a line break or a second address."""
    out, seen = [], {own.lower()}
    for item in items:
        a, n = item["address"].strip(), item["name"].strip()
        if not ADDRESS.fullmatch(a) or not NAME.fullmatch(n):
            return None
        if a.lower() not in seen:
            seen.add(a.lower())
            out.append({"address": a, "name": n})
    return out


async def replace(session, account_id: str, items: list[dict]) -> None:
    await session.execute(delete(SenderRow).where(SenderRow.account_id == account_id))
    session.add_all(
        SenderRow(account_id=account_id, address=i["address"], name=i["name"], position=n)
        for n, i in enumerate(items)
    )
