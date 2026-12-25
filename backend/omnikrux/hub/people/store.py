"""People, their sessions and grants, service tokens and the sign-in settings, in the hub's database."""

import asyncio
import base64
import json
import uuid
from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import and_, delete, func, or_, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.hub import ADMIN_APPS, KNOWN_APPS
from omnikrux.hub.apps import utcnow
from omnikrux.hub.models import (
    COMPLIANCE_KEY,
    AgentApplyRecord,
    GrantRecord,
    HubSetting,
    InviteRecord,
    SessionRecord,
    TokenRecord,
    UserRecord,
)
from omnikrux.hub.people.credentials import TOKEN_PREFIX, digest, new_secret, new_token
from omnikrux.security.identity import (
    HUB_APP,
    ROLES,
    SATISFIES,
    SCOPE_FIELDS,
    Grant,
    Identity,
    can,
)
from omnikrux.security.secrets import SecretBox

LOCAL_ISSUER = "local"  # the issuer of the break-glass administrator and of invited people
REMOVED = "#removed-"  # added to a removed person's issuer
SSO_KEY = "sso"
TIMEOUTS_KEY = "session_timeouts"
DEFAULT_TIMEOUTS = {"idle_minutes": 60, "absolute_hours": 12}
MAX_TIMEOUTS = {"idle_minutes": 1440, "absolute_hours": 720}
STRICT = {"idle_minutes": 30, "absolute_hours": 12}  # compliance mode's ceilings
MAX_TOKEN_DAYS = 366
READ_TOKEN = "read_token"  # the Identity method of a read token (X230): the gate lets it only read
STRICT_TOKEN_DAYS = 90
INVITE_HOURS = 48
COMPLIANCE_OFF = {"on": False}
SEEN_EVERY = timedelta(seconds=60)  # last-seen writes, at most once a minute per session
# The break-glass administrator is Admin everywhere, so an emergency sign-in sees everything.
BREAK_GLASS_GRANTS = tuple(
    Grant("admin", app) for app in (HUB_APP, *KNOWN_APPS) if app not in ADMIN_APPS
)


def aware(value: datetime) -> datetime:
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def grant_of(row: GrantRecord) -> Grant:
    scope = row.scope or {}
    return Grant(row.role, row.app, **{k: scope[k] for k in SCOPE_FIELDS if k in scope})


def grant_out(row: GrantRecord) -> dict[str, Any]:
    return {"id": row.id, "subject_kind": row.subject_kind, "subject": row.subject} | grant_of(
        row
    ).out()


def user_out(user: UserRecord) -> dict[str, Any]:
    return {
        "id": user.id,
        "kind": user.kind,
        "name": user.name,
        "email": user.email,
        "username": user.subject if user.kind == "break_glass" else None,
        "groups": list(user.groups or []),
        "totp": bool(user.totp_enc),
        "last_seen_at": aware(user.last_seen_at).isoformat() if user.last_seen_at else None,
    }


def invite_out(row: InviteRecord) -> dict[str, Any]:
    return {
        "id": row.id,
        "email": row.email,
        "name": row.name,
        "grants": row.grants,
        "reset": row.user_id is not None,
        "created_by": row.created_by,
        "created_at": aware(row.created_at).isoformat(),
        "expires_at": aware(row.expires_at).isoformat(),
    }


def locked(user: UserRecord, strict: bool) -> bool:
    """No authenticator where one is required: an invited person always, the break-glass
    administrator while compliance mode is on."""
    return user.kind == "removed" or (
        user.totp_enc is None and (user.kind == "local" or (user.kind == "break_glass" and strict))
    )


def token_out(row: TokenRecord, grants: Iterable[GrantRecord]) -> dict[str, Any]:
    def when(value: datetime | None) -> str | None:
        return aware(value).isoformat() if value else None

    return {
        "id": row.id,
        "name": row.name,
        "created_by": row.created_by,
        "created_at": when(row.created_at),
        "expires_at": when(row.expires_at),
        "revoked_at": when(row.revoked_at),
        "last_used_at": when(row.last_used_at),
        "grants": [grant_out(g) for g in grants],
        "asks_apply": row.applies_since is None,
        "asks_delete": row.asks_delete is not False,
        "read_only": bool(row.read_only),
    }


def actor_of_user(user: UserRecord) -> str:
    """What the audit log records for this user's changes."""
    if user.kind == "break_glass":
        return f"{user.subject} (break-glass)"
    if user.kind == "local" or user.issuer.startswith(LOCAL_ISSUER + REMOVED):
        # never the same words as an SSO person with that email
        return f"{user.subject} (password)"
    # Without a verified email the name is free text at many providers: add the subject.
    return user.email or f"{user.name or user.subject} (sso {user.subject})"


def identity_of_user(
    user: UserRecord, method: str, grants: tuple[Grant, ...], credential: tuple[str, str] | None
) -> Identity:
    if user.kind == "break_glass":
        return Identity(
            "user",
            user.id,
            user.name,
            actor_of_user(user),
            "break_glass",
            BREAK_GLASS_GRANTS,
            None,
            credential,
        )
    return Identity(
        "user",
        user.id,
        user.name or user.email or user.subject,
        actor_of_user(user),
        method,
        grants,
        user.email,
        credential,
    )


@dataclass(frozen=True)
class Person:
    """Whose personal things (mail and calendar accounts) a caller may use: a person, or the
    maker of a service token."""

    id: str
    groups: frozenset[str]
    break_glass: bool

    @property
    def owner_key(self) -> str | None:
        """How an account records this person as its owner: none for the break-glass admin."""
        return None if self.break_glass else self.id


class People:
    def __init__(
        self,
        sessionmaker: async_sessionmaker[AsyncSession],
        box: SecretBox,
        clock: Callable[[], datetime] = utcnow,
    ) -> None:
        self._sessionmaker = sessionmaker
        self._box = box
        self._clock = clock
        self._claimed = False
        self._timeouts: dict[str, int] | None = None
        self._compliance: dict[str, Any] | None = None
        self.switching = asyncio.Lock()  # turning compliance on or off, and making a token

    # The install and its break-glass administrator

    async def claimed(self) -> bool:
        """Someone took the install over with the setup code (a break-glass account exists)."""
        if not self._claimed:
            self._claimed = await self.break_glass() is not None
        return self._claimed

    async def break_glass(self) -> UserRecord | None:
        async with self._sessionmaker() as session:
            return await session.scalar(
                select(UserRecord).where(UserRecord.kind == "break_glass").limit(1)
            )

    async def create_break_glass(
        self, username: str, password_hash: str, totp_key: str | None, step: int
    ) -> UserRecord:
        user = UserRecord(
            id=uuid.uuid4().hex,
            kind="break_glass",
            issuer=LOCAL_ISSUER,
            subject=username,
            email=None,
            name=username,
            groups=[],
            password_hash=password_hash,
            totp_enc=None if totp_key is None else self._box.encrypt(totp_key.encode()),
            totp_step=step,
            created_at=self._clock(),
        )
        async with self._sessionmaker() as session:
            session.add(user)
            await session.commit()
        self._claimed = True
        return user

    async def reset_break_glass(self, password_hash: str, totp_key: str, step: int) -> UserRecord:
        """New password and authenticator key; every break-glass session ends."""
        async with self._sessionmaker() as session:
            user = await session.scalar(select(UserRecord).where(UserRecord.kind == "break_glass"))
            if user is None:
                raise LookupError("no break-glass account")
            user.password_hash = password_hash
            user.totp_enc = self._box.encrypt(totp_key.encode())
            user.totp_step = step
            await session.execute(delete(SessionRecord).where(SessionRecord.user_id == user.id))
            await session.execute(
                update(TokenRecord)
                .where(TokenRecord.created_by_id == user.id, TokenRecord.revoked_at.is_(None))
                .values(revoked_at=self._clock())
            )
            await session.commit()
            return user

    async def user(self, user_id: str) -> UserRecord | None:
        async with self._sessionmaker() as session:
            return await session.get(UserRecord, user_id)

    async def password_user(self, username: str) -> UserRecord | None:
        """Who signs in with this name and a password: the break-glass administrator (a
        username, never with @) or an invited person (their email)."""
        async with self._sessionmaker() as session:
            return await session.scalar(
                select(UserRecord).where(
                    UserRecord.issuer == LOCAL_ISSUER,
                    UserRecord.subject == username,
                    UserRecord.kind.in_(("break_glass", "local")),
                )
            )

    async def set_password(self, user_id: str, password_hash: str, keep: str) -> None:
        """A new password; every other session of this person ends."""
        async with self._sessionmaker() as session:
            await session.execute(
                update(UserRecord)
                .where(UserRecord.id == user_id)
                .values(password_hash=password_hash)
            )
            await session.execute(
                delete(SessionRecord).where(
                    SessionRecord.user_id == user_id, SessionRecord.id != keep
                )
            )
            await session.commit()

    async def lock_local(self, user_id: str) -> None:
        """An invited person's sign-in stops until they use a new link: no authenticator means
        no access, and their sessions and tokens end."""
        await self.end_sessions(user_id)
        async with self._sessionmaker() as session:
            await session.execute(
                update(UserRecord)
                .where(UserRecord.id == user_id, UserRecord.kind == "local")
                .values(totp_enc=None, totp_step=0)
            )
            await session.commit()

    async def replace_totp(self, user_id: str, totp_key: str, step: int, keep: str) -> None:
        """A new authenticator (often: the old phone is lost); every other session ends."""
        async with self._sessionmaker() as session:
            await session.execute(
                update(UserRecord)
                .where(UserRecord.id == user_id)
                .values(totp_enc=self._box.encrypt(totp_key.encode()), totp_step=step)
            )
            await session.execute(
                delete(SessionRecord).where(
                    SessionRecord.user_id == user_id, SessionRecord.id != keep
                )
            )
            await session.commit()

    # Invites: a one-time link to a local account

    async def create_invite(
        self, email: str, name: str, grants: list[Grant], maker: str, user_id: str | None = None
    ) -> tuple[str, dict[str, Any]]:
        """The link's secret (shown once) and the invite. A newer invite for the same email
        replaces the older one, and expired ones are cleared."""
        secret = new_secret()
        now = self._clock()
        row = InviteRecord(
            id=uuid.uuid4().hex,
            hash=digest(secret),
            email=email,
            name=name,
            grants=[g.out() for g in grants],
            user_id=user_id,
            created_by=maker,
            created_at=now,
            expires_at=now + timedelta(hours=INVITE_HOURS),
        )
        async with self._sessionmaker() as session:
            await session.execute(
                delete(InviteRecord).where(
                    or_(InviteRecord.email == email, InviteRecord.expires_at <= now)
                )
            )
            session.add(row)
            await session.commit()
        return secret, invite_out(row)

    async def invites(self) -> list[dict[str, Any]]:
        """The invites still waiting: not used and not expired."""
        async with self._sessionmaker() as session:
            rows = await session.scalars(
                select(InviteRecord)
                .where(InviteRecord.expires_at > self._clock())
                .order_by(InviteRecord.created_at)
            )
            return [invite_out(r) for r in rows]

    async def invite(self, secret: str) -> InviteRecord | None:
        """The invite behind a link, or None when it is unknown, used or expired."""
        async with self._sessionmaker() as session:
            row = await session.scalar(
                select(InviteRecord).where(InviteRecord.hash == digest(secret))
            )
        return row if row is not None and aware(row.expires_at) > self._clock() else None

    async def revoke_invite(self, invite_id: str) -> dict[str, Any] | None:
        async with self._sessionmaker() as session:
            row = await session.get(InviteRecord, invite_id)
            if row is None:
                return None
            await session.delete(row)
            await session.commit()
            return invite_out(row)

    async def local_user(self, email: str) -> UserRecord | None:
        async with self._sessionmaker() as session:
            return await session.scalar(
                select(UserRecord).where(
                    UserRecord.issuer == LOCAL_ISSUER,
                    UserRecord.subject == email,
                    UserRecord.kind == "local",
                )
            )

    async def accept_invite(
        self, secret: str, password_hash: str, totp_key: str, step: int
    ) -> UserRecord | None:
        """Uses the invite once: a new local person with its grants, or (a reset) new sign-in
        details for an existing one, whose sessions end. None when the link is no longer good."""
        now = self._clock()
        async with self._sessionmaker() as session:
            row = await session.scalar(
                select(InviteRecord).where(
                    InviteRecord.hash == digest(secret), InviteRecord.expires_at > now
                )
            )
            if row is None:
                return None
            # Deleted first, in the same transaction: two tries at once can't both use it.
            gone = await session.execute(delete(InviteRecord).where(InviteRecord.id == row.id))
            if gone.rowcount != 1:
                return None
            totp_enc = self._box.encrypt(totp_key.encode())
            if row.user_id is not None:
                user = await session.get(UserRecord, row.user_id)
                if user is None or user.kind != "local":
                    await session.commit()  # the person is gone: the link is used up anyway
                    return None
                user.password_hash, user.totp_enc, user.totp_step = password_hash, totp_enc, step
                await session.execute(delete(SessionRecord).where(SessionRecord.user_id == user.id))
            else:
                user = UserRecord(
                    id=uuid.uuid4().hex,
                    kind="local",
                    issuer=LOCAL_ISSUER,
                    subject=row.email,
                    email=row.email,
                    name=row.name,
                    groups=[],
                    password_hash=password_hash,
                    totp_enc=totp_enc,
                    totp_step=step,
                    created_at=now,
                )
                session.add(user)
                session.add_all(
                    GrantRecord(
                        id=uuid.uuid4().hex,
                        subject_kind="user",
                        subject=user.id,
                        role=g["role"],
                        app=g["app"],
                        scope=g["scope"],
                        created_at=now,
                    )
                    for g in row.grants
                )
            await session.commit()
            return user

    def totp_key(self, user: UserRecord) -> str | None:
        """The authenticator key, or None when none is enrolled (allowed while compliance mode
        is off)."""
        return None if user.totp_enc is None else self._box.decrypt(user.totp_enc).decode()

    async def set_totp(self, user_id: str, totp_key: str, step: int) -> bool:
        """Enrols an authenticator once: False when one is enrolled already."""
        async with self._sessionmaker() as session:
            done = await session.execute(
                update(UserRecord)
                .where(UserRecord.id == user_id, UserRecord.totp_enc.is_(None))
                .values(totp_enc=self._box.encrypt(totp_key.encode()), totp_step=step)
            )
            await session.commit()
        return done.rowcount == 1

    async def use_step(self, user_id: str, step: int) -> bool:
        """Takes the authenticator step once: a code seen before (or an older one) is refused."""
        async with self._sessionmaker() as session:
            done = await session.execute(
                update(UserRecord)
                .where(UserRecord.id == user_id, UserRecord.totp_step < step)
                .values(totp_step=step)
            )
            await session.commit()
        return done.rowcount == 1

    # Single sign-on people

    async def sso_user(
        self,
        issuer: str,
        subject: str,
        email: str | None,
        name: str,
        groups: list[str],
        directory_id: str | None = None,
    ) -> UserRecord:
        """The person this provider account belongs to, made on first sign-in; their name, email
        and groups follow the provider each time."""
        async with self._sessionmaker() as session:
            user = await session.scalar(
                select(UserRecord).where(UserRecord.issuer == issuer, UserRecord.subject == subject)
            )
            if user is None:
                user = UserRecord(
                    id=uuid.uuid4().hex,
                    kind="sso",
                    issuer=issuer,
                    subject=subject,
                    totp_step=0,
                    created_at=self._clock(),
                )
                session.add(user)
            user.email, user.name, user.groups = email, name, groups
            user.directory_id = directory_id or subject
            try:
                await session.commit()
            except IntegrityError:  # a second first sign-in of the same person won the insert
                await session.rollback()
                user = await session.scalar(
                    select(UserRecord).where(
                        UserRecord.issuer == issuer, UserRecord.subject == subject
                    )
                )
                user.email, user.name, user.groups = email, name, groups
                user.directory_id = directory_id or subject
                await session.commit()
            return user

    async def users(self, created: bool = False) -> list[dict[str, Any]]:
        """Every user; with created, when each first signed in too (for the Compliance leavers)."""
        async with self._sessionmaker() as session:
            rows = await session.scalars(select(UserRecord).order_by(UserRecord.name))
            return [
                user_out(u) | ({"created_at": aware(u.created_at).isoformat()} if created else {})
                for u in rows
            ]

    async def remove_person(self, user_id: str) -> None:
        """Takes a person out: sessions, tokens, invites, reset links, grants and sign-in secrets
        go. The row stays as a removed mark, so the audit history and what they shared still
        name them; their SSO account or email comes back, if ever, as a new person."""
        async with self._sessionmaker() as session:
            user = await session.get(UserRecord, user_id)
            if user is None or user.kind in ("break_glass", "removed"):
                return
            await session.execute(delete(SessionRecord).where(SessionRecord.user_id == user_id))
            await session.execute(
                update(TokenRecord)
                .where(TokenRecord.created_by_id == user_id, TokenRecord.revoked_at.is_(None))
                .values(revoked_at=self._clock())
            )
            # Their own invites, and the ones they or their tokens made for others: a link they
            # made must not bring them back. The maker is kept only as its actor text, so match
            # on that (a token name another person also uses cancels theirs too, the safe side).
            tokens = await session.scalars(
                select(TokenRecord.name).where(TokenRecord.created_by_id == user_id)
            )
            makers = [actor_of_user(user), *(f"token {name}" for name in tokens)]
            await session.execute(
                delete(InviteRecord).where(
                    or_(
                        InviteRecord.user_id == user_id,
                        func.lower(InviteRecord.email) == (user.email or "").lower(),
                        InviteRecord.created_by.in_(makers),
                    )
                )
            )
            await session.execute(
                delete(GrantRecord).where(
                    GrantRecord.subject_kind == "user", GrantRecord.subject == user_id
                )
            )
            # A new issuer frees (issuer, subject) for a new person; the subject stays for the audit.
            user.kind, user.issuer = "removed", f"{user.issuer}{REMOVED}{user.id}"
            user.password_hash, user.totp_enc, user.totp_step = None, None, 0
            user.groups, user.directory_id = [], None
            await session.commit()

    # Sessions

    async def timeouts(self) -> dict[str, int]:
        """The saved limits, held under compliance mode's ceilings while it is on."""
        saved = await self.saved_timeouts()
        if not await self.strict():
            return saved
        return {k: min(v, STRICT[k]) for k, v in saved.items()}

    async def saved_timeouts(self) -> dict[str, int]:
        if self._timeouts is None:
            async with self._sessionmaker() as session:
                row = await session.get(HubSetting, TIMEOUTS_KEY)
            self._timeouts = DEFAULT_TIMEOUTS | (json.loads(row.value) if row else {})
        return self._timeouts

    async def max_timeouts(self) -> dict[str, int]:
        return STRICT if await self.strict() else MAX_TIMEOUTS

    # Compliance mode

    async def compliance(self) -> dict[str, Any]:
        """The switch: {"on": False}, or who turned it on or off, when, and why."""
        if self._compliance is None:
            async with self._sessionmaker() as session:
                row = await session.get(HubSetting, COMPLIANCE_KEY)
            self._compliance = json.loads(row.value) if row else COMPLIANCE_OFF
        return self._compliance

    async def strict(self) -> bool:
        return bool((await self.compliance())["on"])

    async def save_compliance(
        self, value: dict[str, Any], *, cap_tokens_at: datetime | None = None
    ) -> None:
        """Saves the switch; `cap_tokens_at` cuts every live token that lasts longer to it, in
        the same transaction."""
        async with self._sessionmaker() as session:
            await session.merge(HubSetting(key=COMPLIANCE_KEY, value=json.dumps(value)))
            if cap_tokens_at is not None:
                await session.execute(
                    update(TokenRecord)
                    .where(TokenRecord.revoked_at.is_(None), TokenRecord.expires_at > cap_tokens_at)
                    .values(expires_at=cap_tokens_at)
                )
            await session.commit()
        self._compliance = value

    async def save_timeouts(self, idle_minutes: int, absolute_hours: int) -> dict[str, int]:
        value = {"idle_minutes": idle_minutes, "absolute_hours": absolute_hours}
        async with self._sessionmaker() as session:
            await session.merge(HubSetting(key=TIMEOUTS_KEY, value=json.dumps(value)))
            await session.commit()
        self._timeouts = value
        return value

    async def start_session(self, user_id: str, method: str) -> str:
        """A new session; the secret goes in the cookie, only its digest is kept."""
        secret = new_secret()
        now = self._clock()
        async with self._sessionmaker() as session:
            session.add(
                SessionRecord(
                    id=digest(secret),
                    user_id=user_id,
                    method=method,
                    created_at=now,
                    last_seen_at=now,
                )
            )
            await session.execute(
                update(UserRecord).where(UserRecord.id == user_id).values(last_seen_at=now)
            )
            await session.commit()
        return secret

    async def session_identity(self, secret: str) -> Identity | None:
        return await self.session_by_key(digest(secret), touch=True)

    async def session_by_key(self, key: str, *, touch: bool = False) -> Identity | None:
        """The session's person with their grants as they are now, or None when it ended or
        timed out (a timed-out session is removed)."""
        limits = await self.timeouts()
        async with self._sessionmaker() as session:
            row = await session.get(SessionRecord, key)
            if row is None:
                return None
            now = self._clock()
            seen = aware(row.last_seen_at)
            user = await session.get(UserRecord, row.user_id)
            if (
                user is None
                or locked(user, await self.strict())
                or now - seen > timedelta(minutes=limits["idle_minutes"])
                or now - aware(row.created_at) > timedelta(hours=limits["absolute_hours"])
            ):
                await session.delete(row)
                await session.commit()
                return None
            if touch and now - seen > SEEN_EVERY:
                row.last_seen_at = user.last_seen_at = now
                await session.commit()
            grants = await self._grants(session, user)
            return identity_of_user(user, row.method, grants, ("session", key))

    async def sessions_of(self, user_id: str) -> list[SessionRecord]:
        limits, now = await self.timeouts(), self._clock()
        async with self._sessionmaker() as session:
            # A browser closed without signing out never comes back to have its row removed.
            await session.execute(
                delete(SessionRecord).where(
                    SessionRecord.user_id == user_id,
                    or_(
                        SessionRecord.last_seen_at
                        < now - timedelta(minutes=limits["idle_minutes"]),
                        SessionRecord.created_at < now - timedelta(hours=limits["absolute_hours"]),
                    ),
                )
            )
            await session.commit()
            return list(
                await session.scalars(
                    select(SessionRecord)
                    .where(SessionRecord.user_id == user_id)
                    .order_by(SessionRecord.last_seen_at.desc())
                )
            )

    async def end_other_sessions(self, user_id: str, keep: str) -> None:
        """Signs a person out of every browser but this one; their service tokens stay."""
        async with self._sessionmaker() as session:
            await session.execute(
                delete(SessionRecord).where(
                    SessionRecord.user_id == user_id, SessionRecord.id != keep
                )
            )
            await session.commit()

    async def end_session(self, key: str) -> None:
        async with self._sessionmaker() as session:
            await session.execute(delete(SessionRecord).where(SessionRecord.id == key))
            await session.commit()

    async def end_sessions(self, user_id: str) -> None:
        """Signs a person out everywhere: their sessions end and their service tokens stop."""
        async with self._sessionmaker() as session:
            await session.execute(delete(SessionRecord).where(SessionRecord.user_id == user_id))
            await session.execute(
                update(TokenRecord)
                .where(TokenRecord.created_by_id == user_id, TokenRecord.revoked_at.is_(None))
                .values(revoked_at=self._clock())
            )
            await session.commit()

    async def _grants(
        self, session: AsyncSession, user: UserRecord, *, groups: bool = True
    ) -> tuple[Grant, ...]:
        rows = await session.scalars(
            select(GrantRecord).where(
                or_(
                    and_(GrantRecord.subject_kind == "user", GrantRecord.subject == user.id),
                    and_(
                        GrantRecord.subject_kind == "group",
                        GrantRecord.subject.in_(list(user.groups or []) if groups else []),
                    ),
                )
            )
        )
        return tuple(grant_of(r) for r in rows)

    # Grants

    async def grants(self) -> list[dict[str, Any]]:
        async with self._sessionmaker() as session:
            rows = await session.scalars(
                select(GrantRecord)
                .where(GrantRecord.subject_kind != "token")
                .order_by(GrantRecord.created_at)
            )
            return [grant_out(r) for r in rows]

    async def add_grant(self, subject_kind: str, subject: str, grant: Grant) -> dict[str, Any]:
        row = GrantRecord(
            id=uuid.uuid4().hex,
            subject_kind=subject_kind,
            subject=subject,
            role=grant.role,
            app=grant.app,
            scope=grant.out()["scope"],
            created_at=self._clock(),
        )
        async with self._sessionmaker() as session:
            session.add(row)
            await session.commit()
        return grant_out(row)

    async def remove_grant(self, grant_id: str) -> dict[str, Any] | None:
        async with self._sessionmaker() as session:
            row = await session.get(GrantRecord, grant_id)
            if row is None or row.subject_kind == "token":
                return None
            out = grant_out(row)
            await session.delete(row)
            await session.commit()
            return out

    # Service tokens

    async def create_token(
        self,
        name: str,
        maker: Identity,
        expires_at: datetime,
        grants: list[Grant],
        *,
        read_only: bool = False,
    ) -> tuple[str, dict[str, Any]]:
        secret = new_token()
        now = self._clock()
        row = TokenRecord(
            id=uuid.uuid4().hex,
            name=name,
            hash=digest(secret),
            created_by=maker.actor,
            created_by_id=maker.id,
            created_at=now,
            expires_at=expires_at,
            read_only=read_only,
        )
        rows = [
            GrantRecord(
                id=uuid.uuid4().hex,
                subject_kind="token",
                subject=row.id,
                role=g.role,
                app=g.app,
                scope=g.out()["scope"],
                created_at=now,
            )
            for g in grants
        ]
        async with self._sessionmaker() as session:
            session.add_all([row, *rows])
            await session.commit()
        return secret, token_out(row, rows)

    async def actors(self) -> dict[str, str]:
        """Each audit actor a user or token signs with: "person", "break_glass" or "token"."""
        async with self._sessionmaker() as session:
            users = await session.scalars(select(UserRecord))
            kinds = {actor_of_user(u): "break_glass" if u.kind == "break_glass" else "person"
                     for u in users}  # fmt: skip
            tokens = await session.scalars(select(TokenRecord.name))
            return kinds | {f"token {name}": "token" for name in tokens}

    async def tokens(self, maker_id: str | None = None) -> list[dict[str, Any]]:
        """Every token, or the ones `maker_id` made."""
        query = select(TokenRecord).order_by(TokenRecord.created_at)
        if maker_id is not None:
            query = query.where(TokenRecord.created_by_id == maker_id)
        async with self._sessionmaker() as session:
            rows = list(await session.scalars(query))
            grants = list(
                await session.scalars(
                    select(GrantRecord).where(
                        GrantRecord.subject_kind == "token",
                        GrantRecord.subject.in_([t.id for t in rows]),
                    )
                )
            )
        return [token_out(t, [g for g in grants if g.subject == t.id]) for t in rows]

    async def revoke_token(self, token_id: str) -> str | None:
        """The token's name, or None when there is no such live token."""
        async with self._sessionmaker() as session:
            row = await session.get(TokenRecord, token_id)
            if row is None or row.revoked_at is not None:
                return None
            row.revoked_at = self._clock()
            await session.commit()
            return row.name

    # A personal agent's switches (X172): "Ask me before applying changes" and "before deleting"

    async def agent_switches(self, token_id: str) -> tuple[datetime | None, bool] | None:
        """(applies_since, asks_delete), or None without such a token; applies_since None: it asks."""
        async with self._sessionmaker() as session:
            row = await session.get(TokenRecord, token_id)
            if row is None:
                return None
            since = aware(row.applies_since) if row.applies_since else None
            return since, row.asks_delete

    async def set_agent_switches(self, token_id: str, asks_apply: bool, asks_delete: bool) -> None:
        async with self._sessionmaker() as session:
            row = await session.get(TokenRecord, token_id)
            if row is None:
                return
            if asks_apply:
                row.applies_since = None
            elif row.applies_since is None:  # since now: drafts made while it asked never apply
                row.applies_since = self._clock()
            # turning asking back on asks before deleting again too, so no later "off" hides it
            row.asks_delete = asks_delete or asks_apply
            await session.commit()

    async def claim_apply(
        self, draft_id: str, token_id: str, app: str, limit: int, *, deletes: bool
    ) -> str | None:
        """Takes the draft's one apply: None when taken; "asks" when the person turned asking (or
        asking before deleting, for a delete) back on meanwhile; "busy" when the token applied
        `limit` drafts in the last hour; "taken" when this draft was applied (or is being)."""
        now = self._clock()
        async with self._sessionmaker() as session:
            # a claim is kept a day past its draft's own end (24 hours), then the draft is gone
            await session.execute(
                delete(AgentApplyRecord).where(AgentApplyRecord.at < now - timedelta(hours=25))
            )
            row = await session.get(TokenRecord, token_id)
            if row is None or row.applies_since is None or (deletes and row.asks_delete):
                return "asks"
            session.add(AgentApplyRecord(draft_id=draft_id, token_id=token_id, app=app, at=now))
            try:  # inserted first, then counted: SQLite holds its one writer until the commit
                await session.flush()
            except IntegrityError:  # the primary key: of two calls at once, one gets it
                return "taken"
            used = await session.scalar(
                select(func.count())
                .select_from(AgentApplyRecord)
                .where(
                    AgentApplyRecord.token_id == token_id,
                    AgentApplyRecord.at > now - timedelta(hours=1),
                )
            )
            if used > limit:
                return "busy"  # the session rolls back on leaving
            await session.commit()
        return None

    async def settle_apply(self, draft_id: str, outcome: str) -> None:
        async with self._sessionmaker() as session:
            await session.execute(
                update(AgentApplyRecord)
                .where(AgentApplyRecord.draft_id == draft_id)
                .values(outcome=outcome)
            )
            await session.commit()

    async def token_identity(self, secret: str) -> Identity | None:
        if not secret.startswith(TOKEN_PREFIX):
            return None
        async with self._sessionmaker() as session:
            row = await session.scalar(
                select(TokenRecord).where(TokenRecord.hash == digest(secret))
            )
            if row is None:
                return None
            identity = await self._token(session, row, touch=True)
            await session.commit()
            return identity

    async def token_by_id(self, token_id: str) -> Identity | None:
        async with self._sessionmaker() as session:
            row = await session.get(TokenRecord, token_id)
            return None if row is None else await self._token(session, row, touch=False)

    async def _token(
        self, session: AsyncSession, row: TokenRecord, *, touch: bool, agent: bool = False
    ) -> Identity | None:
        now = self._clock()
        if row.revoked_at is not None or aware(row.expires_at) <= now:
            return None
        maker = await session.get(UserRecord, row.created_by_id)
        if maker is None or locked(maker, await self.strict()):
            return None
        # Groups are refreshed only at sign-in; someone who stopped signing in may have left
        # them, so their group grants stop counting for their tokens.
        # shortcut: groups may be up to two session lengths old, read them from the provider
        # (SCIM or Graph) when a customer needs removal to take effect at once.
        fresh = await self._fresh(maker)
        held = identity_of_user(
            maker, "sso", await self._grants(session, maker, groups=fresh), None
        )
        grants = await session.scalars(
            select(GrantRecord).where(
                GrantRecord.subject_kind == "token", GrantRecord.subject == row.id
            )
        )
        stored = list(map(grant_of, grants))
        # Only what the maker still holds: a token never outlasts its maker's access.
        kept = [
            g
            for g in stored
            if can(
                held,
                g.app,
                g.role,
                cluster=g.cluster,
                namespace=g.namespace,
                environment=g.environment,
            )
        ]
        if stored and all(g.app == "assistant" for g in stored):
            # a personal agent keeps what its maker still holds, at the lower role, not nothing
            top = next((r for r in ("operator", "viewer") if can(held, "assistant", r)), None)
            low = min((g.role for g in stored), key=("viewer", "operator").index, default=None)
            kept = (
                []
                if top is None or low is None
                else [Grant(min(low, top, key=("viewer", "operator").index), "assistant")]
            )
            if agent and kept and kept[0].role == "operator":
                # through the Assistant an Operator connection reads and plans with what its
                # maker holds now, Admin included (X172); the Assistant keeps it to the ticked
                # groups, and the hub still lets it reach only reads and plans
                kept += [g for g in held.grants if g.app != "assistant"]
            elif agent and kept:  # a Viewer connection: each grant cut to viewer
                cap = SATISFIES[kept[0].role]
                kept += [
                    replace(g, role=role)
                    for g in held.grants
                    if g.app != "assistant"
                    and (role := next((r for r in ROLES if r in cap & SATISFIES[g.role]), None))
                ]
        if (
            touch
            and kept
            and (row.last_used_at is None or now - aware(row.last_used_at) > SEEN_EVERY)
        ):
            row.last_used_at = now
        return Identity(
            "token",
            row.id,
            row.name,
            f"token {row.name}",
            READ_TOKEN if row.read_only else "token",
            tuple(kept),
            None,
            ("token", row.id),
            owner=maker.id,
        )

    async def _fresh(self, user: UserRecord) -> bool:
        """Signed in within one session length: their groups still count for their tokens."""
        hours = (await self.timeouts())["absolute_hours"]
        seen = user.last_seen_at
        return seen is not None and self._clock() - aware(seen) <= timedelta(hours=hours)

    async def person_of(self, identity: Identity | None) -> Person | None:
        """The person behind a signed-in caller; a token stands for its maker, with the maker's
        groups only while they still sign in."""
        if identity is None:
            return None
        async with self._sessionmaker() as session:
            fresh = True
            if identity.kind == "token":
                token = await session.get(TokenRecord, identity.id)
                user = token and await session.get(UserRecord, token.created_by_id)
                fresh = user is not None and await self._fresh(user)
            else:
                user = await session.get(UserRecord, identity.id)
        if user is None:
            return None
        groups = frozenset(user.groups or []) if fresh else frozenset()
        return Person(user.id, groups, user.kind == "break_glass")

    async def person_by_id(self, user_id: str | None) -> Person | None:
        """A person by their user id (who set up a channel), or None when gone.
        shortcut: groups as last seen, not checked for staleness; do that if a channel's
        maker can keep a group's account after they stopped signing in."""
        if user_id is None:
            return None
        async with self._sessionmaker() as session:
            user = await session.get(UserRecord, user_id)
        if user is None or user.kind == "removed":
            return None
        return Person(user.id, frozenset(user.groups or []), user.kind == "break_glass")

    async def by_id(self, identity: Identity, *, standing: bool = False) -> Identity | None:
        """The caller an app named, with their grants as they are now (an app is only told its
        own grants), or None when they are gone. `standing`: also what they get back by signing in
        again (a group's roles, compliance mode's authenticator), to know who could answer
        something, never to let anyone do anything."""
        if identity.kind == "token":
            return await self.token_by_id(identity.id)
        async with self._sessionmaker() as session:
            user = await session.get(UserRecord, identity.id)
            if user is None or locked(user, not standing and await self.strict()):
                return None
            grants = await self._grants(session, user, groups=standing or await self._fresh(user))
            return identity_of_user(user, identity.method, grants, None)

    async def by_credential(self, credential: tuple[str, str]) -> Identity | None:
        kind, key = credential
        return await (self.session_by_key(key) if kind == "session" else self.token_by_id(key))

    def ref_of(self, credential: tuple[str, str]) -> str:
        """The credential sealed for an app to hand back (`Identity.ref`); only the hub opens it."""
        return self._box.encrypt(json.dumps(credential).encode()).decode()

    def assistant_ref(self, ref: str) -> str:
        """`ref` wrapped so it only proves the Assistant acting for that person, never them."""
        return self.ref_of(("assistant", ref))

    async def by_assistant_ref(self, ref: str) -> Identity | None:
        try:
            kind, inner = json.loads(self._box.decrypt(ref.encode()))
        except Exception:  # noqa: BLE001 (forged or garbled: no one)
            return None
        return await self.for_agent(inner) if kind == "assistant" else None

    async def for_agent(self, ref: str) -> Identity | None:
        """`by_ref` for the Assistant acting on a call: a personal agent's token counts with its
        maker's grants now, cut to the token's role (X101 ai-R2); anyone else as `by_ref`."""
        try:
            kind, key = json.loads(self._box.decrypt(ref.encode()))
        except Exception:  # noqa: BLE001 (forged, garbled or from another key: no one)
            return None
        if kind == "agent":  # an applying agent's ref reaches the Assistant as its plain token
            kind = "token"
        if kind != "token":
            return await self.by_credential((kind, key))
        async with self._sessionmaker() as session:
            row = await session.get(TokenRecord, key)
            return None if row is None else await self._token(session, row, touch=False, agent=True)

    async def agent_acting(self, token_id: str) -> Identity | None:
        """A personal agent applying its own change (X172): its maker's grants now, as
        `for_agent`, signed "token <connection> for <person>", with a ref of its own kind so the
        app it writes to relays on with the same rights. None once revoked, ended, the maker
        locked, or asking before applying is back on."""
        async with self._sessionmaker() as session:
            row = await session.get(TokenRecord, token_id)
            if row is None or row.applies_since is None:
                return None
            who = await self._token(session, row, touch=False, agent=True)
            maker = who and await session.get(UserRecord, row.created_by_id)
        if who is None or maker is None:
            return None
        return replace(
            who,
            actor=f"{who.actor} for {actor_of_user(maker)}",
            ref=self.ref_of(("agent", token_id)),
        )

    async def by_ref(self, ref: str) -> Identity | None:
        """The caller behind an app's `ref` as they are now, or None (signed out, or not a ref)."""
        try:
            kind, key = json.loads(self._box.decrypt(ref.encode()))
        except Exception:  # noqa: BLE001 (forged, garbled or from another key: no one)
            return None
        if kind == "agent":
            return await self.agent_acting(key)
        return await self.by_credential((kind, key))

    # Single sign-on settings

    async def sso(self) -> dict[str, Any] | None:
        """The provider (no secret), or None when single sign-on is not set up."""
        async with self._sessionmaker() as session:
            row = await session.get(HubSetting, SSO_KEY)
        if row is None:
            return None
        config = json.loads(row.value)
        config.pop("client_secret_enc", None)
        return config

    async def sso_secret(self) -> str | None:
        async with self._sessionmaker() as session:
            row = await session.get(HubSetting, SSO_KEY)
        enc = json.loads(row.value).get("client_secret_enc") if row else None
        return self._box.decrypt(base64.b64decode(enc)).decode() if enc else None

    async def save_sso(self, config: dict[str, Any] | None, secret: str | None) -> None:
        """`secret` None keeps the saved one; `config` None turns single sign-on off."""
        async with self._sessionmaker() as session:
            if config is None:
                await session.execute(delete(HubSetting).where(HubSetting.key == SSO_KEY))
            else:
                old = await session.get(HubSetting, SSO_KEY)
                enc = (
                    base64.b64encode(self._box.encrypt(secret.encode())).decode()
                    if secret
                    else (json.loads(old.value).get("client_secret_enc") if old else None)
                )
                value = config | {"client_secret_enc": enc}
                await session.merge(HubSetting(key=SSO_KEY, value=json.dumps(value)))
            await session.commit()
