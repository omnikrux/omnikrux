"""The Assistant's tables. Kept identical to `migrations/versions/`."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    Integer,
    LargeBinary,
    String,
    Text,
    false,
    true,
)
from sqlalchemy.orm import Mapped, mapped_column

from omnikrux.db import Base


def now() -> datetime:
    return datetime.now(UTC).replace(tzinfo=None)


def new_id() -> str:
    return uuid.uuid4().hex


class Provider(Base):
    """A model provider. `key_enc` is write only: it never leaves the app, `key_last4` is shown."""

    __tablename__ = "assistant_providers"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # openai_compatible, ollama, lmstudio, llamacpp
    name: Mapped[str] = mapped_column(String)
    base_url: Mapped[str] = mapped_column(String)
    scope: Mapped[str] = mapped_column(String)  # team or personal
    owner: Mapped[str | None] = mapped_column(String, nullable=True, index=True)  # personal only
    roles: Mapped[list | None] = mapped_column(JSON, nullable=True)  # team: null is everyone
    key_enc: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)
    key_last4: Mapped[str | None] = mapped_column(String, nullable=True)
    local: Mapped[bool] = mapped_column(Boolean, default=False)  # runs on the team's own machine
    on_network: Mapped[bool] = mapped_column(Boolean, default=False)
    data_allow: Mapped[list] = mapped_column(JSON)  # apps whose data may be sent here
    mail_consent_by: Mapped[str | None] = mapped_column(String, nullable=True)
    mail_consent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cap_tokens: Mapped[int | None] = mapped_column(Integer, nullable=True)
    cap_per: Mapped[str] = mapped_column(String, default="everyone")  # everyone or person
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    checked_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    check_error: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)


class ProviderModel(Base):
    """A model a provider listed, what the probe found, and the person's override."""

    __tablename__ = "assistant_models"
    provider_id: Mapped[str] = mapped_column(String, primary_key=True)
    model_id: Mapped[str] = mapped_column(String, primary_key=True)
    tools: Mapped[str] = mapped_column(String)  # native, prompted, none
    context: Mapped[int | None] = mapped_column(Integer, nullable=True)  # null: unknown
    override_tools: Mapped[str | None] = mapped_column(String, nullable=True)
    override_context: Mapped[int | None] = mapped_column(Integer, nullable=True)
    pictures: Mapped[bool | None] = mapped_column(Boolean, nullable=True)  # null: not known
    # USD per million tokens, typed by a person (X230); null: no price, never counted as free.
    price_in: Mapped[float | None] = mapped_column(Float, nullable=True)
    price_out: Mapped[float | None] = mapped_column(Float, nullable=True)


class Usage(Base):
    """Tokens per provider, person and month; `estimated` is the part counted as characters/4."""

    __tablename__ = "assistant_usage"
    provider_id: Mapped[str] = mapped_column(String, primary_key=True)
    person: Mapped[str] = mapped_column(String, primary_key=True)
    month: Mapped[str] = mapped_column(String, primary_key=True)  # 2026-12
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    estimated: Mapped[int] = mapped_column(Integer, default=0)
    cost_micros: Mapped[int] = mapped_column(Integer, default=0)  # millionths of a dollar
    unpriced_tokens: Mapped[int] = mapped_column(Integer, default=0)  # the model had no price


class Setting(Base):
    __tablename__ = "assistant_settings"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)


class Conversation(Base):
    """One person's chat; kept as long as the retention setting says (D29)."""

    __tablename__ = "assistant_conversations"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    person: Mapped[str] = mapped_column(String, index=True)
    title: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now, index=True)
    favourite: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    archived: Mapped[bool] = mapped_column(Boolean, default=False, server_default=false())
    uses_apps: Mapped[bool] = mapped_column(Boolean, default=True, server_default=true())
    folder: Mapped[str | None] = mapped_column(String(60), nullable=True)  # no folder table
    # What the model gets in place of the messages up to `summary_upto`, and whose data is in it
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    summary_upto: Mapped[int | None] = mapped_column(Integer, nullable=True)
    summary_apps: Mapped[list | None] = mapped_column(JSON, nullable=True)


class Message(Base):
    """A said line; `meta` on an answer holds the model, the tools used and the sources read."""

    __tablename__ = "assistant_messages"
    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    conversation_id: Mapped[str] = mapped_column(String, index=True)
    role: Mapped[str] = mapped_column(String)  # user, assistant or applied (window only)
    text: Mapped[str] = mapped_column(String)
    meta: Mapped[dict] = mapped_column(JSON, default=dict)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class File(Base):
    """A file or picture on a person's message; deleted with its message and its chat."""

    __tablename__ = "assistant_files"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    person: Mapped[str] = mapped_column(String)
    conversation_id: Mapped[str] = mapped_column(String, index=True)
    message_id: Mapped[int] = mapped_column(Integer, index=True)
    name: Mapped[str] = mapped_column(String(255))
    type: Mapped[str] = mapped_column(String)  # what the bytes are, never what the person said
    size: Mapped[int] = mapped_column(Integer)
    data: Mapped[bytes] = mapped_column(LargeBinary)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Draft(Base):
    """A change the assistant prepared for one person: never applied here (D23), 24 hours. Its
    `state` is waiting, applied or dismissed; a waiting one past `expires_at` reads as expired."""

    __tablename__ = "assistant_drafts"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    person: Mapped[str] = mapped_column(String, index=True)
    conversation_id: Mapped[str | None] = mapped_column(String, nullable=True)
    app: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    ref: Mapped[dict] = mapped_column(
        JSON
    )  # {kind, cluster, namespace, name, id}, as the shell has
    args: Mapped[dict] = mapped_column(JSON)
    plan: Mapped[dict] = mapped_column(JSON)  # the app's plan answer, secrets masked
    destructive: Mapped[bool] = mapped_column(Boolean)
    production: Mapped[bool] = mapped_column(Boolean)
    confirm: Mapped[str | None] = mapped_column(String, nullable=True)  # what the person types
    prepared_after: Mapped[list] = mapped_column(JSON)  # [{source, at}] read before it (D28)
    source: Mapped[str | None] = mapped_column(String, nullable=True)  # MCP: the client's name
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    expires_at: Mapped[datetime] = mapped_column(DateTime, index=True)
    state: Mapped[str] = mapped_column(String, default="waiting", server_default="waiting")
    made: Mapped[dict | None] = mapped_column(JSON, nullable=True)  # {id, name} once applied
    # The pack's {plan, method, path} at prepare time: the browser applies only through these.
    route: Mapped[dict | None] = mapped_column(JSON, nullable=True)
    next_step: Mapped[str | None] = mapped_column(String, nullable=True)  # the change's `then`
    # The person's own agent's hub token, for a draft made over MCP: only those may apply
    # without the click, and only through the hub (X172).
    token_id: Mapped[str | None] = mapped_column(String, nullable=True)


class Connection(Base):
    """A person's own agent over MCP (D30): one hub token, its client and its tool switches.
    Keyed by the token and its maker, so a row someone else made for that token never counts."""

    __tablename__ = "assistant_connections"
    token_id: Mapped[str] = mapped_column(String, primary_key=True)
    person: Mapped[str] = mapped_column(String, primary_key=True)
    client: Mapped[str] = mapped_column(String)  # "Claude Code", as the person or the client said
    name: Mapped[str] = mapped_column(String)
    groups: Mapped[list] = mapped_column(JSON)  # switched on: "read:<app>", "changes"
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
