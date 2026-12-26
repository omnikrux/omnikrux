"""Compliance's own tables. Kept identical to `migrations/versions/`; a change is a
new migration file."""

from datetime import UTC, date, datetime

from sqlalchemy import JSON, Boolean, Date, DateTime, Integer, LargeBinary, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from omnikrux.db import Base


def now() -> datetime:
    return datetime.now(UTC)


def utc(moment: datetime | None) -> datetime | None:
    """SQLite hands datetimes back without their zone; they were written in UTC."""
    return moment if moment is None or moment.tzinfo else moment.replace(tzinfo=UTC)


class Scan(Base):
    """One run of the process, kept as dated evidence: the facts read and every result."""

    __tablename__ = "compliance_scans"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    started_at: Mapped[datetime] = mapped_column(DateTime)
    finished_at: Mapped[datetime] = mapped_column(DateTime)
    started_by: Mapped[str] = mapped_column(String)
    facts: Mapped[dict] = mapped_column(JSON)  # {"unread": why} when the hub could not be read
    results: Mapped[list] = mapped_column(JSON)


class Task(Base):
    """Work for an issue: closed by the scan once its check passes, or by an attestation."""

    __tablename__ = "compliance_tasks"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    check_id: Mapped[str] = mapped_column(String)
    target: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str] = mapped_column(String)
    owner: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_id: Mapped[str | None] = mapped_column(String, nullable=True)  # a person in OmniKrux
    due: Mapped[date | None] = mapped_column(Date, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)
    done_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    done_by: Mapped[str | None] = mapped_column(String, nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)  # what was attested
    reminded_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)  # asked by hand


class Risk(Base):
    """An accepted issue in the risk register: why, whose, until when."""

    __tablename__ = "compliance_risks"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    check_id: Mapped[str] = mapped_column(String)
    target: Mapped[str | None] = mapped_column(String, nullable=True)
    title: Mapped[str] = mapped_column(String)
    reason: Mapped[str] = mapped_column(Text)
    owner: Mapped[str] = mapped_column(String)
    owner_id: Mapped[str | None] = mapped_column(String, nullable=True)
    expires: Mapped[date] = mapped_column(Date)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)
    ended_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    ended_by: Mapped[str | None] = mapped_column(String, nullable=True)


class Record(Base):
    """One entry of a `documents.RECORDS` kind: a risk, an incident, an audit period, ..."""

    __tablename__ = "compliance_records"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    kind: Mapped[str] = mapped_column(String)
    fields: Mapped[dict] = mapped_column(JSON)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_by: Mapped[str] = mapped_column(String)


class Policy(Base):
    """A policy's draft and owner; what people accept are its `PolicyVersion`s."""

    __tablename__ = "compliance_policies"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    # A company's own policy has both; a library one takes them from documents.py.
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    controls: Mapped[list | None] = mapped_column(JSON, nullable=True)
    draft: Mapped[str] = mapped_column(Text)
    owner: Mapped[str | None] = mapped_column(String, nullable=True)
    owner_id: Mapped[str | None] = mapped_column(String, nullable=True)
    review_due: Mapped[date | None] = mapped_column(Date, nullable=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    updated_by: Mapped[str] = mapped_column(String)


class PolicyVersion(Base):
    __tablename__ = "compliance_policy_versions"
    policy_id: Mapped[str] = mapped_column(String, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    body: Mapped[str] = mapped_column(Text)
    published_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    published_by: Mapped[str] = mapped_column(String)


class Ack(Base):
    """A person accepted a policy version, or confirmed a training (item "training:<id>")."""

    __tablename__ = "compliance_acks"
    item: Mapped[str] = mapped_column(String, primary_key=True)
    version: Mapped[int] = mapped_column(Integer, primary_key=True)
    person_id: Mapped[str] = mapped_column(String, primary_key=True)
    person: Mapped[str] = mapped_column(String)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)


class Evidence(Base):
    """An uploaded file, encrypted with the app's secret key. In the database, so a backup has it."""

    __tablename__ = "compliance_evidence"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    name: Mapped[str] = mapped_column(String)
    size: Mapped[int] = mapped_column(Integer)
    sha256: Mapped[str] = mapped_column(String)
    controls: Mapped[list] = mapped_column(JSON)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    evidence_date: Mapped[date] = mapped_column(Date)
    added_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    added_by: Mapped[str] = mapped_column(String)
    data: Mapped[bytes] = mapped_column(LargeBinary, deferred=True)


class AccessState(Base):
    """The Access area's own values: "read" (the latest read of who reaches what, replaced by
    each scan) and "prefix:<cluster id>" (the OIDC prefix that cluster puts on user and group
    names)."""

    __tablename__ = "compliance_access_state"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    value: Mapped[dict] = mapped_column(JSON)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    by: Mapped[str] = mapped_column(String)


class Link(Base):
    """A Compliance Admin's word on one subject: the person it is, or that it is a service
    identity and whose. Area "people" marks a person kept outside the directory on purpose."""

    __tablename__ = "compliance_access_links"
    area: Mapped[str] = mapped_column(String, primary_key=True)
    subject: Mapped[str] = mapped_column(String, primary_key=True)
    person: Mapped[str | None] = mapped_column(String, nullable=True)  # a person key
    service: Mapped[bool] = mapped_column(Boolean, default=False)
    owner: Mapped[str | None] = mapped_column(String, nullable=True)
    reason: Mapped[str] = mapped_column(Text)
    at: Mapped[datetime] = mapped_column(DateTime, default=now)
    by: Mapped[str] = mapped_column(String)


class Review(Base):
    """An access review of one area. Closed once every item is decided and every removal was
    seen gone on a later read: then it is evidence."""

    __tablename__ = "compliance_reviews"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    area: Mapped[str] = mapped_column(String)
    area_name: Mapped[str] = mapped_column(String)
    reviewer: Mapped[str] = mapped_column(String)  # the reviewer's email, one person in the read
    started_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    started_by: Mapped[str] = mapped_column(String)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    cancelled: Mapped[bool] = mapped_column(Boolean, default=False)  # closed without counting


class ReviewItem(Base):
    """One grant as the review found it, and the reviewer's decision."""

    __tablename__ = "compliance_review_items"
    review_id: Mapped[str] = mapped_column(String, primary_key=True)
    key: Mapped[str] = mapped_column(String, primary_key=True)
    row: Mapped[dict] = mapped_column(JSON)  # the row as read: who, what, how to remove it
    decision: Mapped[str | None] = mapped_column(String, nullable=True)  # keep or remove
    reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    decided_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    decided_by: Mapped[str | None] = mapped_column(String, nullable=True)
    gone_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    # Who decides, fixed when the review starts: None is the reviewer. An item about the
    # reviewer's own access goes to the starter's email, or to "admin" (any Admin on Compliance);
    # never to one of `not_by`, the ids of the people it is about (access.about). A NULL `not_by`
    # is a review started before this routing (g0005): it can't be decided, only cancelled.
    decider: Mapped[str | None] = mapped_column(String, nullable=True)
    not_by: Mapped[list | None] = mapped_column(JSON, nullable=True)


class Reminder(Base):
    """When a person, or a task owner without an account, was last reminded."""

    __tablename__ = "compliance_reminders"
    key: Mapped[str] = mapped_column(String, primary_key=True)
    sent_at: Mapped[datetime] = mapped_column(DateTime)


class Framework(Base):
    """A company's own list of requirements (a contract, a law, an insurer), brought in by the
    person. It points at the library's controls; it never holds a control's state."""

    __tablename__ = "compliance_frameworks"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    title: Mapped[str] = mapped_column(String)
    version: Mapped[str | None] = mapped_column(String, nullable=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=now)
    created_by: Mapped[str] = mapped_column(String)


class FrameworkItem(Base):
    __tablename__ = "compliance_framework_items"
    id: Mapped[str] = mapped_column(String, primary_key=True)
    framework_id: Mapped[str] = mapped_column(String, index=True)
    position: Mapped[int] = mapped_column(Integer)
    ref: Mapped[str] = mapped_column(String)
    title: Mapped[str] = mapped_column(String)
    text: Mapped[str | None] = mapped_column(Text, nullable=True)
    controls: Mapped[list] = mapped_column(JSON)  # library control ids; empty is "not mapped"
