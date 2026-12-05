"""The notices list behind the bell: every notify lands here, whatever its channels."""

from datetime import UTC, datetime

from sqlalchemy import delete, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.hub.models import NoticeRecord

KEEP = 500
PAGE = 100


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    value = value if value.tzinfo else value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


class Notices:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    async def add(
        self, app: str, title: str, when: str | None, link: str | None, level: str
    ) -> int:
        async with self._sessionmaker() as session:
            row = NoticeRecord(
                app=app,
                title=title,
                when=when,
                link=link,
                level=level,
                created_at=datetime.now(UTC),
            )
            session.add(row)
            await session.flush()
            # The cap is per app: a burst from one app never pushes out another app's notices.
            oldest_kept = (
                select(NoticeRecord.id)
                .where(NoticeRecord.app == app)
                .order_by(NoticeRecord.id.desc())
                .offset(KEEP - 1)
                .limit(1)
            ).scalar_subquery()
            await session.execute(
                delete(NoticeRecord).where(NoticeRecord.app == app, NoticeRecord.id < oldest_kept)
            )
            await session.commit()
            return row.id

    async def list(self, after: int | None = None, limit: int = PAGE) -> list[dict]:
        query = select(NoticeRecord).order_by(NoticeRecord.id.desc()).limit(min(limit, PAGE))
        if after is not None:
            query = query.where(NoticeRecord.id > after)
        async with self._sessionmaker() as session:
            rows = (await session.execute(query)).scalars().all()
        return [
            {
                "id": row.id,
                "app": row.app,
                "title": row.title,
                "when": row.when,
                "link": row.link,
                "level": row.level,
                "created_at": iso(row.created_at),
                "read": row.read_at is not None,
            }
            for row in rows
        ]

    async def mark_read(self, notice_id: int | None = None) -> None:
        """One notice, or all of them when `notice_id` is None."""
        query = update(NoticeRecord).where(NoticeRecord.read_at.is_(None))
        if notice_id is not None:
            query = query.where(NoticeRecord.id == notice_id)
        async with self._sessionmaker() as session:
            await session.execute(query.values(read_at=datetime.now(UTC)))
            await session.commit()
