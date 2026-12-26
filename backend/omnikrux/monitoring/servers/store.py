"""Plain servers (M26): a small program on each one sends a report once a minute through the hub.
Every report is cleaned here before anything is kept: text loses control and markup characters
and is cut, lists are cut, a number that is not finite or out of range is unknown (null). Time is
OmniKrux's own arrival time, never the server's clock."""

from __future__ import annotations

import asyncio
import json
import math
import unicodedata
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from omnikrux.monitoring.models import ServerRow, ServerSampleRow, utc
from omnikrux.monitoring.servers.changes import ServerChanges

KEY = "server:"
MOST = 100
MINUTE, TEN = 60, 600
KEEP = {MINUTE: timedelta(hours=24), TEN: timedelta(days=30)}
SPAM = timedelta(seconds=30)  # one sample per server per this long
# The program waits up to 300 s (and its offset) after a failure: after OmniKrux was not
# listening, nobody is silent before this much has passed.
AFTER_START = timedelta(minutes=6)
KINDS = ("silent", "disk", "memory", "cpu", "temperature")  # one incident each
COLUMNS = ("cpu", "memory", "swap", "disk", "load1", "rx", "tx", "read", "written", "temperature")
DEFAULT_LIMITS = {"silent_minutes": 5, "disk": 90, "memory": 95, "cpu": None, "temperature": None}
TEXT, DISKS, TEMPERATURES, SERVICES = 120, 32, 32, 20
BYTES = 2.0**63  # more than any disk or rate
DROPPED = set("<>&\"'`")  # nothing a page or a message could run


def text(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    kept = "".join(
        c for c in value[: TEXT * 4] if unicodedata.category(c)[0] != "C" and c not in DROPPED
    )
    return kept.strip()[:TEXT] or None


def number(value: object, low: float = 0.0, high: float = BYTES) -> float | None:
    if isinstance(value, bool) or not isinstance(value, int | float):
        return None
    try:
        f = float(value)
    except OverflowError:  # an int too big for a float
        return None
    return f if math.isfinite(f) and low <= f <= high else None


def _numbers(value: object, size: int, high: float = BYTES) -> list[float | None]:
    items = value if isinstance(value, list) else []
    return [number(v, high=high) for v in items[:size]] + [None] * (size - len(items[:size]))


def _used(pair: list[float | None]) -> list[float | None]:
    used, total = pair
    return [used, total] if used is not None and total and used <= total else [None, total]


def _percent(pair: list[float | None]) -> float | None:
    used, total = pair
    return round(used / total * 100, 2) if used is not None and total else None


def clean(report: dict, at: datetime) -> tuple[dict, dict, dict]:
    """The facts, the latest numbers and the sample columns of one report. Unknown keys are
    dropped, a missing or bad number is null."""
    uptime = number(report.get("uptime"), high=1e10)
    cores = number(report.get("cores"), 1, 100_000)
    facts = {
        "program": text(report.get("program")),
        "host": text(report.get("host")),
        "os": text(report.get("os")),
        "kernel": text(report.get("kernel")),
        "cores": int(cores) if cores is not None else None,
        "boot_at": (at - timedelta(seconds=uptime)).isoformat() if uptime is not None else None,
    }
    disks = []
    for d in report.get("disks") if isinstance(report.get("disks"), list) else []:
        if len(disks) == DISKS:
            break
        if isinstance(d, dict) and (mount := text(d.get("mount"))):
            used, total = _used([number(d.get("used")), number(d.get("total"))])
            disks.append({"mount": mount, "used": used, "total": total})
    temperatures = []
    for t in report.get("temperatures") if isinstance(report.get("temperatures"), list) else []:
        if len(temperatures) == TEMPERATURES:
            break
        name = text(t.get("name")) if isinstance(t, dict) else None
        if name and (c := number(t.get("c"), -100, 250)) is not None:
            temperatures.append({"name": name, "c": c})
    services = report.get("failed_services")
    failed = [n for n in map(text, services if isinstance(services, list) else []) if n]
    latest = {
        "cpu": number(report.get("cpu"), high=100),
        "load": _numbers(report.get("load"), 3, 1e6),
        "memory": _used(_numbers(report.get("memory"), 2)),
        "swap": _used(_numbers(report.get("swap"), 2)),
        "disks": disks,
        "net": _numbers(report.get("net"), 2),
        "io": _numbers(report.get("io"), 2),
        "temperatures": temperatures,
        "failed_services": failed[:SERVICES],
    }
    full = [p for d in disks if (p := _percent([d["used"], d["total"]])) is not None]
    sample = {
        "cpu": latest["cpu"],
        "memory": _percent(latest["memory"]),
        "swap": _percent(latest["swap"]),
        "disk": max(full, default=None),
        "load1": latest["load"][0],
        "rx": latest["net"][0],
        "tx": latest["net"][1],
        "read": latest["io"][0],
        "written": latest["io"][1],
        "temperature": max((t["c"] for t in temperatures), default=None),
    }
    return facts, latest, sample


def silent(row: ServerRow, at: datetime, listening_since: datetime) -> bool:
    """No report for longer than its limit, and OmniKrux has been listening long enough to know."""
    minutes = json.loads(row.limits).get("silent_minutes")
    last = utc(row.last_at)
    if row.paused or minutes is None or last is None:  # waiting: judged after the first report
        return False
    limit = timedelta(minutes=minutes)
    return at - last >= limit and at - listening_since >= max(limit, AFTER_START)


def _bucket(moment: datetime) -> datetime:
    seconds = int(moment.timestamp())
    return datetime.fromtimestamp(seconds - seconds % TEN, UTC)


class ServerStore:
    def __init__(self, sessionmaker: async_sessionmaker[AsyncSession], data_dir: Path):
        self._sessionmaker = sessionmaker
        self._lock = asyncio.Lock()  # names stay unique, a report and a new key never cross
        self.changes = ServerChanges(
            data_dir / "timeline-servers.json"
        )  # told to the hub by the incident watch

    async def list(self) -> list[ServerRow]:
        async with self._sessionmaker() as session:
            return list(
                await session.scalars(select(ServerRow).order_by(ServerRow.name, ServerRow.id))
            )

    async def get(self, id: str) -> ServerRow | None:
        async with self._sessionmaker() as session:
            return await session.get(ServerRow, id)

    async def _taken(self, session: AsyncSession, name: str, id: str | None) -> bool:
        # in Python: SQLite's lower() changes only ASCII letters
        names = await session.scalars(select(ServerRow.name).where(ServerRow.id != (id or "")))
        return any(n.casefold() == name.casefold() for n in names)

    async def add(self, values: dict, digest: str, at: datetime) -> ServerRow | str:
        """The new row, or why not: "too_many" or "name_taken"."""
        async with self._lock, self._sessionmaker.begin() as session:
            if (await session.scalar(select(func.count()).select_from(ServerRow))) >= MOST:
                return "too_many"
            if await self._taken(session, values["name"], None):
                return "name_taken"
            row = ServerRow(
                id=uuid.uuid4().hex,
                name=values["name"],
                secret_digest=digest,
                limits=json.dumps(values["limits"]),
                paused=values["paused"],
                created_by=values.get("created_by"),
                created_at=at,
                facts="{}",
                latest="{}",
                state="waiting",
            )
            session.add(row)
        return row

    async def change(self, id: str, values: dict) -> ServerRow | str | None:
        async with self._lock, self._sessionmaker.begin() as session:
            row = await session.get(ServerRow, id)
            if row is None:
                return None
            if await self._taken(session, values["name"], id):
                return "name_taken"
            row.name, row.limits = values["name"], json.dumps(values["limits"])
            row.paused = values["paused"]
            return row

    async def new_key(self, id: str, digest: str) -> bool:
        async with self._lock, self._sessionmaker.begin() as session:
            row = await session.get(ServerRow, id)
            if row is not None:
                row.secret_digest = digest  # the old key stops at once
            return row is not None

    async def remove(self, id: str) -> bool:
        async with self._lock, self._sessionmaker.begin() as session:
            await session.execute(delete(ServerSampleRow).where(ServerSampleRow.server_id == id))
            row = await session.get(ServerRow, id)
            if row is not None:
                await session.delete(row)
            return row is not None

    async def report(self, digest: str, report: dict, at: datetime) -> bool:
        """A report relayed by the hub. False when no server has this key."""
        async with self._lock, self._sessionmaker.begin() as session:
            row = await session.scalar(select(ServerRow).where(ServerRow.secret_digest == digest))
            if row is None:
                return False
            last = utc(row.last_at)
            if last is not None and timedelta(0) <= at - last < SPAM:
                return True  # known, not stored
            facts, latest, sample = clean(report, at)
            id, before = row.id, json.loads(row.facts)
            row.facts, row.latest, row.last_at = json.dumps(facts), json.dumps(latest), at
            if row.state != "ok":
                row.state, row.state_since = "ok", at
            session.add(ServerSampleRow(server_id=row.id, step=MINUTE, at=at, **sample))
            await session.flush()
            await self._average(session, row.id, at)
        self.changes.reported(id, before, facts, last, at)  # only what was saved
        return True

    @staticmethod
    async def _average(session: AsyncSession, id: str, at: datetime) -> None:
        """A 10 minute average for every bucket that ended since the last one."""
        done = utc(
            await session.scalar(
                select(func.max(ServerSampleRow.at)).where(
                    ServerSampleRow.server_id == id, ServerSampleRow.step == TEN
                )
            )
        )
        now_bucket = _bucket(at)
        rows = await session.scalars(
            select(ServerSampleRow).where(
                ServerSampleRow.server_id == id,
                ServerSampleRow.step == MINUTE,
                ServerSampleRow.at
                >= (done + timedelta(seconds=TEN) if done else at - KEEP[MINUTE]),
                ServerSampleRow.at < now_bucket,
            )
        )
        buckets: dict[datetime, list[ServerSampleRow]] = {}
        for r in rows:
            buckets.setdefault(_bucket(utc(r.at)), []).append(r)  # type: ignore[arg-type]
        for start, group in buckets.items():
            values = {}
            for c in COLUMNS:
                seen = [v for r in group if (v := getattr(r, c)) is not None]
                values[c] = round(sum(seen) / len(seen), 2) if seen else None
            session.add(ServerSampleRow(server_id=id, step=TEN, at=start, **values))

    async def judge(self, at: datetime, listening_since: datetime) -> None:
        """Called only right after the hub answered: servers past their limit are silent."""
        async with self._lock, self._sessionmaker.begin() as session:
            for row in await session.scalars(select(ServerRow).where(ServerRow.state == "ok")):
                if silent(row, at, listening_since):
                    row.state, row.state_since = "silent", at

    async def samples(self, id: str, step: int, since: datetime) -> list[ServerSampleRow]:
        async with self._sessionmaker() as session:
            return list(
                await session.scalars(
                    select(ServerSampleRow)
                    .where(
                        ServerSampleRow.server_id == id,
                        ServerSampleRow.step == step,
                        ServerSampleRow.at >= since,
                    )
                    .order_by(ServerSampleRow.at, ServerSampleRow.id)
                )
            )

    async def recent(self, since: datetime) -> dict[str, list[ServerSampleRow]]:
        """Every server's minute samples since `since`, oldest first, in one read."""
        found: dict[str, list[ServerSampleRow]] = {}
        async with self._sessionmaker() as session:
            for r in await session.scalars(
                select(ServerSampleRow)
                .where(ServerSampleRow.step == MINUTE, ServerSampleRow.at >= since)
                .order_by(ServerSampleRow.at, ServerSampleRow.id)
            ):
                found.setdefault(r.server_id, []).append(r)
        return found

    async def history(self, id: str, hours: int, at: datetime) -> dict:
        """The points of the last `hours`, with a null point in every gap: a chart never joins
        two reports across a silence."""
        step = MINUTE if hours <= 24 else TEN
        points: list[dict] = []
        last: datetime | None = None
        for r in await self.samples(id, step, at - timedelta(hours=hours)):
            moment = utc(r.at)
            if last is not None and (moment - last).total_seconds() > 2.5 * step:  # type: ignore[operator]
                gap = last + timedelta(seconds=step)
                points.append({"at": gap.isoformat()} | dict.fromkeys(COLUMNS))
            points.append({"at": moment.isoformat()} | {c: getattr(r, c) for c in COLUMNS})  # type: ignore[union-attr]
            last = moment
        return {"step": step, "points": points}

    async def thin(self, at: datetime) -> None:
        """Minute rows are kept 24 hours, 10 minute averages 30 days."""
        async with self._sessionmaker.begin() as session:
            for step, keep in KEEP.items():
                await session.execute(
                    delete(ServerSampleRow).where(
                        ServerSampleRow.step == step, ServerSampleRow.at < at - keep
                    )
                )
