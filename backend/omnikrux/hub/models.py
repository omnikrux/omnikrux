"""The hub's own tables: registered apps, its settings, mail and calendar accounts, notification
channels and notices."""

from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Integer, LargeBinary, String, Text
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


class NoticeRecord(Base):
    __tablename__ = "hub_notices"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    app: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    when: Mapped[str | None] = mapped_column(String, nullable=True)
    link: Mapped[str | None] = mapped_column(String, nullable=True)
    level: Mapped[str] = mapped_column(String)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
