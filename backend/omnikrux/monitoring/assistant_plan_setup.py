"""Dry-run plan steps for the assistant's project, source link and group changes (X168).

Each step runs the checks of the write route it stands for (`POST /setup`, `PATCH /projects/{id}`,
`PUT` and `DELETE /projects/{id}/sources/{source_id}`, `POST /groups`, `PATCH /groups/{id}`) through
the same functions, and stores and audits nothing. New sources come only from tools discovery
finds in the cluster (reached through the cluster, no address, login or header typed) or from a
saved source."""

from typing import Literal

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, ConfigDict, field_validator

from omnikrux.monitoring.assistant_plan_common import answer
from omnikrux.monitoring.assistant_reads import pod_data
from omnikrux.monitoring.projects import api as projects
from omnikrux.monitoring.query.filters import render_matchers
from omnikrux.monitoring.query.suggest import suggest_filter
from omnikrux.monitoring.services import MonitoringServices
from omnikrux.monitoring.sources.discovery import CLUSTER_GONE, UnknownCluster
from omnikrux.monitoring.sources.rules import SourceIn, checked_name, config_from_in, refuse
from omnikrux.monitoring.sources.types import FilterOrigin, NameTaken, ProjectKind, SourceConfig
from omnikrux.stamp import check, stamp

router = APIRouter()

NOT_FOUND_HERE = (
    "{type} {service} in {namespace} is not among the tools OmniKrux found in that cluster. "
    "Pick one of the tools found there."
)
NOT_REACHABLE = "{service} in {namespace} was found but does not answer now. Pick another."
PROMETHEUS_ANSWERS = (
    "A Prometheus that answers is in this cluster and was not chosen: {names}. Choose it, or "
    "say that the project should have none."
)
PROMETHEUS_NOT_YET = (
    "A Prometheus was found in this cluster ({names}) but does not answer yet. It may still be "
    "starting: try again in a minute, or say that the project should have none."
)
NAME_EXISTS = (
    'A project named "{name}" already exists (sources: {sources}). Do not set it up again: '
    "add the tool or link a saved source to that project."
)
ALREADY_SAVED = (
    "{name} already points at {service} in {namespace}. Link that saved source to the project "
    "instead."
)
ALREADY_SAVED_NEXT = "project_link_source with source_id {id}"  # for the model only
NEEDS_CLUSTER_PROJECT = "That project has no cluster, so a tool found in a cluster cannot be added."
TOOL_NEEDS_CLUSTER = "A tool found in a cluster needs the project's cluster_id."


class _Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


# -- setup --------------------------------------------------------------------------------------


class ToolIn(_Body):
    """A tool as `find_tools` lists it."""

    type: Literal["prometheus", "loki", "alertmanager"]
    namespace: str
    service: str
    port: str
    scheme: Literal["http", "https"] = "http"

    @field_validator("port", mode="before")
    @classmethod
    def whole_number(cls, v: object) -> object:
        """Models often send 3100, not "3100"; true and false stay refused."""
        return str(v) if type(v) is int else v


class PickIn(_Body):
    """Exactly one of `source_id` (a saved source) and `tool`. A `filter` left out is the one the
    setup page suggests; `""` means no filter."""

    source_id: str | None = None
    tool: ToolIn | None = None
    filter: str | None = None


class SetupPlanIn(_Body):
    name: str
    kind: ProjectKind = "kubernetes"
    cluster_id: str | None = None
    sources: list[PickIn] = []
    without_prometheus: bool = False


async def _found(services: MonitoringServices, cluster_id: str, tool: ToolIn) -> ToolIn:
    """The tool as discovery lists it (its scheme), 422 when it is not one of them."""
    try:
        result = await services.discovery.find(cluster_id)
    except UnknownCluster:
        raise HTTPException(404, CLUSTER_GONE) from None
    for t in result.found:
        if (t.type, t.namespace, t.service, t.port) == (
            tool.type,
            tool.namespace,
            tool.service,
            tool.port,
        ):
            if t.state != "reachable":
                raise refuse(NOT_REACHABLE.format(service=t.service, namespace=t.namespace))
            return tool.model_copy(update={"scheme": t.scheme})
    raise refuse(NOT_FOUND_HERE.format(**tool.model_dump(exclude={"port", "scheme"})))


def _shown(config: SourceConfig, new: bool, text: str, note: str | None) -> dict:
    """A source as the person reads it: name, kind, address and the filter."""
    c = config.cluster
    return {
        "source": config.name,
        "type": config.type,
        "address": f"{c.service}.{c.namespace}:{c.port}" if c else config.url,
        "new": new,
        "filter": text or None,
        "filter_note": note,
    }


async def _exists(services: MonitoringServices, name: str) -> HTTPException:
    """The 409 for a project name in use, saying which project it is and what to use instead."""
    project = next(
        p for p in await services.projects.list() if p.name.casefold() == name.casefold()
    )
    names = [(await services.sources.get(link.source_id)).name for link in project.links]
    text = NAME_EXISTS.format(name=project.name, sources=", ".join(names) or "none")
    return HTTPException(409, text)


async def _refuse_unchosen_prometheus(services: MonitoringServices, cluster_id: str) -> None:
    """A Prometheus in the cluster that the setup leaves out is a mistake to fix, not to warn of."""
    try:
        result = await services.discovery.find(cluster_id)
    except UnknownCluster:
        return
    seen = [t for t in result.found if t.type == "prometheus" and t.state != "missing"]
    answering = [t for t in seen if t.state == "reachable"]
    if answering:
        names = ", ".join(f"{t.service} in {t.namespace}" for t in answering)
        raise refuse(PROMETHEUS_ANSWERS.format(names=names))
    if seen:
        names = ", ".join(f"{t.service} in {t.namespace}" for t in seen)
        raise refuse(PROMETHEUS_NOT_YET.format(names=names))


@router.post("/setup/plan")
async def plan_setup(body: SetupPlanIn, request: Request) -> dict:
    """What `POST /setup` would create: the project, its new sources and their links."""
    services: MonitoringServices = request.app.state.monitoring
    registry = request.app.state.registry
    cluster = None
    if body.cluster_id is not None:
        try:
            cluster = await registry.get(body.cluster_id)
        except KeyError:
            raise HTTPException(404, CLUSTER_GONE) from None
    entries, shown, holders = [], [], []
    for pick in body.sources:
        if (pick.source_id is None) == (pick.tool is None):
            raise refuse(projects.ONE_SOURCE)
        if pick.tool is not None:
            if body.cluster_id is None:
                raise refuse(TOOL_NEEDS_CLUSTER)
            tool = await _found(services, body.cluster_id, pick.tool)
            new = SourceIn(reach="cluster", cluster_id=body.cluster_id, **tool.model_dump())
            config = await config_from_in(new, registry)
        else:
            new = None
            try:
                config = await services.sources.get(pick.source_id or "")
            except KeyError:
                raise refuse(projects.CHOSEN_SOURCE_GONE) from None
        text: str
        origin: FilterOrigin
        reason = None
        if pick.filter is None:
            s = await suggest_filter(
                kind=body.kind,
                cluster=cluster,
                source=config,
                connector=services.connectors.get(config.type),
                transport=services.transports.for_source(config),
            )
            text, origin, reason = render_matchers(s.matchers), s.origin, s.reason
        else:
            text, origin = pick.filter, "user" if pick.filter else "none"
        entries.append(
            projects.SetupSourceIn(source_id=pick.source_id, source=new, filter=text, origin=origin)
        )
        shown.append(_shown(config, new is not None, text, reason))
        if config.type == "prometheus":
            holders.append(config)
    setup = projects.SetupIn(
        name=body.name, kind=body.kind, cluster_id=body.cluster_id, sources=entries
    )
    name, _, cluster_name, _, _, _ = await projects.setup_checked(setup, services, registry)
    taken = next(
        (p.name for p in await services.projects.list() if p.name.casefold() == name.casefold()),
        None,
    )
    if taken is not None:
        raise await _exists(services, taken)
    warnings = []
    if body.kind == "kubernetes":
        if not holders:
            if not body.without_prometheus and body.cluster_id is not None:
                await _refuse_unchosen_prometheus(services, body.cluster_id)
            warnings.append("No Prometheus is chosen, so pod and container charts would be empty.")
        else:
            reads = [(c.name, await pod_data(services, c)) for c in holders]
            if not any(kube for _, (kube, _, _) in reads):
                warnings.append(
                    "None of the chosen Prometheus sources holds pod data (kube-state-metrics): "
                    + ", ".join(n for n, _ in reads)
                    + ". A dashboard on them would be empty."
                )
    after = {"name": name, "kind": body.kind, "cluster": cluster_name, "sources": shown}
    target = {"kind": "project", "id": None, "name": name, "cluster": cluster_name}
    return answer(
        "project_setup",
        f"Set up project {name}",
        target,
        None,
        after,
        apply=setup.model_dump(mode="json", exclude_none=True),
        warnings=warnings or None,
    )


class AddSourcePlanIn(_Body):
    tool: ToolIn
    filter: str | None = None


def _same_service(config: SourceConfig, cluster_id: str, tool: ToolIn) -> bool:
    c = config.cluster
    return c is not None and (c.cluster_id, c.namespace, c.service, c.port) == (
        cluster_id,
        tool.namespace,
        tool.service,
        tool.port,
    )


@router.post("/projects/{id}/sources/plan")
async def plan_add_source(id: str, body: AddSourcePlanIn, request: Request) -> dict:
    """What `POST /projects/{id}/sources` would do: save a tool found in the project's cluster
    as a source and link it to the project."""
    services: MonitoringServices = request.app.state.monitoring
    registry = request.app.state.registry
    project = await projects._project(services, id)
    if project.cluster_id is None:
        raise refuse(NEEDS_CLUSTER_PROJECT)
    tool = await _found(services, project.cluster_id, body.tool)
    for saved in await services.sources.list():
        if saved.type == tool.type and _same_service(saved, project.cluster_id, tool):
            said = ALREADY_SAVED.format(
                name=saved.name, service=tool.service, namespace=tool.namespace
            )
            raise HTTPException(
                422, {"message": said, "hint": ALREADY_SAVED_NEXT.format(id=saved.id)}
            )
    new = SourceIn(reach="cluster", cluster_id=project.cluster_id, **tool.model_dump())
    config = await config_from_in(new, registry)
    reason = None
    if body.filter is None:
        try:
            cluster = await registry.get(project.cluster_id)
        except KeyError:
            cluster = None
        s = await suggest_filter(
            kind=project.kind,
            cluster=cluster,
            source=config,
            connector=services.connectors.get(config.type),
            transport=services.transports.for_source(config),
        )
        text, origin, reason = render_matchers(s.matchers), s.origin, s.reason
    else:
        text, origin = body.filter, "user" if body.filter else "none"
    checked = projects.AddSourceIn(source=new, filter=text, origin=origin)
    _, _, _, _ = await projects.add_source_checked(id, checked, services, registry)
    warnings = [reason] if reason and origin == "none" else []
    if config.type == "prometheus":
        kube, _, _ = await pod_data(services, config)
        if not kube:
            warnings.append(
                f"{config.name} holds no pod data (kube-state-metrics). A dashboard on it "
                "would be empty."
            )
    return answer(
        "project_add_source",
        f"Add {config.name} to {project.name}",
        {"kind": "project", "id": id, "name": project.name, "source": config.name},
        None,
        {"sources": [_shown(config, True, text, reason if origin != "none" else None)]},
        apply=checked.model_dump(mode="json", exclude_none=True),
        warnings=warnings or None,
    )


# -- projects and links -------------------------------------------------------------------------


class RenameIn(_Body):
    name: str


async def _name_free(services: MonitoringServices, id: str, name: str) -> None:
    for p in await services.projects.list():
        if p.id != id and p.name.casefold() == name.casefold():
            raise projects._taken(NameTaken("project", p.name))


@router.post("/projects/{id}/plan")
async def plan_project_rename(id: str, body: RenameIn, request: Request) -> dict:
    """What `PATCH /projects/{id}` would change: the name."""
    services: MonitoringServices = request.app.state.monitoring
    project = await projects._project(services, id)
    name = checked_name(body.name)
    target = {"kind": "project", "id": id, "name": project.name}
    if name == project.name:
        return answer(
            "project_rename",
            f"Rename {project.name}",
            target,
            {"name": name},
            {"name": name},
            blocked=f"The project is already called {name}.",
        )
    await _name_free(services, id, name)
    return answer(
        "project_rename",
        f"Rename project {project.name} to {name}",
        target,
        {"name": project.name},
        {"name": name},
        apply={"name": name},
    )


class LinkPlanIn(_Body):
    filter: str | None = None


@router.post("/projects/{id}/sources/{source_id}/plan")
async def plan_link_source(id: str, source_id: str, body: LinkPlanIn, request: Request) -> dict:
    """What `PUT /projects/{id}/sources/{source_id}` would do: link the source, or change the
    filter of its link. A `filter` left out is the one the setup page suggests."""
    services: MonitoringServices = request.app.state.monitoring
    project = await projects._project(services, id)
    source = await projects._source(services, source_id)
    origin: FilterOrigin = "user"
    note = None
    if body.filter is None:
        cluster = None
        if project.cluster_id is not None:
            try:
                cluster = await request.app.state.registry.get(project.cluster_id)
            except KeyError:  # the hub no longer knows the cluster; a filter is still suggested
                cluster = None
        s = await suggest_filter(
            kind=project.kind,
            cluster=cluster,
            source=source,
            connector=services.connectors.get(source.type),
            transport=services.transports.for_source(source),
        )
        matchers, origin, note = s.matchers, s.origin, s.reason
    else:
        matchers = projects._matchers(body.filter)
    text = render_matchers(matchers)
    old = next((link for link in project.links if link.source_id == source_id), None)
    before = (
        None if old is None else {"linked": True, "filter": render_matchers(old.matchers) or None}
    )
    after = {"linked": True, "filter": text or None}
    same = before == after
    if note and origin != "none":
        after["filter_note"], note = note, None
    verb = "Change the filter of" if old else "Link"
    return answer(
        "project_link_source",
        f"{verb} {source.name} in {project.name}",
        {"kind": "project", "id": id, "name": project.name, "source": source.name},
        before,
        after,
        apply={"filter": text, "origin": origin},
        warnings=[note] if note else None,
        blocked="The source is already linked with that filter." if same else None,
    )


@router.post("/projects/{id}/sources/{source_id}/unlink/plan")
async def plan_unlink_source(id: str, source_id: str, request: Request) -> dict:
    """What `DELETE /projects/{id}/sources/{source_id}` would do, and what stops getting data."""
    services: MonitoringServices = request.app.state.monitoring
    project = await projects._project(services, id)
    if not any(link.source_id == source_id for link in project.links):
        raise projects._gone(projects.NOT_LINKED)
    source = await projects._source(services, source_id)
    dashboards, rules = await services.projects.unlink_review(id, source_id)
    affects = {
        "dashboards": [{"id": d.id, "name": d.name, "owner": d.owner} for d in dashboards],
        "alert_rules": [{"id": r.id, "name": r.name, "owner": r.owner} for r in rules],
    }
    warnings = []
    if dashboards or rules:
        warnings.append(
            f"{len(dashboards)} dashboard(s) and {len(rules)} alert rule(s) stop getting data."
        )
    return answer(
        "project_unlink_source",
        f"Unlink {source.name} from {project.name}",
        {"kind": "project", "id": id, "name": project.name, "source": source.name},
        {"linked": True},
        {"linked": False},
        affects=affects,
        apply={},
        warnings=warnings or None,
    )


# -- groups -------------------------------------------------------------------------------------


async def _group_name_free(services: MonitoringServices, id: str | None, name: str) -> None:
    for g in await services.groups.list():
        if g.id != id and g.name.casefold() == name.casefold():
            raise projects._taken(NameTaken("group", g.name))


class GroupCreateIn(_Body):
    name: str
    project_ids: list[str]


@router.post("/groups/plan")
async def plan_group_create(body: GroupCreateIn, request: Request) -> dict:
    """What `POST /groups` would create."""
    services: MonitoringServices = request.app.state.monitoring
    name, details = await projects.new_group_checked(services, body.name, body.project_ids)
    await _group_name_free(services, None, name)
    return answer(
        "group_create",
        f"Create group {name}",
        {"kind": "group", "id": None, "name": name},
        None,
        {"name": name, "projects": details["projects"]},
        apply=body.model_dump(),
    )


class GroupSaveIn(_Body):
    name: str | None = None
    project_ids: list[str] | None = None
    version: str | None = None


@router.post("/groups/{id}/plan")
async def plan_group_save(id: str, body: GroupSaveIn, request: Request) -> dict:
    """What `PATCH /groups/{id}` would change: the name and/or the projects."""
    services: MonitoringServices = request.app.state.monitoring
    group = await projects._group(services, id)
    if body.project_ids is not None:
        check(body.version, stamp(sorted(group.project_ids)))
    names = await projects._project_names(services)
    name = checked_name(body.name) if body.name is not None else None
    before: dict = {"name": group.name, "projects": projects._chosen(names, group.project_ids)}
    after = dict(before)
    if name is not None and name != group.name:
        await _group_name_free(services, id, name)
        after["name"] = name
    if body.project_ids is not None:
        after["projects"] = projects._chosen(names, body.project_ids)
    return answer(
        "group_save",
        f"Change group {group.name}",
        {"kind": "group", "id": id, "name": group.name},
        before,
        after,
        apply=body.model_dump(exclude_none=True),
        blocked="Nothing would change." if before == after else None,
    )
