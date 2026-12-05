"""A saved copy of a ready-made view, offered the view's newer version.

Ready-made views are built on request and change as OmniKrux does; a copy is the user's and never
changes by itself. A copy made now remembers its view (`ReadyOrigin`: project, key, the view's
digest and which copy panel each view panel became). A copy made before that is matched only when
it is unambiguous (`copy_of`): its first version says it was copied from exactly one view's title,
its owner is a project that has that view, and at least one of its panels has a view panel's id
and title and a query text that view had (`ready_history.EARLIER`). Otherwise it gets no note.

`ready_update_for` builds the view for the copy's project as it is now and, when it changed since
(`view_digest`, which leaves out the Prometheus each query reads) and could be checked (every
source the view reads was read: an unread Loki or Prometheus, or a failed level sample, would look
like a change), merges it into the copy (`merge_update`): the copy keeps its title, description,
time, refresh, variables and its own panels; each view panel it still has takes the view's type,
title, queries, options and description and keeps its id, layout and alert; a view panel the user
removed stays removed; a new view panel is added below the others. Nothing is written: the page
applies the result as one draft edit, and the save that follows records the view's digest
(`ready_origin_to_save`)."""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import logging
import re
import time
from dataclasses import dataclass
from typing import TYPE_CHECKING

from omnikrux.monitoring.dashboards.loki_labels import LokiFacts, read_loki_facts
from omnikrux.monitoring.dashboards.prometheus_pick import (
    PromLink,
    check_needs,
    pick_prometheus,
    read_prometheus_links,
)
from omnikrux.monitoring.dashboards.ready_history import (
    EARLIER,
    EARLIER_VARIABLES,
    EarlierVariable,
)
from omnikrux.monitoring.dashboards.ready_made import (
    LOKI_VIEWS,
    PROMETHEUS_VIEWS,
    READY_ORDER,
    TITLES,
    ReadyKey,
    build_ready_made,
    project_ready_keys,
)
from omnikrux.monitoring.dashboards.schema import (
    MAX_PANELS,
    DashboardInvalid,
    OwnerKind,
    adapt_sources,
    validate_dashboard,
    variables_used,
)
from omnikrux.monitoring.dashboards.source_fill import fill_prometheus_ids
from omnikrux.monitoring.dashboards.store import (
    REMOVED,
    DashboardRecord,
    ReadyOrigin,
)
from omnikrux.monitoring.models import now
from omnikrux.monitoring.projects.types import Project, UnknownProject
from omnikrux.monitoring.sources.types import SourceConfig

if TYPE_CHECKING:
    # Under TYPE_CHECKING: the services import the dashboards' modules.
    from omnikrux.monitoring.services import MonitoringServices

log = logging.getLogger(__name__)

_DIGEST = re.compile(r"[0-9a-f]{64}")
_PANEL_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,39}")


# --- The view as it is now ----------------------------------------------------------------------


# The Logs overview's panels whose queries name the sampled level field.
LEVEL_PANELS = frozenset({"p-2", "p-4"})


def view_digest(doc: dict) -> str:
    """The sha256 of what a view shows: its variables (name, label name, match) and panels (id,
    type, title, layout, each query's text and legend, options, description), as canonical JSON.
    No source id is in it, so another Prometheus pick is not a change; nor are the document's own
    title, description, time and refresh. In the Logs overview the two panels that read the
    level field (their queries and legends) are left out too: the field comes from a sample of
    lines and can change with it, which is not a newer view."""
    level_panels = LEVEL_PANELS if doc.get("title") == TITLES["logs"] else frozenset()
    variables = [
        {"name": v.get("name"), "labelName": v.get("labelName"), "match": v.get("match")}
        for v in doc.get("variables", [])
        if isinstance(v, dict)
    ]
    panels = [
        {
            "id": p.get("id"),
            "type": p.get("type"),
            "title": p.get("title"),
            "layout": p.get("layout"),
            "queries": []
            if p.get("id") in level_panels
            else [
                {"expr": q.get("expr"), "legend": q.get("legend")}
                for q in p.get("queries", [])
                if isinstance(q, dict)
            ],
            "options": p.get("options"),
            "description": p.get("description"),
        }
        for p in doc.get("panels", [])
        if isinstance(p, dict)
    ]
    text = json.dumps(
        {"variables": variables, "panels": panels},
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


async def source_configs(services: MonitoringServices, project: Project) -> list[SourceConfig]:
    """The project's linked sources that still exist, in link order (read at once)."""

    async def one(source_id: str) -> SourceConfig | None:
        try:
            return await services.sources.get(source_id)
        except KeyError:
            return None

    found = await asyncio.gather(*(one(link.source_id) for link in project.links))
    return [cfg for cfg in found if cfg is not None]


@dataclass(frozen=True)
class ReadyView:
    """A project's ready-made view as built now. `checked` False: a source it reads couldn't be
    read (its Prometheus links, `check_needs`; its Loki's labels; the Logs overview's level
    sample), so the document may differ from what the view really is."""

    project: Project
    key: ReadyKey
    doc: dict
    checked: bool
    # Its project's Prometheus links as read for it (empty for a view that reads none).
    links: list[PromLink]


async def build_view(
    services: MonitoringServices,
    project: Project,
    key: ReadyKey,
    configs: list[SourceConfig],
) -> ReadyView:
    """The view `key` of `project` (which has it), with its Prometheus links and Loki facts read
    at once: each only when the view reads it, and the level only for the Logs overview."""
    types = {c.id: c.type for c in configs}
    has_loki = "loki" in types.values()

    async def loki_facts() -> LokiFacts | None:
        if not has_loki or key not in LOKI_VIEWS:
            return None
        return await read_loki_facts(
            services, project, configs, time.time(), with_level=key == "logs"
        )

    async def prometheus_links() -> list[PromLink]:
        if key not in PROMETHEUS_VIEWS:
            return []
        return await read_prometheus_links(services, project, configs)

    loki, links = await asyncio.gather(loki_facts(), prometheus_links())
    chosen = pick_prometheus(key, links) if key in PROMETHEUS_VIEWS else None
    doc = build_ready_made(
        key,
        kind=project.kind,
        has_loki=has_loki,
        loki=loki,
        prometheus_id=chosen.source_id if chosen is not None else None,
    )
    checked = chosen is None or check_needs(key, chosen, links).checked
    if has_loki and key in LOKI_VIEWS:
        unread = loki is None or loki.labels is None
        # Without a known level field the Logs overview falls back to the lines' level words.
        if unread or (key == "logs" and not loki.level_read):
            checked = False
    return ReadyView(project, key, doc, checked, links)


# --- Which view a copy follows ------------------------------------------------------------------


@dataclass(frozen=True)
class CopyOf:
    """The view a saved copy follows: built for `project` (the owner, when a project; else the
    project it was copied from), with `panels` = {view panel id: copy panel id}. `row` is what was
    remembered; None for an old copy matched by its panels."""

    key: ReadyKey
    project: Project
    configs: list[SourceConfig]
    panels: dict[str, str]
    row: ReadyOrigin | None


async def _project(services: MonitoringServices, id: str) -> Project | None:
    try:
        return await services.projects.get(id)
    except UnknownProject:
        return None


def old_copy_panels(spec: dict, key: ReadyKey, kind: str, has_loki: bool) -> dict[str, str]:
    """{view panel id: copy panel id} of the copy's panels that are the view's: the id and title
    of one of its panels now or earlier, and a query text it had earlier (never one the user
    wrote). Every other id the view had earlier is `REMOVED`: the user deleted that panel, or
    made the one with its id their own; neither comes back with an update. Only a view panel
    newer than `EARLIER` is new to the copy. Empty when no panel is the view's."""
    titles_now = {
        p["id"]: p["title"] for p in build_ready_made(key, kind=kind, has_loki=has_loki)["panels"]
    }
    earlier = EARLIER.get(key, {})
    found: dict[str, str] = {}
    for panel in spec.get("panels", []):
        if not isinstance(panel, dict):
            continue
        id = panel.get("id")
        was = earlier.get(id) if isinstance(id, str) else None
        if was is None:
            continue
        if panel.get("title") not in was.titles and panel.get("title") != titles_now.get(id):
            continue
        queries = [q.get("expr") for q in panel.get("queries", []) if isinstance(q, dict)]
        if any(text in was.queries for text in queries):
            found[id] = id
    if not found:
        return {}
    return found | {id: REMOVED for id in earlier if id not in found}


async def _old_copy(services: MonitoringServices, record: DashboardRecord) -> CopyOf | None:
    if record.owner_kind != "project":
        return None  # a group's copy: no project says which view it is
    first = await services.dashboards.first_version(record.id)
    if first is None or first.origin != "copied":
        return None
    keys = [key for key, title in TITLES.items() if title == first.copied_from]
    if len(keys) != 1:
        return None
    [key] = keys
    project = await _project(services, record.owner_id)
    if project is None:
        return None
    configs = await source_configs(services, project)
    types = {c.id: c.type for c in configs}
    if key not in project_ready_keys(project, types):
        return None
    panels = old_copy_panels(record.spec, key, project.kind, "loki" in types.values())
    if not panels:
        return None
    return CopyOf(key, project, configs, panels, None)


async def copy_of(services: MonitoringServices, record: DashboardRecord) -> CopyOf | None:
    """The view the saved dashboard is a copy of, read from the database only (no tool call);
    None when it isn't one, or that view can't be told or is gone."""
    row = await services.dashboards.ready_origin(record.id)
    if row is None:
        return await _old_copy(services, record)
    if row.key not in READY_ORDER:
        return None
    key: ReadyKey = row.key  # type: ignore[assignment]
    # A copy in a project follows that project's view: another project's facts never reach it.
    project_id = record.owner_id if record.owner_kind == "project" else row.project_id
    project = await _project(services, project_id)
    if project is None:
        return None
    configs = await source_configs(services, project)
    if key not in project_ready_keys(project, {c.id: c.type for c in configs}):
        return None
    return CopyOf(key, project, configs, dict(row.panels), row)


async def ready_copy_title(services: MonitoringServices, record: DashboardRecord) -> str | None:
    """The title of the view the dashboard is a copy of (`copy_of`); None when it isn't one."""
    found = await copy_of(services, record)
    return TITLES[found.key] if found is not None else None


# --- The merge ----------------------------------------------------------------------------------


def _replaced(mine: dict, theirs: dict, linked: frozenset[str]) -> dict:
    """The copy's panel with the view's type, title, queries, options and description, and its
    own id, layout and alert. A query keeps the copy's source where the copy named one it still
    links (the user picked it); else it reads the view's."""
    out = copy.deepcopy(mine)
    for field in ("type", "title", "options", "description"):
        out[field] = copy.deepcopy(theirs.get(field))
    own = {q.get("ref"): q for q in mine.get("queries", []) if isinstance(q, dict)}
    queries = copy.deepcopy(theirs.get("queries", []))
    for query in queries:
        was = own.get(query.get("ref"))
        source = was.get("source") if isinstance(was, dict) else None
        if (
            isinstance(source, dict)
            and source.get("type") == query["source"]["type"]
            and source.get("id") is not None
            and source.get("id") in linked
        ):
            query["source"]["id"] = source["id"]
    out["queries"] = queries
    return out


def _fresh_id(taken: set[str]) -> str:
    n = 1
    while f"p-{n}" in taken:
        n += 1
    return f"p-{n}"


def _variable_shape(variable: dict) -> EarlierVariable:
    source = variable.get("source")
    return EarlierVariable(
        str(variable.get("name")),
        str(variable.get("label")),
        str(variable.get("labelName")),
        str(variable.get("match")),
        str(source.get("type") if isinstance(source, dict) else None),
    )


def _view_variables(
    doc: dict, view: dict, from_view: set[str], earlier: frozenset[EarlierVariable]
) -> list[dict]:
    """`doc`'s variables with the view's own brought up to date. A variable is the view's when
    it is, unchanged, one the view has or had (`earlier`); the user's (added, or changed in its
    label, label name, match or source type) stays as it is. The view's own is replaced by the
    view's current variable of the same name, else of the same label and source type (renamed
    since: Node health's `instance` is `node` now), in its place; one the view no longer has
    goes. A renamed or dropped variable that something the update keeps still reads (a panel the
    user added, another variable of theirs) stays: its values are another label's, so rewriting
    `$old` there would change what that panel shows."""
    variables = [v for v in doc.get("variables", []) if isinstance(v, dict)]
    now = [v for v in view.get("variables", []) if isinstance(v, dict)]
    known = earlier | {_variable_shape(v) for v in now}
    by_name = {v["name"]: v for v in now}
    kept_uses: set[str] = set()
    for panel in doc.get("panels", []):
        if panel.get("id") in from_view:
            continue
        kept_uses.update(variables_used(panel.get("title") or ""))
        for query in panel.get("queries", []):
            kept_uses.update(variables_used(query.get("expr") or ""))
    for variable in variables:
        if _variable_shape(variable) not in known:
            kept_uses.update(variables_used(variable.get("match") or ""))
    names = {v.get("name") for v in variables}
    out: list[dict] = []
    for variable in variables:
        shape = _variable_shape(variable)
        if shape not in known:
            out.append(variable)
            continue
        successor = by_name.get(shape.name)
        if successor is None:
            same = [
                v
                for v in now
                if v.get("label") == shape.label and _variable_shape(v).source == shape.source
            ]
            successor = same[0] if len(same) == 1 else None
        if successor is not None and successor["name"] == shape.name:
            out.append(
                variable if _variable_shape(successor) == shape else _successor(variable, successor)
            )
        elif shape.name in kept_uses:
            out.append(variable)
        elif successor is not None and successor["name"] not in names:
            out.append(_successor(variable, successor))
            names.add(successor["name"])
    return out


def _successor(variable: dict, successor: dict) -> dict:
    """The view's current variable in place of the copy's, keeping the source the copy picked."""
    new = copy.deepcopy(successor)
    source = variable.get("source")
    if isinstance(source, dict) and source.get("type") == new["source"]["type"]:
        new["source"]["id"] = source.get("id")
    return new


def merge_update(
    spec: dict,
    view: dict,
    panels: dict[str, str],
    *,
    linked: frozenset[str],
    earlier: frozenset[EarlierVariable] = frozenset(),
) -> tuple[dict, dict[str, str]]:
    """`spec` (the copy) with `view`'s newer panels merged in, and the panel map that results.

    Kept: the copy's title, description, time, refresh, every variable of the user's
    (`_view_variables` brings the view's own up to date, `earlier` naming what they were) and
    every panel the user added (not in `panels`). A view panel in `panels` whose copy panel still exists takes the
    view's type, title, queries, options and description (`_replaced`); one the user removed
    stays removed (and stays in the map, so a later update doesn't bring it back); one the newer
    view no longer has is removed. A view panel not in the map is added below the others (as the
    editor places a panel: under the bottom row, its arrangement kept), with a fresh id when its
    own is taken. A variable the merged panels use that the copy lacks (by name) is added."""
    out = copy.deepcopy(spec)
    theirs = {p["id"]: p for p in view.get("panels", [])}
    mapped = {v: c for v, c in panels.items() if v in theirs}
    view_of = {c: v for v, c in mapped.items() if c != REMOVED}
    gone = {c for v, c in panels.items() if v not in theirs and c != REMOVED}
    merged: list[dict] = []
    for panel in out.get("panels", []):
        view_id = view_of.get(panel.get("id"))
        if view_id is not None:
            merged.append(_replaced(panel, theirs[view_id], linked))
        elif panel.get("id") not in gone:
            merged.append(panel)
    added = [p for id, p in theirs.items() if id not in mapped]
    if added:
        taken = {p["id"] for p in merged} | (set(mapped.values()) - {REMOVED})
        bottom = max((p["layout"]["y"] + p["layout"]["h"] for p in merged), default=0)
        top = min(p["layout"]["y"] for p in added)
        for panel in added:
            new = copy.deepcopy(panel)
            new["id"] = panel["id"] if panel["id"] not in taken else _fresh_id(taken)
            taken.add(new["id"])
            new["layout"] = panel["layout"] | {"y": panel["layout"]["y"] - top + bottom}
            new["alert"] = None
            merged.append(new)
            mapped[panel["id"]] = new["id"]
    out["panels"] = merged
    from_view = set(mapped.values())
    out["variables"] = _view_variables(out, view, from_view, earlier)

    # The variables the view's panels use here (and the variables those use), by name.
    needed: set[str] = set()
    for panel in merged:
        if panel["id"] in from_view:
            for query in panel.get("queries", []):
                needed.update(variables_used(query.get("expr") or ""))
    by_name = {v["name"]: v for v in view.get("variables", [])}
    for _ in range(len(by_name)):
        more = {
            used
            for name in needed
            if name in by_name
            for used in variables_used(by_name[name].get("match") or "")
        }
        if more <= needed:
            break
        needed |= more
    have = {v.get("name") for v in out.get("variables", []) if isinstance(v, dict)}
    for variable in view.get("variables", []):
        if variable["name"] in needed and variable["name"] not in have:
            out.setdefault("variables", []).append(copy.deepcopy(variable))
    return out, mapped


# --- The update ---------------------------------------------------------------------------------


@dataclass(frozen=True)
class ReadyUpdate:
    """The newer version of a copy's view: `document` is the copy with it merged in (nothing is
    saved), `digest` the view's now, `panels` the merge's {view panel id: copy panel id}."""

    key: ReadyKey
    title: str
    digest: str
    document: dict
    panels: dict[str, str]
    blocked: str | None = None  # why the merge can't be applied; `document` is then the copy


async def ready_update_for(
    services: MonitoringServices, record: DashboardRecord
) -> ReadyUpdate | None:
    """The view's newer version for the saved copy `record`; None when it isn't a copy (or can't
    be matched), its project or view is gone, the view couldn't be checked, it is unchanged since
    the copy took it, or the merge would change nothing."""
    found = await copy_of(services, record)
    if found is None:
        return None
    view = await build_view(services, found.project, found.key, found.configs)
    if not view.checked:
        return None
    digest = view_digest(view.doc)
    if found.row is not None and found.row.digest == digest:
        return None
    owner: OwnerKind = record.owner_kind
    linked = (
        frozenset(link.source_id for link in found.project.links)
        if owner == "project"
        else frozenset()
    )
    theirs = adapt_sources(view.doc, owner_kind=owner, linked_source_ids=linked)
    known = view.links if found.key in PROMETHEUS_VIEWS else None
    if owner == "project":
        # The view's own pick is kept only where a read proved it; a null id is filled the same way.
        theirs = await fill_prometheus_ids(
            services, found.project, found.configs, theirs, ready_key=found.key, links=known
        )
    merged, panels = merge_update(
        record.spec,
        theirs,
        found.panels,
        linked=linked,
        earlier=EARLIER_VARIABLES.get(found.key, frozenset()),
    )
    merged = adapt_sources(merged, owner_kind=owner, linked_source_ids=linked)
    if owner == "project":
        # A variable the copy keeps with a null id reads what a read proved holds its metrics
        # (the user's own panels stay untouched).
        filled = await fill_prometheus_ids(
            services, found.project, found.configs, {"variables": merged["variables"]}, links=known
        )
        merged["variables"] = filled["variables"]
    try:
        document = validate_dashboard(merged, owner_kind=owner)
    except DashboardInvalid as exc:
        log.warning(
            "The newer %s can't be merged into dashboard %s (%s)",
            TITLES[found.key],
            record.id,
            exc.problems[0].path if exc.problems else "",
        )
        first = exc.problems[0] if exc.problems else None
        why = f"{first.path}: {first.message}" if first else "the merged copy is not valid"
        return ReadyUpdate(
            found.key, TITLES[found.key], digest, record.spec, {}, f"Update blocked: {why}"
        )
    # Compared with the saved copy as today's rules read it: a copy saved before a new option
    # existed (`valueColumn` on tables) lacks it, and that alone is no change of the view.
    try:
        saved = validate_dashboard(record.spec, owner_kind=owner)
    except DashboardInvalid:
        saved = record.spec
    if document == saved:
        return None
    return ReadyUpdate(found.key, TITLES[found.key], digest, document, panels)


def _panel_map(raw: object) -> dict[str, str] | None:
    if not isinstance(raw, dict) or not 0 < len(raw) <= MAX_PANELS:
        return None
    if not all(isinstance(k, str) and isinstance(v, str) for k, v in raw.items()):
        return None
    real = [c for c in raw.values() if c != REMOVED]
    if not all(_PANEL_ID.fullmatch(x) for x in (*raw.keys(), *real)):
        return None
    if len(set(real)) != len(real):
        return None
    return dict(raw)


async def ready_origin_to_save(
    services: MonitoringServices,
    record: DashboardRecord,
    digest: object,
    panels: object,
) -> ReadyOrigin | None:
    """What a save of the copy `record` records about its view, when it sends the update's
    `digest` and panel map: only when the digest is the view's now (checked), and every view
    panel the map names is one the view has. Anything else: None, and the save goes on as it
    would without them."""
    found_map = _panel_map(panels)
    if not isinstance(digest, str) or not _DIGEST.fullmatch(digest) or found_map is None:
        return None
    found = await copy_of(services, record)
    if found is None:
        return None
    view = await build_view(services, found.project, found.key, found.configs)
    if not view.checked or view_digest(view.doc) != digest:
        return None
    if not set(found_map) <= {p["id"] for p in view.doc["panels"]}:
        return None
    if found.row is not None:
        return ReadyOrigin(
            project_id=found.row.project_id,
            key=found.key,
            digest=digest,
            panels=found_map,
            copied_at=found.row.copied_at,
        )
    return ReadyOrigin(
        project_id=found.project.id,
        key=found.key,
        digest=digest,
        panels=found_map,
        copied_at=record.created_at,
        updated_at=now(),
    )
