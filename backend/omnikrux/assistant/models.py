"""The Assistant's tables. Kept identical to `migrations/versions/`."""

import uuid
from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, DateTime, Integer, LargeBinary, String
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


class Usage(Base):
    """Tokens per provider, person and month; `estimated` is the part counted as characters/4."""

    __tablename__ = "assistant_usage"
    provider_id: Mapped[str] = mapped_column(String, primary_key=True)
    person: Mapped[str] = mapped_column(String, primary_key=True)
    month: Mapped[str] = mapped_column(String, primary_key=True)  # 2026-12
    tokens: Mapped[int] = mapped_column(Integer, default=0)
    estimated: Mapped[int] = mapped_column(Integer, default=0)


class Setting(Base):
    __tablename__ = "assistant_settings"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
