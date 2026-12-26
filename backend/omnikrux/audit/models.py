"""The audit table: one row per change, shell, debug container, node shell, port-forward or
secret reveal."""

from datetime import datetime

from sqlalchemy import DateTime, Index, Integer, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from omnikrux.db import Base


class AuditRecord(Base):
    __tablename__ = "audit"
    __table_args__ = (Index("ix_audit_name_started_at", "name", "started_at"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    actor: Mapped[str] = mapped_column(String)
    action: Mapped[str] = mapped_column(String)
    # Which app made the entry; monitoring entries have no cluster (cluster_id is "").
    app: Mapped[str] = mapped_column(String, server_default="kubernetes")
    cluster_id: Mapped[str] = mapped_column(String, index=True)
    # Snapshots: the record still reads right after the cluster is renamed or removed.
    cluster_name: Mapped[str] = mapped_column(String)
    provider: Mapped[str] = mapped_column(String)
    namespace: Mapped[str | None] = mapped_column(String, nullable=True)  # cluster-scoped: None
    kind: Mapped[str] = mapped_column(String)
    name: Mapped[str | None] = mapped_column(String, nullable=True)
    outcome: Mapped[str] = mapped_column(String)
    message: Mapped[str | None] = mapped_column(Text, nullable=True)
    diff: Mapped[str | None] = mapped_column(Text, nullable=True)
    details: Mapped[str | None] = mapped_column(Text, nullable=True)  # JSON
    # The app process that will finish a `started` record (None: the hub or the one process).
    opened_by: Mapped[str | None] = mapped_column(String, nullable=True)
    # The hash chain (see store.py): the begin event, then the end event once finished.
    # All None: a record from before the chain.
    seq: Mapped[int | None] = mapped_column(Integer, nullable=True, unique=True, index=True)
    prev: Mapped[str | None] = mapped_column(String, nullable=True)
    hash: Mapped[str | None] = mapped_column(String, nullable=True)
    end_seq: Mapped[int | None] = mapped_column(Integer, nullable=True, unique=True, index=True)
    end_prev: Mapped[str | None] = mapped_column(String, nullable=True)
    end_hash: Mapped[str | None] = mapped_column(String, nullable=True)


class ChainHead(Base):
    """One row: the newest event of the audit chain. Every chained write updates it first, so
    writers (any process) take turns and the chain never forks; a removed newest record shows."""

    __tablename__ = "audit_chain_head"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    seq: Mapped[int] = mapped_column(Integer)
    hash: Mapped[str] = mapped_column(String)
    start_id: Mapped[int | None] = mapped_column(Integer, nullable=True)  # "chain started"
