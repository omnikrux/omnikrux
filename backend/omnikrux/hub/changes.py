"""The change timeline (X244): what changed in the clusters, cloud environments and servers, also
outside OmniKrux, for 90 days, and when nobody was looking.

The apps watch and report (`POST /internal/changes`); the hub keeps the changes and, for every
place, the stretches it was watched. `GET /api/changes` joins them with the audit log's changes,
each reader seeing only the places they may see. A stretch nobody watched is said, never shown as
a quiet one."""

import asyncio
import logging
import re
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta
from itertools import groupby
from typing import Annotated, Any, Literal

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import AfterValidator, AwareDatetime, BaseModel, Field, model_validator
from sqlalchemy import and_, case, delete, false, func, or_, select, true, update
from sqlalchemy.dialects.sqlite import insert as sqlite_insert
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased
from sqlalchemy.sql.elements import ColumnElement

from omnikrux.audit.models import AuditRecord
from omnikrux.audit.store import CHANGES, KUBE_CHANGES, AuditOut, _out, _utc
from omnikrux.hub.internal import not_yours
from omnikrux.hub.models import SeenChange, WatchSpan
from omnikrux.joinkey import caller
from omnikrux.security.identity import HUB_APP, Identity, can, identity_of, scopes

log = logging.getLogger(__name__)
router = APIRouter()
internal = APIRouter(prefix="/internal", include_in_schema=False)

KEEP_DAYS = 90
KEEP_ROWS = 200_000
KEEP_ROWS_PER_PLACE = 50_000
KEEP_BYTES_PER_PLACE = 50_000_000  # of what changed: a row can hold 14 KB
KEEP_SPANS_PER_PLACE = 5_000  # a cluster that comes and goes all day
KEEP_EVERY = 3600  # seconds between two clean-ups
SILENT = timedelta(minutes=5)  # a watched place not reported for longer has a gap up to now
CLOCK_SLACK = timedelta(minutes=5)  # how far an app's clock may run ahead of the hub's
MAX_GAPS = 20
MAX_WHAT = 20
PLACE_OF = {"kubernetes": "cluster", "infra": "environment", "monitoring": "server"}
REMOVED = "It was removed from OmniKrux."  # the other apps send exactly this for theirs
NOT_HEARD = "OmniKrux has not heard from the app that watches it."
NOT_REPORTED = "The Kubernetes app has not reported on this cluster yet."


def _in_utc(moment: datetime) -> datetime:
    """SQLite drops the zone, so everything is stored and compared in UTC."""
    try:
        return moment.astimezone(UTC)
    except OverflowError:
        raise ValueError("Not a usable time.") from None


Moment = Annotated[AwareDatetime, AfterValidator(_in_utc)]


class Place(BaseModel):
    kind: Literal["cluster", "environment", "server"]
    id: str = Field(max_length=200)
    name: str = Field(max_length=300)


class PlaceIn(Place):
    id: str = Field(min_length=1, max_length=200)


class Watch(BaseModel):
    state: Literal["watching", "not_watching"]
    since: Moment
    at: Moment
    why: str | None = Field(default=None, max_length=300)
    blind: list[Annotated[str, Field(max_length=100)]] = Field(default=[], max_length=30)

    @model_validator(mode="after")
    def _believable(self) -> "Watch":
        # A clock far ahead would claim time nobody watched yet and hide the gaps in it.
        if not self.since <= self.at <= datetime.now(UTC) + CLOCK_SLACK:
            raise ValueError("since, at and now are out of order")
        if (self.state == "not_watching") != bool(self.why):
            raise ValueError("why goes with not_watching")
        return self


class What(BaseModel):
    field: str = Field(max_length=200)
    before: str | None = Field(default=None, max_length=300)  # None: not shown
    after: str | None = Field(default=None, max_length=300)


class ChangeIn(BaseModel):
    key: str = Field(min_length=1, max_length=200)
    at: Moment
    after: Moment | None = None
    action: Literal["created", "changed", "deleted", "restarted", "deployed"]
    kind: str = Field(min_length=1, max_length=200)
    namespace: str | None = Field(default=None, max_length=253)
    name: str = Field(min_length=1, max_length=1000)
    by: str | None = Field(default=None, max_length=100)
    what: list[What] = Field(default=[], max_length=MAX_WHAT)

    @model_validator(mode="after")
    def _believable(self) -> "ChangeIn":
        if self.at > datetime.now(UTC) + CLOCK_SLACK or (self.after and self.after > self.at):
            raise ValueError("after, at and now are out of order")
        return self


class ReportIn(BaseModel):
    place: PlaceIn
    watch: Watch
    changes: list[ChangeIn] = Field(max_length=500)


@internal.post("/changes")
async def report(body: ReportIn, request: Request) -> dict[str, int]:
    app = caller(request)
    if PLACE_OF.get(app) != body.place.kind:
        raise not_yours(f"The {app} app does not watch a {body.place.kind}.")
    place = {"app": app, "place_kind": body.place.kind, "place_id": body.place.id}
    span = sqlite_insert(WatchSpan).values(
        **place,
        place_name=body.place.name,
        since=body.watch.since,
        until=body.watch.at,
        state=body.watch.state,
        why=body.watch.why,
        blind=body.watch.blind,
    )
    new = span.excluded
    span = span.on_conflict_do_update(
        index_elements=["app", "place_id", "state", "since"],
        set_={
            "until": func.max(WatchSpan.until, new.until),
            "place_name": new.place_name,
            "why": new.why,
            "blind": new.blind,
        },
    )
    stored = 0
    async with request.app.state.sessionmaker() as session:
        await session.execute(span)
        if body.changes:
            rows = [place | change.model_dump() for change in body.changes]
            made = await session.execute(
                sqlite_insert(SeenChange).values(rows).on_conflict_do_nothing()
            )
            stored = made.rowcount
        await session.commit()
    return {"stored": stored}


async def _cut(session: AsyncSession, keep: int, *only: ColumnElement[bool]) -> None:
    """Keep the newest `keep` rows of `only`. A place that lost rows is known only from its
    oldest kept one on: the timeline must not claim the time before."""
    cut = (
        select(SeenChange.id)
        .where(*only)
        .order_by(SeenChange.at.desc(), SeenChange.id.desc())
        .offset(keep)
    )
    lost = await session.execute(
        select(SeenChange.app, SeenChange.place_id, func.max(SeenChange.at))
        .where(SeenChange.id.in_(cut))
        .group_by(SeenChange.app, SeenChange.place_id)
    )
    places = lost.all()
    if not places:
        return
    await session.execute(delete(SeenChange).where(SeenChange.id.in_(cut)))
    for app, place_id, newest_lost in places:
        oldest = await session.scalar(
            select(func.min(SeenChange.at)).where(
                SeenChange.app == app, SeenChange.place_id == place_id
            )
        )
        await session.execute(
            update(WatchSpan)
            .where(WatchSpan.app == app, WatchSpan.place_id == place_id)
            .values(known_from=oldest or newest_lost)
        )


async def clean_changes(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    oldest = datetime.now(UTC) - timedelta(days=KEEP_DAYS)
    async with sessionmaker() as session:
        await session.execute(delete(SeenChange).where(SeenChange.at < oldest))
        await session.execute(delete(WatchSpan).where(WatchSpan.until < oldest))
        newest = func.row_number().over(
            partition_by=(WatchSpan.app, WatchSpan.place_id),
            order_by=(WatchSpan.until.desc(), WatchSpan.id.desc()),
        )
        ranked = select(WatchSpan.id, newest.label("newest")).subquery()
        spans = select(ranked.c.id).where(ranked.c.newest > KEEP_SPANS_PER_PLACE)
        await session.execute(delete(WatchSpan).where(WatchSpan.id.in_(spans)))
        sizes = await session.execute(
            select(
                SeenChange.app,
                SeenChange.place_id,
                func.count(),
                func.sum(func.length(SeenChange.what)),
            ).group_by(SeenChange.app, SeenChange.place_id)
        )
        for app, place_id, rows, size in sizes.all():
            keep = min(KEEP_ROWS_PER_PLACE, rows * KEEP_BYTES_PER_PLACE // size)
            if keep < rows:
                await _cut(session, keep, SeenChange.app == app, SeenChange.place_id == place_id)
        await _cut(session, KEEP_ROWS)
        await session.commit()


async def keep_changes(sessionmaker: async_sessionmaker[AsyncSession]) -> None:
    while True:
        try:
            await clean_changes(sessionmaker)
        except Exception as exc:  # noqa: BLE001 (tried again in an hour)
            log.warning("Could not delete old changes (%s)", type(exc).__name__)
        await asyncio.sleep(KEEP_EVERY)


class ChangeOut(BaseModel):
    id: str  # s<id>: seen by an app; a<id>: the audit record <id>
    source: Literal["seen", "omnikrux"]
    at: datetime
    after: datetime | None
    action: str
    place: Place
    kind: str
    namespace: str | None
    name: str | None
    by: str | None
    what: list[What]
    record: AuditOut | None


class GapOut(BaseModel):
    from_: datetime = Field(serialization_alias="from")
    to: datetime
    why: str | None


class PlaceOut(Place):
    state: Literal["watching", "not_watching"]
    why: str | None
    blind: list[str]
    first: datetime  # nothing before this is known
    gaps: list[GapOut]


class ChangesOut(BaseModel):
    changes: list[ChangeOut]
    next_before: str | None
    places: list[PlaceOut]
    audit: Literal["included", "not_allowed"]
    keep_days: int = KEEP_DAYS


# The audit log names a Kubernetes kind by its key, the watch by its Kind.
KINDS = {
    "pods": "Pod",
    "deployments.apps": "Deployment",
    "statefulsets.apps": "StatefulSet",
    "replicasets.apps": "ReplicaSet",
    "daemonsets.apps": "DaemonSet",
    "jobs.batch": "Job",
    "cronjobs.batch": "CronJob",
    "services": "Service",
    "ingresses.networking.k8s.io": "Ingress",
    "configmaps": "ConfigMap",
    "secrets": "Secret",
    "persistentvolumeclaims": "PersistentVolumeClaim",
    "persistentvolumes": "PersistentVolume",
    "nodes": "Node",
    "namespaces": "Namespace",
    "horizontalpodautoscalers.autoscaling": "HorizontalPodAutoscaler",
    "applications.argoproj.io": "Application",
    "kustomizations.kustomize.toolkit.fluxcd.io": "Kustomization",
    "helmreleases.helm.toolkit.fluxcd.io": "HelmRelease",
}
ACTIONS = {
    "create": "created",
    "delete": "deleted",
    "evict": "deleted",
    "restart": "restarted",
    "argo_sync": "deployed",
    "flux_reconcile": "deployed",
}  # every other one: changed


def _may_see(
    identity: Identity | None, row: type[SeenChange] | type[WatchSpan]
) -> ColumnElement[bool]:
    """The rows of the places this person may see. Of a cluster they hold only namespaces in, the
    changes of those namespaces: an object without one needs the whole cluster."""
    kube = scopes(identity, "kubernetes")
    cloud = scopes(identity, "infra")
    parts: list[ColumnElement[bool]] = []
    if kube.all:
        parts.append(row.place_kind == "cluster")
    for cluster, names in kube.clusters.items():
        here = and_(row.place_kind == "cluster", row.place_id == cluster)
        if names is not None and row is SeenChange:
            here = and_(here, SeenChange.namespace.in_(names))
        parts.append(here)
    if cloud.all:
        parts.append(row.place_kind == "environment")
    elif cloud.environments:
        parts.append(and_(row.place_kind == "environment", row.place_id.in_(cloud.environments)))
    if can(identity, "monitoring", "viewer"):
        parts.append(row.place_kind == "server")
    return or_(false(), *parts)


def _shifted(moment: Any, by: str) -> ColumnElement[str]:
    """A stored time moved by `by`, as text both sides of a comparison round the same way."""
    return func.strftime("%Y-%m-%d %H:%M:%f", moment, by)


def _owner(since: datetime, until: datetime) -> ColumnElement[int | None]:
    """The audit record a seen change belongs to: the newest one in the asked window for the same
    object, from 5 seconds before it started to 60 seconds after it ended."""
    return (
        select(AuditRecord.id)
        .where(
            AuditRecord.app == "kubernetes",
            AuditRecord.action.in_(KUBE_CHANGES),
            # A failed one changed nothing, so it is nobody's author. A drain cordons before it can fail.
            or_(AuditRecord.outcome != "failed", AuditRecord.action == "drain"),
            AuditRecord.started_at >= since,
            AuditRecord.started_at < until,
            # For the index on name and time. shortcut: a record that ran for over a day does not take the
            # changes seen after its first day; raise it if an action ever runs that long.
            AuditRecord.started_at.between(
                _shifted(SeenChange.at, "-1 day"), _shifted(SeenChange.at, "+6 seconds")
            ),
            _shifted(AuditRecord.started_at, "-5 seconds") <= _shifted(SeenChange.at, "+0 seconds"),
            _shifted(func.coalesce(AuditRecord.finished_at, AuditRecord.started_at), "+60 seconds")
            >= _shifted(SeenChange.at, "+0 seconds"),
            AuditRecord.cluster_id == SeenChange.place_id,
            AuditRecord.namespace.is_not_distinct_from(SeenChange.namespace),
            AuditRecord.name == SeenChange.name,
            case(KINDS, value=AuditRecord.kind) == SeenChange.kind,
        )
        .order_by(AuditRecord.started_at.desc(), AuditRecord.id.desc())
        .limit(1)
        .correlate(SeenChange)
        .scalar_subquery()
    )


def _gaps(
    spans: list[WatchSpan],
    covered: datetime,
    end: datetime | None,
    since: datetime,
    until: datetime,
) -> list[GapOut]:
    """The stretches after `covered` in no watching span, that touch the window; `end`: not
    watched up to there (now)."""
    gaps: list[tuple[datetime, datetime]] = []
    for span in sorted(spans, key=lambda s: s.since):
        if span.state == "watching":
            if _utc(span.since) > covered:
                gaps.append((covered, _utc(span.since)))
            covered = max(covered, _utc(span.until))
    if end is not None and end > covered:
        gaps.append((covered, end))
    out = []
    for start, stop in [g for g in gaps if g[0] < until and g[1] > since][-MAX_GAPS:]:
        told = [
            s
            for s in spans
            if s.state != "watching" and _utc(s.since) < stop and _utc(s.until) >= start
        ]
        why = max(told, key=lambda s: s.until).why if told else None
        out.append(GapOut(from_=start, to=stop, why=why))
    return out


async def _places(
    request: Request,
    session: AsyncSession,
    identity: Identity | None,
    place: str | None,
    since: datetime,
    until: datetime,
) -> tuple[list[PlaceOut], dict[tuple[str, str], str]]:
    """The places this person may see, and every one's name (also those left out as removed
    before the window)."""
    now = datetime.now(UTC)
    kept = now - timedelta(days=KEEP_DAYS)
    each = {"partition_by": (WatchSpan.app, WatchSpan.place_id)}
    covered = case((and_(WatchSpan.state == "watching", WatchSpan.until < since), WatchSpan.until))
    ranked = (
        select(
            WatchSpan,
            func.row_number()
            .over(
                **each,
                order_by=(WatchSpan.until.desc(), WatchSpan.since.desc(), WatchSpan.id.desc()),
            )
            .label("newest"),
            func.min(WatchSpan.since).over(**each).label("first"),
            func.max(WatchSpan.known_from).over(**each).label("known"),
            func.max(covered).over(**each).label("covered"),
        )
        .where(_may_see(identity, WatchSpan), WatchSpan.place_id == place if place else true())
        .subquery()
    )
    span = aliased(WatchSpan, ranked)
    rows = await session.execute(
        select(span, ranked.c.first, ranked.c.known, ranked.c.covered)
        .where(or_(ranked.c.newest == 1, span.until >= since))
        .order_by(span.app, span.place_id, ranked.c.newest)
    )
    kube = scopes(identity, "kubernetes")
    clusters = {c.id: c.name for c in await request.app.state.registry.list()}
    out: list[PlaceOut] = []
    names: dict[tuple[str, str], str] = {}
    for _, group in groupby(rows.all(), key=lambda r: (r[0].app, r[0].place_id)):
        found = list(group)
        newest, first, known, covered_before = found[0]
        names[newest.place_kind, newest.place_id] = newest.place_name
        first = max(_utc(m) for m in (first, known, kept) if m is not None)
        removed = newest.why == REMOVED or (
            newest.place_kind == "cluster" and newest.place_id not in clusters
        )
        spans = [r[0] for r in found]
        last = max((_utc(s.until) for s in spans if s.state == "watching"), default=first)
        state, why = newest.state, newest.why
        if removed:
            if last < since:
                continue
            state, why = "not_watching", REMOVED
        elif state == "watching" and now - _utc(newest.until) > SILENT:
            state, why = "not_watching", NOT_HEARD
        out.append(
            PlaceOut(
                kind=newest.place_kind,
                id=newest.place_id,
                name=newest.place_name,
                state=state,
                why=why,
                # A kind that could not be read for part of the time was not watched then.
                blind=sorted({name for s in spans for name in s.blind}),
                first=first,
                gaps=_gaps(
                    spans,
                    max(first, _utc(covered_before) or first),
                    now if state != "watching" and not removed else None,
                    since,
                    until,
                ),
            )
        )
    for cluster, name in clusters.items():
        if (
            ("cluster", cluster) not in names
            and kube.sees_cluster(cluster)
            and place in (None, cluster)
        ):
            names["cluster", cluster] = name
            out.append(
                PlaceOut(
                    kind="cluster",
                    id=cluster,
                    name=name,
                    state="not_watching",
                    why=NOT_REPORTED,
                    blind=[],
                    first=now,
                    gaps=[],
                )
            )
    return sorted(out, key=lambda p: (p.kind, p.name, p.id)), names


_CURSOR = re.compile(r"(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6})_([as])(\d{1,18})")


def _refused(message: str) -> HTTPException:
    return HTTPException(status_code=422, detail=message)


def _older(row: type[SeenChange] | type[AuditRecord], before: str | None) -> ColumnElement[bool]:
    """The rows after the cursor, in the timeline's order: newest first, at one time the audit
    records before the seen changes, then by id."""
    if before is None:
        return true()
    try:
        moment, source, number = _CURSOR.fullmatch(before).groups()  # type: ignore[union-attr]
        at = datetime.fromisoformat(moment).replace(tzinfo=UTC)
    except (AttributeError, ValueError):
        raise _refused("Not a page of this list.") from None
    when = SeenChange.at if row is SeenChange else AuditRecord.started_at
    mine = "s" if row is SeenChange else "a"
    if source == mine:
        return or_(when < at, and_(when == at, row.id < int(number)))
    return when <= at if source < mine else when < at


def _whats(changes: Iterable[SeenChange]) -> list[What]:
    return [What(**entry) for change in changes for entry in change.what][:MAX_WHAT]


@router.get("/api/changes")
async def list_changes(
    request: Request,
    since: Moment | None = None,
    until: Moment | None = None,
    place: Annotated[str | None, Query(min_length=1, max_length=200)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    before: Annotated[str | None, Query(max_length=60)] = None,
) -> ChangesOut:
    """What changed, newest first, in the places the caller may see. `place`: one place's id."""
    identity = identity_of(request)
    until = until or datetime.now(UTC)
    window = timedelta(days=KEEP_DAYS)
    since = since or max(until, datetime.min.replace(tzinfo=UTC) + window) - window
    # An hour more: a page that asks for "90 days ago" by its own clock, with no end.
    if not since <= until <= since + window + timedelta(hours=1):
        raise _refused(f"Ask for at most {KEEP_DAYS} days, from the older time to the newer.")
    auditor = can(identity, HUB_APP, "auditor")
    seen = [
        _may_see(identity, SeenChange),
        SeenChange.at >= since,
        SeenChange.at < until,
        SeenChange.place_id == place if place else true(),
    ]
    owner = _owner(since, until)
    async with request.app.state.sessionmaker() as session:
        places, names = await _places(request, session, identity, place, since, until)
        page: list[tuple[datetime, str, SeenChange | AuditRecord]] = [
            (row.at, "s", row)
            for row in await session.scalars(
                select(SeenChange)
                .where(*seen, _older(SeenChange, before), owner.is_(None) if auditor else true())
                .order_by(SeenChange.at.desc(), SeenChange.id.desc())
                .limit(limit + 1)
            )
        ]
        environments = {name: id_ for (kind, id_), name in names.items() if kind == "environment"}
        if auditor:
            here = or_(
                AuditRecord.cluster_id == place,
                # A cloud record names its environment, it does not hold its id.
                and_(
                    AuditRecord.app == "infra",
                    AuditRecord.name.in_([n for n, id_ in environments.items() if id_ == place]),
                ),
            )
            page += [
                (row.started_at, "a", row)
                for row in await session.scalars(
                    select(AuditRecord)
                    .where(
                        CHANGES,
                        AuditRecord.started_at >= since,
                        AuditRecord.started_at < until,
                        here if place else true(),
                        _older(AuditRecord, before),
                    )
                    .order_by(AuditRecord.started_at.desc(), AuditRecord.id.desc())
                    .limit(limit + 1)
                )
            ]
        page.sort(key=lambda p: p[2].id, reverse=True)
        page.sort(key=lambda p: p[1])
        page.sort(key=lambda p: p[0], reverse=True)
        more = len(page) > limit
        page = page[:limit]
        folded: dict[int, list[SeenChange]] = {}
        records = [row for _, source, row in page if source == "a" and row.app == "kubernetes"]
        if records:
            ended = max(r.finished_at or r.started_at for r in records)
            for change, record_id in await session.execute(
                select(SeenChange, owner)
                .where(
                    *seen[:1],
                    SeenChange.at >= min(r.started_at for r in records) - timedelta(seconds=6),
                    SeenChange.at <= ended + timedelta(seconds=61),
                    SeenChange.place_id.in_({r.cluster_id for r in records}),
                    SeenChange.name.in_({r.name for r in records}),
                    owner.in_([r.id for r in records]),
                )
                .order_by(SeenChange.at, SeenChange.id)
            ):
                folded.setdefault(record_id, []).append(change)

    def where(kind: str, id_: str, name: str) -> Place:
        return Place(kind=kind, id=id_, name=names.get((kind, id_), name))  # type: ignore[arg-type]

    changes = []
    for at, source, row in page:
        if source == "s":
            one = ChangeOut(
                id=f"s{row.id}",
                source="seen",
                at=_utc(at),
                after=_utc(row.after),
                action=row.action,
                place=where(row.place_kind, row.place_id, row.place_id),
                kind=row.kind,
                namespace=row.namespace,
                name=row.name,
                by=row.by,
                what=_whats([row]),
                record=None,
            )
        else:
            if row.app == "infra":
                at_place = where("environment", environments.get(row.name, ""), row.name or "")
            else:
                at_place = where("cluster", row.cluster_id, row.cluster_name)
            one = ChangeOut(
                id=f"a{row.id}",
                source="omnikrux",
                at=_utc(at),
                after=None,
                action=ACTIONS.get(row.action, "changed"),
                place=at_place,
                kind=KINDS.get(row.kind, row.kind),
                namespace=row.namespace,
                name=row.name,
                by=row.actor,
                what=_whats(folded.get(row.id, [])),
                record=_out(row),
            )
        changes.append(one)
    last = page[-1] if more else None
    return ChangesOut(
        changes=changes,
        next_before=last
        and f"{last[0].replace(tzinfo=None).isoformat(timespec='microseconds')}_{last[1]}{last[2].id}",
        places=places,
        audit="included" if auditor else "not_allowed",
    )
