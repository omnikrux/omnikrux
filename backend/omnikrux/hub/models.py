"""The hub's own tables: registered apps, its settings, mail and calendar accounts, notification
channels, notices, and who may sign in (people, sessions, grants, service tokens)."""

from datetime import datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column

from omnikrux.db import Base


class AppRecord(Base):
    """An app kept so one that is down after a hub restart shows as not responding."""

    __tablename__ = "hub_apps"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    version: Mapped[str] = mapped_column(String)
    needs_hub: Mapped[str] = mapped_column(String)
    base_url: Mapped[str] = mapped_column(String)
    prefixes: Mapped[str] = mapped_column(Text)  # JSON list
    ui_entry: Mapped[str] = mapped_column(String)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_answer_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    needs: Mapped[str] = mapped_column(Text, default="[]")  # JSON list


class HubSetting(Base):
    __tablename__ = "hub_settings"

    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(Text)


COMPLIANCE_KEY = "compliance"  # the compliance mode switch, JSON


class OAuthClientRecord(Base):
    __tablename__ = "hub_oauth_clients"

    provider: Mapped[str] = mapped_column(String, primary_key=True)
    client_id: Mapped[str] = mapped_column(String)
    client_secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)


class AccountRecord(Base):
    __tablename__ = "hub_accounts"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    provider: Mapped[str] = mapped_column(String)
    address: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    state: Mapped[str] = mapped_column(String)
    needs: Mapped[list] = mapped_column(JSON)
    used_by: Mapped[list] = mapped_column(JSON)
    secret_enc: Mapped[bytes] = mapped_column(LargeBinary)
    server: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # The person who connected it (a hub_users id); none is the break-glass administrator.
    owner_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # [{"kind": "user" | "group", "id": user id or group name}]: who else may use it
    shared_with: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")
    # Same shape: who sees only when the calendar is busy, never why (never in `shared_with` too)
    busy_with: Mapped[list] = mapped_column(JSON, default=list, server_default="[]")


class ChannelRecord(Base):
    __tablename__ = "hub_channels"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    settings: Mapped[dict] = mapped_column(JSON)
    secret_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    is_default: Mapped[bool] = mapped_column(Boolean)
    last_ok: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    last_message: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # The person who set it up (a hub_users id): an email channel sends only while they may use
    # its account.
    created_by: Mapped[str | None] = mapped_column(String, nullable=True)


class NoticeRecord(Base):
    __tablename__ = "hub_notices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    app: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    when: Mapped[str | None] = mapped_column(String, nullable=True)
    link: Mapped[str | None] = mapped_column(String, nullable=True)
    level: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    # About a personal account: shown only to the people who may use it
    account_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # Where it happened, for apps that scope their roles: only people whose grant covers it see it
    cluster: Mapped[str | None] = mapped_column(String, nullable=True)
    namespace: Mapped[str | None] = mapped_column(String, nullable=True)
    environment: Mapped[str | None] = mapped_column(String, nullable=True)


class NoticeState(Base):
    """One person's read and dismissed state of one notice (a hub_users or token id)."""

    __tablename__ = "hub_notice_states"

    notice_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_id: Mapped[str] = mapped_column(String, primary_key=True)
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    dismissed: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class UserRecord(Base):
    """A person: signed in once through single sign-on, invited with a local account, or the
    break-glass administrator."""

    __tablename__ = "hub_users"
    __table_args__ = (UniqueConstraint("issuer", "subject"),)

    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # "sso", "local" (invited) or "break_glass"
    issuer: Mapped[str] = mapped_column(String)  # "local" for break-glass and invited people
    subject: Mapped[str] = mapped_column(String)  # the provider's id, the username or the email
    # The directory's id for them (Entra's oid; elsewhere the subject), None before G2 sign-ins.
    directory_id: Mapped[str | None] = mapped_column(String, nullable=True)
    email: Mapped[str | None] = mapped_column(String, nullable=True)
    name: Mapped[str] = mapped_column(String)
    groups: Mapped[list] = mapped_column(JSON, default=list)
    password_hash: Mapped[str | None] = mapped_column(String, nullable=True)
    totp_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    totp_step: Mapped[int] = mapped_column(Integer, default=0)  # the last code used (no replay)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


class SessionRecord(Base):
    """A signed-in browser; `id` is the SHA-256 of its cookie, never the cookie itself."""

    __tablename__ = "hub_sessions"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    user_id: Mapped[str] = mapped_column(String, index=True)
    method: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    last_seen_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class InviteRecord(Base):
    """A one-time link to a local account; `hash` is the SHA-256 of the link's secret. With
    `user_id` it resets that person's password and authenticator instead of making a new one."""

    __tablename__ = "hub_invites"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    hash: Mapped[str] = mapped_column(String, unique=True)
    email: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    grants: Mapped[list] = mapped_column(JSON)  # Grant.out() of each, given on acceptance
    user_id: Mapped[str | None] = mapped_column(String, nullable=True)
    created_by: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class GrantRecord(Base):
    """A role on an app (and scope) for a user, a group or a service token."""

    __tablename__ = "hub_grants"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    subject_kind: Mapped[str] = mapped_column(String)  # "user", "group" or "token"
    subject: Mapped[str] = mapped_column(String, index=True)
    role: Mapped[str] = mapped_column(String)
    app: Mapped[str] = mapped_column(String)
    scope: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class TokenRecord(Base):
    """A service token; `hash` is the SHA-256 of the token, which is shown once."""

    __tablename__ = "hub_tokens"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    hash: Mapped[str] = mapped_column(String, unique=True)
    created_by: Mapped[str] = mapped_column(String)
    # The maker's user id: a token is cut back to what its maker still holds, on every use.
    created_by_id: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    # A personal agent's own switches (X172): set means "Ask me before applying changes" is off
    # since then, so only drafts made after it may apply; None is on, the default.
    applies_since: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    asks_delete: Mapped[bool] = mapped_column(Boolean, default=True, server_default="1")
    # A person's own read token (X230): the sign-in gate lets it only read, in every app.
    read_only: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")


class AgentApplyRecord(Base):
    """A draft a personal agent applied without the click: one row per draft, so each is applied
    at most once, and the rows of the last hour are its rate."""

    __tablename__ = "hub_agent_applies"

    draft_id: Mapped[str] = mapped_column(String, primary_key=True)
    token_id: Mapped[str] = mapped_column(String, index=True)
    app: Mapped[str] = mapped_column(String)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    outcome: Mapped[str] = mapped_column(String, default="started")  # applied, refused, failed


class SeenChange(Base):
    """A change an app saw in a place it watches (X244), also one made outside OmniKrux: what
    changed by name, with the plain values the app may show, never a hidden one."""

    __tablename__ = "hub_seen_changes"
    __table_args__ = (
        UniqueConstraint("app", "place_id", "key"),
        Index("ix_hub_seen_changes_place_id_at", "place_id", "at"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    app: Mapped[str] = mapped_column(String)
    place_kind: Mapped[str] = mapped_column(String)  # cluster, environment, server
    place_id: Mapped[str] = mapped_column(String)
    key: Mapped[str] = mapped_column(String)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    # Set: the exact time is not known, the change happened between this and `at`.
    after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    action: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    namespace: Mapped[str | None] = mapped_column(String, nullable=True)
    name: Mapped[str] = mapped_column(String)
    by: Mapped[str | None] = mapped_column(String, nullable=True)
    what: Mapped[list] = mapped_column(JSON)


class WatchSpan(Base):
    """One unbroken stretch in which an app did, or could not, watch a place: the time between
    two watching ones is a gap the timeline shows."""

    __tablename__ = "hub_watch_spans"
    __table_args__ = (UniqueConstraint("app", "place_id", "state", "since"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    app: Mapped[str] = mapped_column(String)
    place_kind: Mapped[str] = mapped_column(String)
    place_id: Mapped[str] = mapped_column(String)
    place_name: Mapped[str] = mapped_column(String)
    since: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    until: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    state: Mapped[str] = mapped_column(String)  # watching, not_watching
    why: Mapped[str | None] = mapped_column(String, nullable=True)
    blind: Mapped[list] = mapped_column(JSON)
    # Set when a place's oldest changes were deleted early (too many): known only from here.
    known_from: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
