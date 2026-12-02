"""The apps that registered with this hub: kept so an app that is down after a hub restart
shows as not responding, not as missing."""

from datetime import datetime

from sqlalchemy import DateTime, String, Text
from sqlalchemy.orm import Mapped, mapped_column

from omnikrux.db import Base


class AppRecord(Base):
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
