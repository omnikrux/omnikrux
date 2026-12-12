"""The notices list behind the bell: every notify lands here, whatever its channels."""

import time
from collections.abc import Collection
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, delete, exists, func, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.hub.models import NoticeRecord, NoticeState
from omnikrux.hub.people.gate import ACCOUNT_APPS
from omnikrux.security.identity import HUB_APP, SATISFIES, Identity, can

KEEP = 500
PAGE = 100
READ_DAYS = 30
CHUNK = 200


def iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    value = value if value.tzinfo else value.replace(tzinfo=UTC)
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _sees(identity: Identity, row: NoticeRecord, held: set[str]) -> bool:
    """At least Viewer on the notice's app, covering its scope. The hub's own notices belong to
    OmniKrux; those about an account are for the people of the apps that use accounts."""
    if row.app == "hub":
        apps = ACCOUNT_APPS if row.account_id else (HUB_APP,)
    else:
        apps = (row.app,)
    scoped = any((row.cluster, row.namespace, row.environment))
    return any(
        can(
            identity,
            app,
            "viewer",
            cluster=row.cluster,
            namespace=row.namespace,
            environment=row.environment,
        )
        if scoped
        else app in held
        for app in apps
    )


class Notices:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    async def add(
        self,
        app: str,
        title: str,
        when: str | None,
        link: str | None,
        level: str,
        account_id: str | None = None,
        cluster: str | None = None,
        namespace: str | None = None,
        environment: str | None = None,
    ) -> int:
        """`account_id`: about that personal account, so only the people who may use it see it.
        `cluster`, `namespace`, `environment`: only the people whose grant covers it see it."""
        # Notices can be removed and SQLite would hand the newest id out again, which browsers
        # would take for one they already announced. The clock keeps ids from repeating.
        next_id = select(
            func.max(func.coalesce(func.max(NoticeRecord.id), 0) + 1, time.time_ns() // 1_000_000)
        ).scalar_subquery()
        async with self._sessionmaker() as session:
            row = NoticeRecord(
                id=next_id,
                app=app,
                title=title,
                when=when,
                link=link,
                level=level,
                created_at=datetime.now(UTC),
                account_id=account_id,
                cluster=cluster,
                namespace=namespace,
                environment=environment,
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
            capped = await session.execute(
                delete(NoticeRecord).where(NoticeRecord.app == app, NoticeRecord.id < oldest_kept)
            )
            if capped.rowcount:
                await self._drop_orphans(session)
            await session.commit()
            return row.id

    @staticmethod
    async def _drop_orphans(session: AsyncSession) -> None:
        await session.execute(
            delete(NoticeState).where(~exists().where(NoticeRecord.id == NoticeState.notice_id))
        )

    async def _visible(
        self,
        session: AsyncSession,
        identity: Identity | None,
        accounts: Collection[str] | None,
        *,
        after: int | None = None,
        only: int | None = None,
        limit: int | None = PAGE,
    ) -> list[tuple[NoticeRecord, NoticeState | None]]:
        """The newest `limit` notices (all of them when None) this person may see and has not dismissed, with their own
        state. Rows are fetched in chunks and checked one by one until the page is full, so
        paging stays right after the grant filter."""
        if identity is None:
            return []
        held = {g.app for g in identity.grants if "viewer" in SATISFIES[g.role]}
        stored = (held - {HUB_APP}) | ({"hub"} if held & ACCOUNT_APPS else set())
        query = (
            select(NoticeRecord, NoticeState)
            .outerjoin(
                NoticeState,
                and_(
                    NoticeState.notice_id == NoticeRecord.id, NoticeState.person_id == identity.id
                ),
            )
            .where(NoticeRecord.app.in_(stored), NoticeState.dismissed.is_not(True))
            .order_by(NoticeRecord.id.desc())
            .limit(CHUNK)
        )
        if accounts is not None:
            query = query.where(
                NoticeRecord.account_id.is_(None) | NoticeRecord.account_id.in_(list(accounts))
            )
        if after is not None:
            query = query.where(NoticeRecord.id > after)
        if only is not None:
            query = query.where(NoticeRecord.id == only)
        found: list[tuple[NoticeRecord, NoticeState | None]] = []
        below: int | None = None
        while limit is None or len(found) < limit:
            page = query if below is None else query.where(NoticeRecord.id < below)
            rows = (await session.execute(page)).all()
            found += [(n, s) for n, s in rows if _sees(identity, n, held)]
            found = found if limit is None else found[:limit]
            if len(rows) < CHUNK:
                break
            below = rows[-1][0].id
        return found

    async def list(
        self,
        identity: Identity | None,
        after: int | None = None,
        limit: int = PAGE,
        accounts: Collection[str] | None = None,
    ) -> list[dict]:
        """What `identity` sees, with their own read state. `accounts`: the personal accounts
        the reader may use; notices about others are left out. None leaves none out."""
        expired = datetime.now(UTC) - timedelta(days=READ_DAYS)
        async with self._sessionmaker() as session:
            # Read state is per person, so a notice ages out once someone has read it.
            read_by_someone = exists().where(
                NoticeState.notice_id == NoticeRecord.id, NoticeState.read_at.is_not(None)
            )
            aged = await session.execute(
                delete(NoticeRecord).where(NoticeRecord.created_at < expired, read_by_someone)
            )
            if aged.rowcount:
                await self._drop_orphans(session)
            await session.commit()
            rows = await self._visible(
                session, identity, accounts, after=after, limit=min(limit, PAGE)
            )
        return [
            {
                "id": row.id,
                "app": row.app,
                "title": row.title,
                "when": row.when,
                "link": row.link,
                "level": row.level,
                "created_at": iso(row.created_at),
                "read": state is not None and state.read_at is not None,
            }
            for row, state in rows
        ]

    async def _set(
        self, session: AsyncSession, person: str, ids: Collection[int], **values
    ) -> None:
        rows = [{"notice_id": i, "person_id": person, "dismissed": False, **values} for i in ids]
        await session.execute(
            insert(NoticeState)
            .values(rows)
            .on_conflict_do_update(index_elements=["notice_id", "person_id"], set_=values)
        )

    async def mark_read(
        self,
        identity: Identity | None,
        accounts: Collection[str] | None,
        notice_id: int | None = None,
    ) -> None:
        """One notice, or all this person sees when `notice_id` is None; only their own state."""
        async with self._sessionmaker() as session:
            rows = await self._visible(session, identity, accounts, only=notice_id, limit=None)
            unread = [n.id for n, s in rows if s is None or s.read_at is None]
            if identity is not None and unread:
                await self._set(session, identity.id, unread, read_at=datetime.now(UTC))
                await session.commit()

    async def dismiss(
        self,
        identity: Identity | None,
        accounts: Collection[str] | None,
        notice_id: int | None = None,
    ) -> None:
        """Hides one notice from this person, or every one they have read when `notice_id` is
        None. A notice they cannot see is left alone, as if it were already gone."""
        async with self._sessionmaker() as session:
            rows = await self._visible(session, identity, accounts, only=notice_id, limit=None)
            ids = [n.id for n, s in rows if notice_id is not None or (s and s.read_at)]
            if identity is not None and ids:
                await self._set(session, identity.id, ids, dismissed=True)
                await session.commit()
