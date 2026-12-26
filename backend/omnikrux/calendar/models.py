"""Calendar's own tables (provider events are never stored). Kept identical to
`migrations/versions/c0001_baseline.py`; a later change is a new migration file."""

from datetime import UTC, date, datetime
from typing import ClassVar

from sqlalchemy import JSON, Boolean, Date, DateTime, Index, Integer, String, Text, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column

from omnikrux.db import Base

Day = date  # `KeyDate.date` hides the type's name inside its class


def now() -> datetime:
    return datetime.now(UTC)


def utc(moment: datetime | None) -> datetime | None:
    """SQLite hands datetimes back without their zone; they were written in UTC."""
    if moment is None or moment.tzinfo is not None:
        return moment
    return moment.replace(tzinfo=UTC)


class Setting(Base):
    __tablename__ = "calendar_settings"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[str] = mapped_column(String)


class Task(Base):
    __tablename__ = "calendar_tasks"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    lane: Mapped[str] = mapped_column(String)  # a calendar_columns key
    position: Mapped[int] = mapped_column(Integer)
    due_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    label: Mapped[str | None] = mapped_column(String, nullable=True)
    notes: Mapped[str] = mapped_column(Text, default="")
    steps: Mapped[list] = mapped_column(JSON, default=list)
    checklist_id: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_id: Mapped[str | None] = mapped_column(String, nullable=True)  # an OmniKrux account
    owner: Mapped[str | None] = mapped_column(String, nullable=True)  # their name when set
    link: Mapped[str | None] = mapped_column(
        String, nullable=True
    )  # "#/email/..": a task made from a mail
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    # goes up by one with every saved change; a form that saw an older one is refused
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    __mapper_args__: ClassVar[dict] = {"version_id_col": version}


class BoardColumn(Base):
    """The board's columns, in order. The last one counts as done."""

    __tablename__ = "calendar_columns"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    position: Mapped[int] = mapped_column(Integer)


class Note(Base):
    __tablename__ = "calendar_notes"
    __table_args__ = (UniqueConstraint("target_kind", "target_key", name="uq_calendar_notes"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    target_kind: Mapped[str] = mapped_column(String)  # day, event
    target_key: Mapped[str] = mapped_column(String)
    text: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Reminder(Base):
    __tablename__ = "calendar_reminders"
    __table_args__ = (UniqueConstraint("target_kind", "target_key", name="uq_calendar_reminders"),)
    id: Mapped[str] = mapped_column(String, primary_key=True)
    target_kind: Mapped[str] = mapped_column(String)  # task, event, window
    target_key: Mapped[str] = mapped_column(String)
    when_kind: Mapped[str] = mapped_column(String)
    time_of_day: Mapped[str | None] = mapped_column(String, nullable=True)
    at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    channels: Mapped[list | None] = mapped_column(JSON, nullable=True)
    fire_at: Mapped[datetime] = mapped_column(DateTime)
    state: Mapped[str] = mapped_column(String)  # pending, sending, sent, failed, cancelled
    late: Mapped[bool] = mapped_column(Boolean, default=False)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    seen: Mapped[bool] = mapped_column(Boolean, default=False)


class Checklist(Base):
    __tablename__ = "calendar_checklists"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    label: Mapped[str | None] = mapped_column(String, nullable=True)
    steps: Mapped[list] = mapped_column(JSON, default=list)
    every: Mapped[str] = mapped_column(String)  # week, month, quarter
    day: Mapped[int] = mapped_column(Integer)
    due_after_days: Mapped[int] = mapped_column(Integer, default=0)
    during_freeze: Mapped[bool] = mapped_column(Boolean, default=False)
    start_on: Mapped[date] = mapped_column(Date)
    every_n: Mapped[int] = mapped_column(Integer, default=1)  # custom cycle: every N units
    every_unit: Mapped[str | None] = mapped_column(
        String, nullable=True
    )  # day, week, month, weekdays
    weekdays: Mapped[list | None] = mapped_column(
        JSON, nullable=True
    )  # custom weekdays, 0 = Monday
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class ChecklistRun(Base):
    __tablename__ = "calendar_checklist_runs"
    checklist_id: Mapped[str] = mapped_column(String, primary_key=True)
    occurrence: Mapped[date] = mapped_column(Date, primary_key=True)
    state: Mapped[str] = mapped_column(String)  # created, skipped
    task_id: Mapped[str | None] = mapped_column(String, nullable=True)


class Window(Base):
    __tablename__ = "calendar_windows"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # maintenance, code_freeze, maintenance_freeze
    title: Mapped[str] = mapped_column(String)
    starts_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    start_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    end_date: Mapped[date | None] = mapped_column(Date, nullable=True)
    change_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    systems: Mapped[list] = mapped_column(JSON, default=list)
    applies_to: Mapped[str | None] = mapped_column(String, nullable=True)
    exceptions: Mapped[str | None] = mapped_column(String, nullable=True)
    linked_task_id: Mapped[str | None] = mapped_column(String, nullable=True)
    quiet: Mapped[bool] = mapped_column(Boolean, default=False, server_default="0")
    notes: Mapped[str] = mapped_column(Text, default="")


class Shift(Base):
    """One on-call stretch: any start, any length, Primary or Secondary. Within a role an override
    wins over the shift it covers; otherwise, where shifts overlap, the one added last wins."""

    __tablename__ = "calendar_shifts"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)  # the person's name, kept when the person is removed
    person_id: Mapped[str | None] = mapped_column(String, nullable=True)
    role: Mapped[str] = mapped_column(String, default="primary")  # primary, secondary
    override_of: Mapped[str | None] = mapped_column(String, nullable=True)
    starts_at: Mapped[datetime] = mapped_column(DateTime)
    ends_at: Mapped[datetime] = mapped_column(DateTime)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Person(Base):
    __tablename__ = "calendar_people"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    email: Mapped[str] = mapped_column(String, default="")
    phone: Mapped[str] = mapped_column(String, default="")
    pager: Mapped[str] = mapped_column(String, default="")
    role: Mapped[str] = mapped_column(String, default="")  # free text: SRE, DBA
    # The old single "Me" mark, from before accounts; `time_off.my_record` turns it into a join.
    is_me: Mapped[bool] = mapped_column(Boolean, default=False)
    account_id: Mapped[str | None] = mapped_column(String, index=True, unique=True)
    approver_id: Mapped[str | None] = mapped_column(String, nullable=True)  # an OmniKrux account
    approver: Mapped[str | None] = mapped_column(String, nullable=True)  # their name when set
    pto_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    national_days: Mapped[int | None] = mapped_column(Integer, nullable=True)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Pto(Base):
    """Days off, whole local days. Kept in OmniKrux, never written to a provider."""

    __tablename__ = "calendar_pto"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    person_id: Mapped[str] = mapped_column(String)
    kind: Mapped[str] = mapped_column(String)  # vacation, national, sick, other
    start_date: Mapped[date] = mapped_column(Date)
    end_date: Mapped[date] = mapped_column(Date)
    note: Mapped[str] = mapped_column(Text, default="")
    state: Mapped[str] = mapped_column(String, default="approved")  # requested, approved, rejected
    reason: Mapped[str] = mapped_column(Text, default="")  # why it was rejected
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)  # None: saved at once
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class KeyDate(Base):
    __tablename__ = "calendar_key_dates"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    date: Mapped[Day] = mapped_column(Date)  # the occurrence that is coming
    day: Mapped[int] = mapped_column(Integer)  # the day of month it was given, kept past February
    repeats: Mapped[str] = mapped_column(String)  # never, monthly, yearly
    notice_days: Mapped[int] = mapped_column(Integer)
    owner_id: Mapped[str] = mapped_column(String)
    owner: Mapped[str] = mapped_column(String)
    amount: Mapped[str] = mapped_column(String)
    link: Mapped[str] = mapped_column(String)
    note: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(String)  # active, done, cancelled
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    # X231: set when another app keeps the name and date (the app's id, and its own id for it)
    source: Mapped[str | None] = mapped_column(String, nullable=True)
    source_id: Mapped[str | None] = mapped_column(String, nullable=True)
    version: Mapped[int] = mapped_column(Integer, default=1, server_default="1")
    __table_args__ = (Index("uq_calendar_key_date_source", "source", "source_id", unique=True),)
    __mapper_args__: ClassVar[dict] = {"version_id_col": version}


class KeyDateRun(Base):
    """The task made for one occurrence of a key date."""

    __tablename__ = "calendar_key_date_runs"
    key_date_id: Mapped[str] = mapped_column(String, primary_key=True)
    occurrence: Mapped[date] = mapped_column(Date, primary_key=True)
    task_id: Mapped[str] = mapped_column(String)
    settled: Mapped[bool] = mapped_column(Boolean, default=False)


class Dropped(Base):
    __tablename__ = "calendar_dropped"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    text: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)


class TeamEvent(Base):
    """One event of the built-in Team calendar, as an iCalendar file."""

    __tablename__ = "calendar_team_events"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    ics: Mapped[str] = mapped_column(Text)


class Link(Base):
    """A secret address that opens without sign-in (C21): a person's own feed for their phone, or
    a read-only board. Only the digest of the address is kept."""

    __tablename__ = "calendar_links"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)  # feed, board
    person_id: Mapped[str | None] = mapped_column(String, nullable=True)  # a feed's account
    parts: Mapped[list] = mapped_column(
        JSON, default=list
    )  # a feed's: tasks, oncall, daysoff, team
    title: Mapped[str] = mapped_column(String, default="")  # a board link's
    secret_digest: Mapped[str] = mapped_column(String, unique=True)
    ends_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    created_by: Mapped[str] = mapped_column(String)  # an OmniKrux account
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
