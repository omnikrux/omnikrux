"""Projects, their links to sources, and groups on disk.

A group only lists projects: joining or leaving one never moves a project or changes its links.
Deleting a project, or a group with dashboards, goes through a review; the delete recomputes it
in the same transaction and refuses (`ReviewChanged`) when it no longer matches the token the
user saw. Either delete takes the owner's dashboards and their versions with it, and its alert
rules (for a project, also its targets in group rules); a rule still applied in a cluster blocks
the delete (`RulesInCluster`) until it is removed there. Writes that read
what a delete could remove (a link's project and source, a group's members) take the write lock
first, so a delete can't land between the read and the write."""

from __future__ import annotations

import json
import uuid
from collections import defaultdict
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, replace
from datetime import datetime, timedelta
from typing import TYPE_CHECKING

from sqlalchemy import delete, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.clusters.models import ClusterRecord
from omnikrux.monitoring.alerts.silences import (
    delete_silences,
    matchers_text,
    project_silences,
    rename_project_silences,
)
from omnikrux.monitoring.alerts.store import AlertStore
from omnikrux.monitoring.dashboards.store import DashboardStore
from omnikrux.monitoring.models import (
    AlertRuleRow,
    AlertTargetRow,
    DashboardRow,
    GroupMemberRecord,
    GroupRecord,
    ProjectRecord,
    ProjectSourceRecord,
    SourceRecord,
    lock_first,
    now,
    utc,
    writing,
)
from omnikrux.monitoring.projects.types import (
    Group,
    GroupDeleteReview,
    GroupRef,
    KeptSource,
    Link,
    Matcher,
    Project,
    ProjectDeleteReview,
    ProjectRef,
    ReviewChanged,
    RulesInCluster,
    SilenceRef,
    SourceDeleteReview,
    SourceRef,
    ToolsStayRef,
    UnknownGroup,
    UnknownProject,
    UseRef,
    review_token,
)
from omnikrux.monitoring.sources.store import NewSource, SourceStore
from omnikrux.monitoring.sources.types import (
    FilterOrigin,
    NameTaken,
    ProjectKind,
    SourceConfig,
    clean_name,
)

if TYPE_CHECKING:
    from omnikrux.monitoring.install.store import InstallStore


@dataclass(frozen=True)
class SetupLink:
    """One source of a project being set up: a saved one (`source_id`) or a new one (`new`), and
    the filter the project uses on it."""

    matchers: tuple[Matcher, ...]
    origin: FilterOrigin
    source_id: str | None = None
    new: NewSource | None = None


def _matchers_json(matchers: Iterable[Matcher]) -> str:
    return json.dumps([asdict(m) for m in matchers])


def _matchers(text: str) -> tuple[Matcher, ...]:
    return tuple(Matcher(**m) for m in json.loads(text))


def _link(row: ProjectSourceRecord) -> Link:
    return Link(
        project_id=row.project_id,
        source_id=row.source_id,
        matchers=_matchers(row.filter),
        origin=row.filter_origin,  # type: ignore[arg-type]
        created_at=utc(row.created_at),
    )


def _by_name(items: Iterable) -> tuple:
    return tuple(sorted(items, key=lambda item: (item.name.casefold(), item.id)))


def _sealed[R: (ProjectDeleteReview, SourceDeleteReview, GroupDeleteReview)](review: R) -> R:
    """The review with its token: the fingerprint of every other field."""
    fields = asdict(review)
    del fields["token"]
    return replace(review, token=review_token(fields))


async def _name_free(
    session: AsyncSession, record, kind: str, name: str, but: str | None = None
) -> None:
    """NameTaken when another project (or group) has this name, whatever its case."""
    # SQLite's lower() folds ASCII only, so the names are compared here (a few dozen rows).
    rows = await session.execute(select(record.id, record.name))
    taken = next((n for i, n in rows if n.casefold() == name.casefold() and i != but), None)
    if taken is not None:
        raise NameTaken(kind, taken)


async def _flush(session: AsyncSession, kind: str, name: str) -> None:
    try:
        await session.flush()
    except IntegrityError:
        raise NameTaken(kind, name) from None


async def _reading(
    session: AsyncSession, source_id: str, project_ids: list[str]
) -> tuple[tuple[UseRef, ...], tuple[UseRef, ...]]:
    """The dashboards and alert rules that stop getting data when the source goes. A dashboard
    query names the source, or names none and reads its project's source of that type: then it
    stops only where this is the project's one source of that type (a group dashboard: for any
    member project). A rule's target falls back to another source of the type the same way
    (`AlertSync.source_for`), so only targets in such projects are counted."""
    source_type = await session.scalar(
        select(SourceRecord.type).where(SourceRecord.id == source_id)
    )
    of_type: dict[str, int] = defaultdict(int)
    for (project_id,) in await session.execute(
        select(ProjectSourceRecord.project_id)
        .join(SourceRecord, SourceRecord.id == ProjectSourceRecord.source_id)
        .where(ProjectSourceRecord.project_id.in_(project_ids), SourceRecord.type == source_type)
    ):
        of_type[project_id] += 1
    alone = {p for p in project_ids if of_type[p] == 1}
    groups = set(
        await session.scalars(
            select(GroupMemberRecord.group_id).where(GroupMemberRecord.project_id.in_(list(alone)))
        )
    )
    owners = {
        **dict((await session.execute(select(ProjectRecord.id, ProjectRecord.name))).all()),
        **dict((await session.execute(select(GroupRecord.id, GroupRecord.name))).all()),
    }

    def reads(row: DashboardRow) -> bool:
        doc = json.loads(row.spec)
        found = [v.get("source") for v in doc.get("variables", [])] + [
            q.get("source") for p in doc.get("panels", []) for q in p.get("queries", [])
        ]
        by_type = (row.owner_kind == "project" and row.owner_id in alone) or (
            row.owner_kind == "group" and row.owner_id in groups
        )
        return any(
            isinstance(src, dict)
            and (
                src.get("id") == source_id
                or (src.get("id") is None and src.get("type") == source_type and by_type)
            )
            for src in found
        )

    # Only rows whose text can name the source are parsed (the exact check stays in `reads`).
    # By type, the document must at least name the type.
    may_read = DashboardRow.spec.contains(source_id) | (
        (
            ((DashboardRow.owner_kind == "project") & DashboardRow.owner_id.in_(list(alone)))
            | ((DashboardRow.owner_kind == "group") & DashboardRow.owner_id.in_(list(groups)))
        )
        & DashboardRow.spec.contains(source_type or "")
    )
    dashboards = [
        UseRef(row.id, row.title, owners.get(row.owner_id, ""))
        for row in await session.scalars(
            select(DashboardRow).where(
                (
                    (
                        (DashboardRow.owner_kind == "project")
                        & DashboardRow.owner_id.in_(project_ids)
                    )
                    | (
                        (DashboardRow.owner_kind == "group")
                        & DashboardRow.owner_id.in_(list(groups))
                    )
                )
                & may_read
            )
        )
        if reads(row)
    ]
    rules = [
        UseRef(id, name, owners.get(scope_id, ""))
        for id, name, scope_id in (
            await session.execute(
                select(AlertRuleRow.id, AlertRuleRow.name, AlertRuleRow.scope_id)
                .join(AlertTargetRow, AlertTargetRow.rule_id == AlertRuleRow.id)
                .where(
                    AlertTargetRow.source_id == source_id,
                    # A project with another source of the type: its targets move there.
                    AlertTargetRow.project_id.in_(list(alone)),
                    AlertRuleRow.deleted_at.is_(None),
                )
                .distinct()
            )
        ).all()
    ]
    key = lambda r: (r.name.casefold(), r.owner.casefold(), r.id)
    return tuple(sorted(dashboards, key=key)), tuple(sorted(rules, key=key))


async def _project_row(session: AsyncSession, id: str) -> ProjectRecord:
    row = await session.get(ProjectRecord, id)
    if row is None:
        raise UnknownProject(id)
    return row


async def _known_projects(session: AsyncSession, ids: Iterable[str]) -> tuple[str, ...]:
    """The ids once each, in the order given; UnknownProject for the first that doesn't exist."""
    wanted = tuple(dict.fromkeys(ids))
    found = set(await session.scalars(select(ProjectRecord.id).where(ProjectRecord.id.in_(wanted))))
    for id in wanted:
        if id not in found:
            raise UnknownProject(id)
    return wanted


class ProjectStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    def _dashboards(self, dashboards: DashboardStore | None) -> DashboardStore:
        return dashboards if dashboards is not None else DashboardStore(self._sessionmaker)

    def _alerts(self, alerts: AlertStore | None) -> AlertStore:
        return alerts if alerts is not None else AlertStore(self._sessionmaker)

    # -- reading -------------------------------------------------------------------------------

    async def _projects(self, session: AsyncSession, ids: Sequence[str] | None) -> list[Project]:
        query = select(ProjectRecord)
        links_query = select(ProjectSourceRecord).order_by(
            ProjectSourceRecord.created_at, ProjectSourceRecord.source_id
        )
        members_query = select(GroupMemberRecord)
        if ids is not None:
            query = query.where(ProjectRecord.id.in_(ids))
            links_query = links_query.where(ProjectSourceRecord.project_id.in_(ids))
            members_query = members_query.where(GroupMemberRecord.project_id.in_(ids))
        links: dict[str, list[Link]] = defaultdict(list)
        for row in await session.scalars(links_query):
            links[row.project_id].append(_link(row))
        groups: dict[str, list[str]] = defaultdict(list)
        for row in await session.scalars(members_query):
            groups[row.project_id].append(row.group_id)
        return list(
            _by_name(
                Project(
                    id=row.id,
                    name=row.name,
                    kind=row.kind,  # type: ignore[arg-type]
                    cluster_id=row.cluster_id,
                    links=tuple(links[row.id]),
                    group_ids=tuple(sorted(groups[row.id])),
                    created_at=utc(row.created_at),
                    updated_at=utc(row.updated_at),
                )
                for row in await session.scalars(query)
            )
        )

    async def list(self) -> list[Project]:
        async with self._sessionmaker() as session:
            return await self._projects(session, None)

    async def get(self, id: str) -> Project:
        async with self._sessionmaker() as session:
            found = await self._projects(session, [id])
        if not found:
            raise UnknownProject(id)
        return found[0]

    async def projects_using(self, source_id: str) -> list[ProjectRef]:
        async with self._sessionmaker() as session:
            return await self._using(session, source_id)

    async def _using(self, session: AsyncSession, source_id: str) -> list[ProjectRef]:
        rows = await session.execute(
            select(ProjectRecord.id, ProjectRecord.name)
            .join(ProjectSourceRecord, ProjectSourceRecord.project_id == ProjectRecord.id)
            .where(ProjectSourceRecord.source_id == source_id)
        )
        return list(_by_name(ProjectRef(id, name) for id, name in rows))

    # -- writing -------------------------------------------------------------------------------

    async def create(
        self,
        name: str,
        kind: ProjectKind,
        cluster_id: str | None,
        *,
        session: AsyncSession | None = None,
    ) -> Project:
        name = clean_name(name)
        moment = now()
        row = ProjectRecord(
            id=uuid.uuid4().hex,
            name=name,
            kind=kind,
            cluster_id=cluster_id,
            created_at=moment,
            updated_at=moment,
        )
        async with writing(self._sessionmaker, session) as s:
            # The name check compares case, which the unique index can't: nothing writes in between.
            await lock_first(s)
            await _name_free(s, ProjectRecord, "project", name)
            s.add(row)
            await _flush(s, "project", name)
        return Project(row.id, name, kind, cluster_id, (), (), moment, moment)

    async def rename(self, id: str, name: str) -> Project:
        name = clean_name(name)
        async with self._sessionmaker.begin() as session:
            await lock_first(session)
            row = await _project_row(session, id)
            if row.name != name:
                await _name_free(session, ProjectRecord, "project", name, but=id)
                await rename_project_silences(session, row.name, name)
                row.name = name
                row.updated_at = now()
                await _flush(session, "project", name)
        return await self.get(id)

    async def link(
        self,
        project_id: str,
        source_id: str,
        matchers: Sequence[Matcher],
        origin: FilterOrigin,
        *,
        session: AsyncSession | None = None,
        created_at: datetime | None = None,
    ) -> Link:
        """Link the source to the project with that filter, or replace the filter of an existing
        link. UnknownProject or KeyError (the source) if either doesn't exist. A new link is
        dated `created_at` (default now): links are listed in that order."""
        async with writing(self._sessionmaker, session) as s:
            await lock_first(s)
            await _project_row(s, project_id)
            if await s.get(SourceRecord, source_id) is None:
                raise KeyError(source_id)
            row = await s.get(ProjectSourceRecord, (project_id, source_id))
            if row is None:
                row = ProjectSourceRecord(
                    project_id=project_id, source_id=source_id, created_at=created_at or now()
                )
                s.add(row)
            row.filter = _matchers_json(matchers)
            row.filter_origin = origin
            await s.flush()
            return _link(row)

    async def set_up(
        self,
        name: str,
        kind: ProjectKind,
        cluster_id: str | None,
        links: Sequence[SetupLink],
        sources: SourceStore,
    ) -> Project:
        """Create the project, its new sources (created by it) and its links in one transaction:
        all of them or, on NameTaken, UnknownProject or KeyError (a saved source that is gone),
        none. The links keep the order given."""
        async with self._sessionmaker.begin() as session:
            await lock_first(session)
            project = await self.create(name, kind, cluster_id, session=session)
            moment = now()
            for i, link in enumerate(links):
                if link.new is not None:
                    new = replace(link.new, created_by_project_id=project.id)
                    source_id = (await sources.create(new, session=session)).id
                elif link.source_id is not None:
                    source_id = link.source_id
                else:
                    raise ValueError("A setup link needs a saved source or a new one")
                # One moment for the whole setup; a microsecond apart keeps the order given.
                await self.link(
                    project.id,
                    source_id,
                    link.matchers,
                    link.origin,
                    session=session,
                    created_at=moment + timedelta(microseconds=i),
                )
        return await self.get(project.id)

    async def add_source(
        self, project_id: str, new: NewSource, matchers, origin, sources
    ) -> Project:
        """Save a new source (created by the project) and link it to the project in one
        transaction: both or, on UnknownProject, neither."""
        async with self._sessionmaker.begin() as session:
            await lock_first(session)
            await _project_row(session, project_id)
            source = await sources.create(
                replace(new, created_by_project_id=project_id), session=session
            )
            await self.link(project_id, source.id, matchers, origin, session=session)
        return await self.get(project_id)

    async def unlink(self, project_id: str, source_id: str) -> None:
        """KeyError if the project doesn't link that source."""
        async with self._sessionmaker.begin() as session:
            removed = await session.scalar(
                delete(ProjectSourceRecord)
                .where(
                    ProjectSourceRecord.project_id == project_id,
                    ProjectSourceRecord.source_id == source_id,
                )
                .returning(ProjectSourceRecord.source_id)
            )
            if removed is None:
                raise KeyError((project_id, source_id))

    # -- reviews and deletes -------------------------------------------------------------------

    @staticmethod
    async def _tools_stay(
        session: AsyncSession, cluster_id: str | None, installs: InstallStore | None
    ) -> ToolsStayRef | None:
        """The tools OmniKrux installed in the project's cluster (read in the review's session),
        while OmniKrux still knows that cluster."""
        if installs is None or cluster_id is None:
            return None
        record = await installs.get(cluster_id, session=session)
        if record is None:
            return None
        name = await session.scalar(
            select(ClusterRecord.name).where(ClusterRecord.id == cluster_id)
        )
        if name is None:
            return None
        return ToolsStayRef(cluster_id=cluster_id, cluster_name=name, namespace=record.namespace)

    async def _review(
        self,
        session: AsyncSession,
        id: str,
        dashboards: DashboardStore | None = None,
        alerts: AlertStore | None = None,
        installs: InstallStore | None = None,
    ) -> ProjectDeleteReview:
        project = await _project_row(session, id)
        linked = set(
            await session.scalars(
                select(ProjectSourceRecord.source_id).where(ProjectSourceRecord.project_id == id)
            )
        )
        sources = {
            row.id: row
            for row in await session.scalars(
                select(SourceRecord).where(
                    (SourceRecord.created_by_project_id == id) | SourceRecord.id.in_(linked)
                )
            )
        }
        others: dict[str, list[str]] = defaultdict(list)
        for source_id, name in await session.execute(
            select(ProjectSourceRecord.source_id, ProjectRecord.name)
            .join(ProjectRecord, ProjectRecord.id == ProjectSourceRecord.project_id)
            .where(ProjectSourceRecord.source_id.in_(list(sources)), ProjectRecord.id != id)
        ):
            others[source_id].append(name)
        removed, kept, unlinked = [], [], []
        for row in sources.values():
            if row.created_by_project_id != id:
                unlinked.append(SourceRef(row.id, row.name))
            elif others[row.id]:
                kept.append(KeptSource(row.id, row.name, tuple(sorted(others[row.id]))))
            else:
                removed.append(SourceRef(row.id, row.name))
        groups = [
            GroupRef(group_id, name)
            for group_id, name in await session.execute(
                select(GroupRecord.id, GroupRecord.name)
                .join(GroupMemberRecord, GroupMemberRecord.group_id == GroupRecord.id)
                .where(GroupMemberRecord.project_id == id)
            )
        ]
        alert_rules, cluster_rules = await self._alerts(alerts).rule_refs(
            "project", id, session=session
        )
        review = ProjectDeleteReview(
            project_id=id,
            name=project.name,
            sources_removed=_by_name(removed),
            sources_kept=_by_name(kept),
            sources_unlinked=_by_name(unlinked),
            groups_left=_by_name(groups),
            dashboards=tuple(
                await self._dashboards(dashboards).owned_refs("project", id, session=session)
            ),
            token="",
            alert_rules=alert_rules,
            cluster_rules=cluster_rules,
            tools_stay=await self._tools_stay(session, project.cluster_id, installs),
            silences=tuple(
                SilenceRef(s.id, matchers_text(s.matchers))
                for s in await project_silences(session, project.name, now())
            ),
        )
        return _sealed(review)

    async def delete_review(
        self,
        id: str,
        dashboards: DashboardStore | None = None,
        alerts: AlertStore | None = None,
        installs: InstallStore | None = None,
    ) -> ProjectDeleteReview:
        """What deleting the project would do. UnknownProject if it doesn't exist. With
        `installs`, it says which tools OmniKrux installed in the project's cluster stay."""
        async with self._sessionmaker() as session:
            return await self._review(session, id, dashboards, alerts, installs)

    async def delete(
        self,
        id: str,
        token: str,
        sources: SourceStore,
        dashboards: DashboardStore | None = None,
        alerts: AlertStore | None = None,
        installs: InstallStore | None = None,
    ) -> ProjectDeleteReview:
        """Delete the project, the sources only it used and created, its links, its group
        memberships, its alert rules (its own and its dashboards', with their targets), its
        targets in group rules and its dashboards with their versions, in one transaction.
        ReviewChanged (nothing changed) when the review no longer matches `token`;
        RulesInCluster (nothing changed) while a rule of it is still applied in a cluster.
        Tools OmniKrux installed in the project's cluster are never touched (`installs` is only
        read, for the review's token)."""
        async with self._sessionmaker.begin() as session:
            # Write first: SQLite then holds the write lock, so nothing can change in between.
            locked = await session.scalar(
                update(ProjectRecord)
                .where(ProjectRecord.id == id)
                .values(updated_at=ProjectRecord.updated_at)
                .returning(ProjectRecord.id)
            )
            if locked is None:
                raise UnknownProject(id)
            review = await self._review(session, id, dashboards, alerts, installs)
            if review.token != token:
                raise ReviewChanged()
            if review.cluster_rules:
                raise RulesInCluster(review.cluster_rules)
            await self._alerts(alerts).delete_owned("project", id, session=session)
            await self._dashboards(dashboards).delete_owned("project", id, session=session)
            await delete_silences(session, [s.id for s in review.silences])
            for source in review.sources_removed:
                await sources.delete(source.id, session=session)
            if review.sources_kept:
                await session.execute(
                    update(SourceRecord)
                    .where(SourceRecord.id.in_([s.id for s in review.sources_kept]))
                    .values(created_by_project_id=None)
                )
            await session.execute(
                delete(ProjectSourceRecord).where(ProjectSourceRecord.project_id == id)
            )
            await session.execute(
                delete(GroupMemberRecord).where(GroupMemberRecord.project_id == id)
            )
            await session.execute(delete(ProjectRecord).where(ProjectRecord.id == id))
        return review

    async def source_delete_review(
        self, source: SourceConfig, *, session: AsyncSession | None = None
    ) -> SourceDeleteReview:
        """Which projects deleting the source would take it from. Pass the delete's own session
        to recompute it in the same transaction before deleting."""
        if session is not None:
            return await self._source_review(session, source.id, source.name)
        async with self._sessionmaker() as own:
            return await self._source_review(own, source.id, source.name)

    async def _source_review(
        self, session: AsyncSession, source_id: str, name: str
    ) -> SourceDeleteReview:
        projects = await self._using(session, source_id)
        dashboards, rules = await _reading(session, source_id, [p.id for p in projects])
        return _sealed(
            SourceDeleteReview(
                source_id,
                name,
                tuple(projects),
                token="",
                dashboards=dashboards,
                alert_rules=rules,
            )
        )

    async def unlink_review(
        self, project_id: str, source_id: str
    ) -> tuple[tuple[UseRef, ...], tuple[UseRef, ...]]:
        """The dashboards and alert rules of this project that stop getting data when the source
        is unlinked from it (the same read as a source's delete review, for one project)."""
        async with self._sessionmaker() as session:
            return await _reading(session, source_id, [project_id])

    async def delete_source(
        self, source_id: str, token: str, sources: SourceStore
    ) -> SourceDeleteReview:
        """Delete the source and every project's link to it, in one transaction. KeyError if it
        doesn't exist; ReviewChanged (nothing changed) when the review no longer matches `token`."""
        async with self._sessionmaker.begin() as session:
            # Write first: SQLite then holds the write lock, so no link can be made in between.
            name = await session.scalar(
                update(SourceRecord)
                .where(SourceRecord.id == source_id)
                .values(updated_at=SourceRecord.updated_at)
                .returning(SourceRecord.name)
            )
            if name is None:
                raise KeyError(source_id)
            review = await self._source_review(session, source_id, name)
            if review.token != token:
                raise ReviewChanged()
            await sources.delete(source_id, session=session)
        return review


class GroupStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession]) -> None:
        self._sessionmaker = sessionmaker

    def _dashboards(self, dashboards: DashboardStore | None) -> DashboardStore:
        return dashboards if dashboards is not None else DashboardStore(self._sessionmaker)

    def _alerts(self, alerts: AlertStore | None) -> AlertStore:
        return alerts if alerts is not None else AlertStore(self._sessionmaker)

    async def _groups(self, session: AsyncSession, ids: Sequence[str] | None) -> list[Group]:
        query = select(GroupRecord)
        members_query = select(GroupMemberRecord)
        if ids is not None:
            query = query.where(GroupRecord.id.in_(ids))
            members_query = members_query.where(GroupMemberRecord.group_id.in_(ids))
        members: dict[str, list[str]] = defaultdict(list)
        for row in await session.scalars(members_query):
            members[row.group_id].append(row.project_id)
        return list(
            _by_name(
                Group(
                    id=row.id,
                    name=row.name,
                    project_ids=tuple(sorted(members[row.id])),
                    created_at=utc(row.created_at),
                    updated_at=utc(row.updated_at),
                )
                for row in await session.scalars(query)
            )
        )

    async def list(self) -> list[Group]:
        async with self._sessionmaker() as session:
            return await self._groups(session, None)

    async def get(self, id: str) -> Group:
        async with self._sessionmaker() as session:
            found = await self._groups(session, [id])
        if not found:
            raise UnknownGroup(id)
        return found[0]

    async def create(
        self, name: str, project_ids: Sequence[str], *, session: AsyncSession | None = None
    ) -> Group:
        """UnknownProject, NameTaken. With `session`, the group is part of the caller's
        transaction and commits with it."""
        name = clean_name(name)
        moment = now()
        row = GroupRecord(id=uuid.uuid4().hex, name=name, created_at=moment, updated_at=moment)
        async with writing(self._sessionmaker, session) as s:
            await lock_first(s)
            members = await _known_projects(s, project_ids)
            await _name_free(s, GroupRecord, "group", name)
            s.add(row)
            s.add_all(GroupMemberRecord(group_id=row.id, project_id=p) for p in members)
            await _flush(s, "group", name)
            if session is not None:
                return (await self._groups(s, [row.id]))[0]
        return await self.get(row.id)

    async def update(
        self, id: str, *, name: str | None = None, project_ids: Sequence[str] | None = None
    ) -> Group:
        """Rename the group and/or replace its members. UnknownGroup, UnknownProject."""
        async with self._sessionmaker.begin() as session:
            await lock_first(session)
            row = await session.get(GroupRecord, id)
            if row is None:
                raise UnknownGroup(id)
            if name is not None:
                name = clean_name(name)
                if name != row.name:
                    await _name_free(session, GroupRecord, "group", name, but=id)
                    row.name = name
            if project_ids is not None:
                members = await _known_projects(session, project_ids)
                await session.execute(
                    delete(GroupMemberRecord).where(GroupMemberRecord.group_id == id)
                )
                session.add_all(GroupMemberRecord(group_id=id, project_id=p) for p in members)
            row.updated_at = now()
            await _flush(session, "group", row.name)
        return await self.get(id)

    async def _review(
        self,
        session: AsyncSession,
        id: str,
        dashboards: DashboardStore | None,
        alerts: AlertStore | None = None,
    ) -> GroupDeleteReview:
        name = await session.scalar(select(GroupRecord.name).where(GroupRecord.id == id))
        if name is None:
            raise UnknownGroup(id)
        refs = await self._dashboards(dashboards).owned_refs("group", id, session=session)
        alert_rules, cluster_rules = await self._alerts(alerts).rule_refs(
            "group", id, session=session
        )
        return _sealed(
            GroupDeleteReview(
                id,
                name,
                tuple(refs),
                token="",
                alert_rules=alert_rules,
                cluster_rules=cluster_rules,
            )
        )

    async def delete_review(
        self, id: str, dashboards: DashboardStore | None = None, alerts: AlertStore | None = None
    ) -> GroupDeleteReview:
        """What deleting the group would do: the dashboards and alert rules it takes.
        UnknownGroup."""
        async with self._sessionmaker() as session:
            return await self._review(session, id, dashboards, alerts)

    async def delete(
        self,
        id: str,
        token: str | None = None,
        dashboards: DashboardStore | None = None,
        alerts: AlertStore | None = None,
    ) -> GroupDeleteReview:
        """Remove the group, its member list, its alert rules (its own and its dashboards', with
        their targets) and its dashboards with their versions, in one transaction; the projects
        stay as they are. A group with dashboards or alert rules needs the token of a review
        that still matches; one without deletes without a token (a token given must still
        match). UnknownGroup; ReviewChanged, RulesInCluster (nothing changed)."""
        async with self._sessionmaker.begin() as session:
            # Write first: nothing can change between the recomputed review and the delete.
            await lock_first(session)
            review = await self._review(session, id, dashboards, alerts)
            if not review.accepts(token):
                raise ReviewChanged()
            if review.cluster_rules:
                raise RulesInCluster(review.cluster_rules)
            await self._alerts(alerts).delete_owned("group", id, session=session)
            await self._dashboards(dashboards).delete_owned("group", id, session=session)
            await session.execute(delete(GroupMemberRecord).where(GroupMemberRecord.group_id == id))
            await session.execute(delete(GroupRecord).where(GroupRecord.id == id))
        return review
