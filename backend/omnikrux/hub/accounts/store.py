"""Accounts and the OAuth app registrations in the hub's database. Secrets (refresh tokens,
passwords, client secrets) are encrypted with the hub's `SecretBox` and never leave this module
except through `secret` and `client`."""

import json
import secrets
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlalchemy import delete, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.hub.accounts.oauth import TokenSet
from omnikrux.hub.accounts.providers import ordered
from omnikrux.hub.models import AccountRecord, OAuthClientRecord
from omnikrux.hub.people.store import Person
from omnikrux.security.secrets import SecretBox

State = str  # "connected" | "sign_in_expired" | "unreachable"


class AccountTaken(Exception):
    """Someone else already connected this address."""


@dataclass
class Account:
    """The public columns only: no secret."""

    id: str
    provider: str
    address: str
    name: str
    state: State
    needs: list[str]
    used_by: list[str]
    server: dict | None
    last_used_at: datetime | None
    last_error: str | None
    owner_id: str | None = None  # none: the break-glass administrator
    shared_with: list[dict] = field(default_factory=list)
    busy_with: list[dict] = field(default_factory=list)

    def owned_by(self, person: Person) -> bool:
        return self.owner_id == person.owner_key

    def usable_by(self, person: Person) -> bool:
        """The owner, and the people and groups it is shared with, may use it."""
        return self.owned_by(person) or any(
            (s["kind"] == "user" and s["id"] == person.id)
            or (s["kind"] == "group" and s["id"] in person.groups)
            for s in self.shared_with
        )

    def busy_for(self, person: Person) -> bool:
        """Sees when the calendar is busy and nothing else; full use wins."""
        return not self.usable_by(person) and any(
            (s["kind"] == "user" and s["id"] == person.id)
            or (s["kind"] == "group" and s["id"] in person.groups)
            for s in self.busy_with
        )


def _aware(value: datetime | None) -> datetime | None:
    return value if value is None or value.tzinfo else value.replace(tzinfo=UTC)


def _account(row: AccountRecord) -> Account:
    return Account(
        id=row.id,
        provider=row.provider,
        address=row.address,
        name=row.name,
        state=row.state,
        needs=list(row.needs),
        used_by=list(row.used_by),
        server=row.server,
        last_used_at=_aware(row.last_used_at),
        last_error=row.last_error,
        owner_id=row.owner_id,
        shared_with=list(row.shared_with or []),
        busy_with=list(row.busy_with or []),
    )


class AccountStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], box: SecretBox) -> None:
        self._sessionmaker = sessionmaker
        self._box = box

    def _seal(self, data: dict) -> bytes:
        return self._box.encrypt(json.dumps(data).encode())

    # --- app registrations ------------------------------------------------------------------

    async def client(self, provider: str) -> tuple[str, str | None] | None:
        async with self._sessionmaker() as session:
            row = await session.get(OAuthClientRecord, provider)
        if row is None:
            return None
        secret = (
            self._box.decrypt(row.client_secret_enc).decode() if row.client_secret_enc else None
        )
        return row.client_id, secret

    async def clients(self) -> dict[str, tuple[str, bool]]:
        async with self._sessionmaker() as session:
            rows = (await session.execute(select(OAuthClientRecord))).scalars().all()
        return {row.provider: (row.client_id, row.client_secret_enc is not None) for row in rows}

    async def set_client(self, provider: str, client_id: str, secret: str | None) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(OAuthClientRecord, provider)
            if row is None:
                row = OAuthClientRecord(provider=provider, client_id=client_id)
                session.add(row)
            row.client_id = client_id
            if secret is not None:
                row.client_secret_enc = self._box.encrypt(secret.encode())
            await session.commit()

    # --- accounts ---------------------------------------------------------------------------

    async def _row(self, session: AsyncSession, provider: str, address: str):
        query = select(AccountRecord).where(
            AccountRecord.provider == provider,
            func.lower(AccountRecord.address) == address.lower(),
        )
        return (await session.execute(query)).scalar_one_or_none()

    async def find(self, provider: str, address: str) -> Account | None:
        async with self._sessionmaker() as session:
            row = await self._row(session, provider, address)
        return _account(row) if row else None

    async def _upsert(
        self,
        provider: str,
        address: str,
        needs: list[str],
        secret: dict,
        *,
        name: str | None = None,
        server: dict | None = None,
        merge_secret: bool = False,
        owner: str | None = None,
    ) -> Account:
        """The same provider and address is one account: it is updated, never duplicated. Its
        needs are the latest grant's, so a sign-in that grants less takes the rest away. Only its
        owner (`owner`, a `Person.owner_key`) connects it again: anyone else gets AccountTaken."""
        for attempt in range(2):
            async with self._sessionmaker() as session:
                row = await self._row(session, provider, address)
                if row is None:
                    row = AccountRecord(
                        id=f"acc_{secrets.token_hex(6)}",
                        provider=provider,
                        address=address,
                        name=name or address,
                        used_by=[],
                        needs=[],
                        created_at=datetime.now(UTC),
                        owner_id=owner,
                        shared_with=[],
                        busy_with=[],
                    )
                    session.add(row)
                elif row.owner_id != owner:
                    raise AccountTaken(address)
                elif merge_secret:
                    secret = json.loads(self._box.decrypt(row.secret_enc)) | secret
                row.needs = ordered(needs)
                row.secret_enc = self._seal(secret)
                row.state, row.last_error = "connected", None
                if name:
                    row.name = name
                if server is not None:
                    row.server = server
                try:
                    await session.commit()
                except IntegrityError:
                    if attempt:
                        raise
                    continue  # another sign-in saved this address first: update its row
                return _account(row)
        raise AssertionError("unreachable")

    async def upsert_oauth(
        self,
        provider: str,
        address: str,
        needs: list[str],
        tokens: TokenSet,
        owner: str | None = None,
    ) -> Account:
        """A new account needs a refresh token; an existing one keeps its own when the provider
        sends none."""
        secret = {"refresh_token": tokens.refresh_token} if tokens.refresh_token else {}
        return await self._upsert(provider, address, needs, secret, merge_secret=True, owner=owner)

    async def upsert_password(
        self,
        provider: str,
        address: str,
        needs: list[str],
        password: str,
        server: dict,
        name: str | None,
        cert_sha256: str | None = None,
        owner: str | None = None,
    ) -> Account:
        secret = {"password": password} | ({"cert_sha256": cert_sha256} if cert_sha256 else {})
        return await self._upsert(
            provider, address, needs, secret, name=name, server=server, owner=owner
        )

    async def get(self, account_id: str) -> Account | None:
        async with self._sessionmaker() as session:
            row = await session.get(AccountRecord, account_id)
        return _account(row) if row else None

    async def list(self) -> list[Account]:
        async with self._sessionmaker() as session:
            query = select(AccountRecord).order_by(AccountRecord.created_at)
            return [_account(row) for row in (await session.execute(query)).scalars()]

    async def secret(self, account_id: str) -> dict:
        async with self._sessionmaker() as session:
            row = await session.get(AccountRecord, account_id)
        if row is None:
            raise KeyError(account_id)
        return json.loads(self._box.decrypt(row.secret_enc))

    async def set_state(self, account_id: str, state: State, error: str | None = None) -> State:
        """Returns the state before."""
        async with self._sessionmaker() as session:
            row = await session.get(AccountRecord, account_id)
            if row is None:
                raise KeyError(account_id)
            before = row.state
            row.state, row.last_error = state, error
            await session.commit()
        return before

    async def save_refresh_token(self, account_id: str, token: str) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(AccountRecord, account_id)
            if row is not None:
                row.secret_enc = self._seal(
                    json.loads(self._box.decrypt(row.secret_enc)) | {"refresh_token": token}
                )
                await session.commit()

    async def rename(self, account_id: str, name: str) -> Account:
        async with self._sessionmaker() as session:
            row = await session.get(AccountRecord, account_id)
            if row is None:
                raise KeyError(account_id)
            row.name = name
            await session.commit()
            return _account(row)

    async def set_people(self, account_id: str, new_owner: str | None = None, **values) -> Account:
        """Sets who may use it: `shared_with`, `busy_with`, or `owner_id` (a `Person.owner_key`)."""
        assert set(values) <= {"shared_with", "busy_with", "owner_id"}
        async with self._sessionmaker() as session:
            row = await session.get(AccountRecord, account_id)
            if row is None:
                raise KeyError(account_id)
            for key, value in values.items():
                setattr(row, key, value)
            if new_owner:  # the owner is not also someone it is shared with
                owner = {"kind": "user", "id": new_owner}
                row.shared_with = [s for s in row.shared_with or [] if s != owner]
                row.busy_with = [s for s in row.busy_with or [] if s != owner]
            await session.commit()
            return _account(row)

    async def mark_used(self, account_id: str, app: str) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(AccountRecord, account_id)
            if row is not None:
                row.last_used_at = datetime.now(UTC)
                if app not in row.used_by:
                    row.used_by = [*row.used_by, app]
                await session.commit()

    async def remove(self, account_id: str) -> None:
        async with self._sessionmaker() as session:
            await session.execute(delete(AccountRecord).where(AccountRecord.id == account_id))
            await session.commit()
