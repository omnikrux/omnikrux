"""Email tables. Headers only: never a body, snippet or attachment (see the baseline)."""

from datetime import UTC, datetime

from sqlalchemy import JSON, Boolean, DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from omnikrux.db import Base


def utc(moment: datetime | None) -> datetime | None:
    """SQLite hands datetimes back without their zone; they were written in UTC."""
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


class FolderRow(Base):
    __tablename__ = "email_folder"

    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    folder_id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    role: Mapped[str] = mapped_column(String)
    parent: Mapped[str | None] = mapped_column(String)


class HeaderRow(Base):
    __tablename__ = "email_header"
    __table_args__ = (
        Index("ix_email_header_sent_at", "sent_at"),
        Index("ix_email_header_folder_sent", "account_id", "folder_id", "sent_at"),
        Index("ix_email_header_thread", "account_id", "thread_id"),
        Index("ix_email_header_unread", "unread", "account_id", "folder_id"),
    )

    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    folder_id: Mapped[str] = mapped_column(String, primary_key=True)
    message_id: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String)
    from_name: Mapped[str] = mapped_column(String)
    from_addr: Mapped[str] = mapped_column(String)
    to_count: Mapped[int] = mapped_column(Integer)
    subject: Mapped[str] = mapped_column(String)
    sent_at: Mapped[datetime] = mapped_column(DateTime)
    unread: Mapped[bool] = mapped_column(Boolean)
    flagged: Mapped[bool] = mapped_column(Boolean)
    has_attachment: Mapped[bool] = mapped_column(Boolean)
    invite: Mapped[bool] = mapped_column(Boolean)
    labels: Mapped[list] = mapped_column(JSON)
    back_at: Mapped[datetime | None] = mapped_column(DateTime)
    to_name: Mapped[str] = mapped_column(String, default="", server_default="")


class SyncRow(Base):
    __tablename__ = "email_sync"

    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    folder_id: Mapped[str] = mapped_column(String, primary_key=True)
    cursor: Mapped[str | None] = mapped_column(String)
    last_ok_at: Mapped[datetime | None] = mapped_column(DateTime)
    last_error_code: Mapped[str | None] = mapped_column(String)
    last_error: Mapped[str | None] = mapped_column(Text)


class TemplateRow(Base):
    __tablename__ = "email_template"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String)
    shortcut: Mapped[str] = mapped_column(String, unique=True)
    body: Mapped[str] = mapped_column(Text)
    position: Mapped[int] = mapped_column(Integer)


class SignatureRow(Base):
    __tablename__ = "email_signature"

    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    text: Mapped[str] = mapped_column(Text)


class JobRow(Base):
    __tablename__ = "email_job"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    kind: Mapped[str] = mapped_column(String)  # snooze | send_later
    account_id: Mapped[str] = mapped_column(String)
    message_id: Mapped[str] = mapped_column(String)  # the draft id for send_later
    folder_id: Mapped[str | None] = mapped_column(String)
    due_at: Mapped[datetime] = mapped_column(DateTime)
    tz: Mapped[str] = mapped_column(String)
    state: Mapped[str] = mapped_column(String)  # pending | running | done | missed | failed
    note: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime)


class InviteAnswerRow(Base):
    """The user's answer to an invitation mail, and whether Email put the event in Calendar."""

    __tablename__ = "email_invite_answer"

    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    message_id: Mapped[str] = mapped_column(String, primary_key=True)
    uid: Mapped[str] = mapped_column(String, index=True)
    start: Mapped[str] = mapped_column(String, default="")  # which occurrence or time was answered
    answer: Mapped[str] = mapped_column(String)  # accepted | tentative | declined
    in_calendar: Mapped[bool] = mapped_column(Boolean)


class InviteFactRow(Base):
    """What Today needs to know about an invitation mail, kept apart from the mail itself."""

    __tablename__ = "email_invite_fact"
    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    message_id: Mapped[str] = mapped_column(String, primary_key=True)
    uid: Mapped[str] = mapped_column(String)  # empty: the mail could not be read, never listed
    sequence: Mapped[int] = mapped_column(Integer)
    start: Mapped[datetime] = mapped_column(DateTime)  # UTC
    end: Mapped[datetime] = mapped_column(DateTime)  # UTC; an all day event ends at midnight
    cancelled: Mapped[bool] = mapped_column(Boolean)
    answered: Mapped[bool] = mapped_column(Boolean)  # the mail's own line for this address


class ClaimRow(Base):
    """ "I have this" (E18): who has taken a conversation of a shared mailbox. Never sent anywhere."""

    __tablename__ = "email_claim"

    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    thread_id: Mapped[str] = mapped_column(String, primary_key=True)
    person_id: Mapped[str] = mapped_column(String)
    name: Mapped[str] = mapped_column(String)
    at: Mapped[datetime] = mapped_column(DateTime)


class SenderRow(Base):
    """An address an account may send from, typed by hand (Google lists its own)."""

    __tablename__ = "email_sender"

    account_id: Mapped[str] = mapped_column(String, primary_key=True)
    address: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    position: Mapped[int] = mapped_column(Integer)
