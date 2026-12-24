"""Two checks the assistant's dashboard plans add (X193): a panel that needs a source type its
owner does not link is refused with the way out, and the changed panels' queries are run once to
say which return nothing now. The people's own routes do not run either."""

import asyncio
import json
import re

from omnikrux.monitoring.dashboards.writes import Owner
from omnikrux.monitoring.query.run import QueryError, run_query
from omnikrux.monitoring.query.series import QueryRequest
from omnikrux.monitoring.services import MonitoringServices

MAX_QUERIES = 12
BUDGET_SECONDS = 5.0
_INTERVALS = {"$__rate_interval": "5m", "$__interval": "1m", "$__range": "1h"}

NEEDS_SOURCE = (
    'Panel "{title}" ({id}) reads {types}, and {owner} has no such source linked. Prepare '
    "project_add_source first (find_tools lists what the cluster has), then this dashboard."
)


def _panel_types(panel: object) -> list[str]:
    """The source types the panel's queries name, in order, once each."""
    queries = panel.get("queries") if isinstance(panel, dict) else None
    types = [
        q["source"]["type"]
        for q in queries or []
        if isinstance(q, dict)
        and isinstance(q.get("source"), dict)
        and isinstance(q["source"].get("type"), str)
    ]
    return list(dict.fromkeys(types))


async def _linked_types(services: MonitoringServices, owner: Owner) -> set[str]:
    """The source types the owner project links; for a group, those any of its projects links."""
    if owner.kind == "project":
        links = (await services.projects.get(owner.id)).links
    else:
        group = await services.groups.get(owner.id)
        links = [
            link for pid in group.project_ids for link in (await services.projects.get(pid)).links
        ]
    return {(await services.sources.get(link.source_id)).type for link in links}


async def missing_sources(
    services: MonitoringServices, owner: Owner, doc: dict, current: dict | None = None
) -> list[str]:
    """One sentence per panel of `doc` that needs a source type the owner does not link. A panel
    already in `current` (the saved document) with the same id and the same problem is left out:
    a document that had the problem may still be saved when the edit adds no such panel."""
    have = await _linked_types(services, owner)
    had: set[str] = set()
    for panel in (current or {}).get("panels") or []:
        if isinstance(panel, dict) and set(_panel_types(panel)) - have:
            had.add(str(panel.get("id")))
    where = owner.name if owner.kind == "project" else f"none of the projects of {owner.name}"
    out = []
    for panel in doc["panels"]:
        lacking = [t for t in _panel_types(panel) if t not in have]
        if lacking and str(panel.get("id")) not in had:
            out.append(
                NEEDS_SOURCE.format(
                    title=panel.get("title") or panel.get("id"),
                    id=panel.get("id"),
                    types=" and ".join(lacking),
                    owner=where if owner.kind == "group" else f"project {where}",
                )
            )
    return out


def _expr(text: str) -> str | None:
    """The query as it runs here, or None when it still holds a dashboard variable."""
    for name, value in _INTERVALS.items():
        text = text.replace(name, value)
    return None if re.search(r"\$\{?\w", text) else text


def _empty(res) -> bool:
    return not any(s.points for s in res.series)


async def _first_link(services: MonitoringServices, project_id: str, type_: str, want: str | None):
    for link in (await services.projects.get(project_id)).links:
        if want is not None and link.source_id != want:
            continue
        if (await services.sources.get(link.source_id)).type == type_:
            return link.source_id
    return None


async def no_data_warnings(
    services: MonitoringServices, owner: Owner, doc: dict, current: dict | None = None
) -> list[str]:
    """What the changed panels' queries return now, as warnings: the panels that return nothing,
    and what could not be checked. Bounded: at most 12 queries and about 5 seconds in all.
    shortcut: Prometheus queries of a project's dashboard only, a group's and a Loki panel are
    said as not checked; read them with query when it matters."""
    old = {str(p.get("id")): p for p in (current or {}).get("panels") or [] if isinstance(p, dict)}
    changed = [
        p
        for p in doc["panels"]
        if json.dumps(old.get(str(p["id"])), sort_keys=True) != json.dumps(p, sort_keys=True)
    ]
    empty: list[str] = []
    skipped: list[str] = []
    todo = []
    for panel in changed:
        title = str(panel.get("title") or panel["id"])
        for query in panel.get("queries") or []:
            expr = _expr(query.get("expr", "")) if isinstance(query.get("expr"), str) else None
            type_ = query["source"]["type"]
            if (
                owner.kind != "project"
                or type_ != "prometheus"
                or expr is None
                or len(todo) >= MAX_QUERIES
            ):
                skipped.append(title)
            else:
                todo.append((title, query["source"].get("id"), expr))
    done: set[str] = set()

    async def run() -> None:
        for title, want, expr in todo:
            source_id = await _first_link(services, owner.id, "prometheus", want)
            if source_id is None:
                skipped.append(title)
                continue
            try:
                res = await run_query(
                    services,
                    QueryRequest(
                        source_id=source_id, project_id=owner.id, kind="instant", query=expr
                    ),
                )
            except QueryError:
                skipped.append(title)
                continue
            done.add(title)
            if _empty(res):
                empty.append(title)

    try:
        await asyncio.wait_for(run(), BUDGET_SECONDS)
    except TimeoutError:
        skipped.extend(t for t, _, _ in todo if t not in done)
    warnings = []
    if empty:
        names = ", ".join(f'"{t}"' for t in dict.fromkeys(empty))
        warnings.append(
            f"These panels return nothing now: {names}. An empty panel can be right (for "
            "example no failed pods); it is only said, not called broken or healthy."
        )
    if skipped:
        names = ", ".join(f'"{t}"' for t in dict.fromkeys(skipped))
        warnings.append(f"Not checked, so not known to hold data: {names}.")
    return warnings
