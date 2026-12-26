"""Refresh and sync of an Argo CD Application, reconcile now of a Flux object.

All through the Kubernetes API with the caller's own rights, the way each tool is asked from
outside: Argo CD reads its `refresh` annotation and the Application's `operation` field, Flux the
`requestedAt` annotation. OmniKrux only asks; the tool does the work and its status says how it went.

Neither object can use its generation as precondition: an Application has no status subresource, so
every status write bumps it. The apply reads the object again, compares what the review showed, and
patches exactly the version it read."""

from datetime import UTC, datetime

from kubernetes_asyncio.client import ApiClient
from kubernetes_asyncio.client.exceptions import ApiException

from omnikrux.actions.pipeline import (
    CONFLICT_STATUS,
    ActionError,
    Applied,
    ApplyContext,
    ClusterRef,
    Planned,
    Target,
)
from omnikrux.actions.workloads import _patch, _read, _test, _uid, _where
from omnikrux.resources.describe_any import (
    ARGO_REFRESH,
    FLUX_REQUESTED,
    argo_revisions,
    argo_target,
    flux_revision,
    flux_target,
    flux_waiting,
    named,
    out_of_sync,
)
from omnikrux.resources.kinds import KindSpec

ARGO = frozenset({"applications.argoproj.io"})
FLUX = frozenset(
    {
        "kustomizations.kustomize.toolkit.fluxcd.io",
        "helmreleases.helm.toolkit.fluxcd.io",
        *(
            f"{kind}.source.toolkit.fluxcd.io"
            for kind in ("gitrepositories", "ocirepositories", "helmrepositories", "helmcharts",
                         "buckets")
        ),
    }
)  # fmt: skip
LISTED = 20  # objects a review names; it says how many more there are

RUNNING = "A sync is already running{message}. Wait for it to end."
DELETING = "{name} is being deleted."
NOT_COMPARED = "Argo CD has no comparison of this app yet{why}. Refresh it first."
REFRESH_ASKED = "A refresh is already asked for and Argo CD has not done it yet."
REFRESH_MEANS = "Argo CD reads the source again and compares it with the cluster."
AUTOMATED = "This app syncs by itself: what the refresh finds is applied without another question."
AUTOMATED_PRUNE = "Its own automatic sync also deletes objects that are gone from the source."
CAN_REPLACE = "This can change, restart or replace what is running."
NO_PRUNE = "Objects that are no longer in the source are left alone, and nothing is forced."
REPLACES = "This app's own sync options replace objects instead of changing them (Replace=true)."
ELSEWHERE = (
    "It deploys to another cluster. If that cluster is read only in OmniKrux, it still changes: "
    "{tool} makes the change, not OmniKrux."
)
SUSPENDED = "{name} is suspended: Flux does nothing with it until someone resumes it."
RECONCILING = "Flux is already working on {name}{message}. Wait for it to end."
RECONCILE_ASKED = "A reconcile is already asked for and Flux has not done it yet."
OCI = "An OCI HelmRepository has nothing to reconcile: Flux reads it when a chart needs it."
FLUX_SOURCE = "Flux fetches this source again. What uses it follows by itself."
FLUX_APPLY = "Flux applies the revision it last fetched from the source."
FLUX_PRUNE = "This Kustomization deletes objects that are gone from its source (prune is on)."


def _changed() -> ApiException:
    return ApiException(status=CONFLICT_STATUS, reason="the object changed")


def _told(message: object) -> str:
    return f": {str(message).rstrip('.')}" if message else ""


def _unmoved(live: dict) -> list[dict]:
    """The object is exactly the one just read."""
    return [
        _test("/metadata/uid", _uid(live)),
        _test("/metadata/resourceVersion", live["metadata"].get("resourceVersion")),
    ]


async def _annotate(ctx: ApplyContext, spec, target, live: dict, key: str, value: str) -> None:
    op = {"op": "add", "path": "/metadata/annotations", "value": {key: value}}
    if live["metadata"].get("annotations"):
        path = f"/metadata/annotations/{key.replace('~', '~0').replace('/', '~1')}"
        op = {"op": "add", "path": path, "value": value}
    await _patch(ctx.api, spec, target, [*_unmoved(live), op])


# --- Argo CD ------------------------------------------------------------------------------------


def _argo_blocked(app: dict) -> list[str]:
    """Why no sync can start now, as Argo CD's own API would refuse it."""
    if app["metadata"].get("deletionTimestamp"):
        return [DELETING.format(name=app["metadata"].get("name"))]
    state = (app.get("status") or {}).get("operationState") or {}
    if app.get("operation") or state.get("phase") in ("Running", "Terminating"):
        return [RUNNING.format(message=_told(state.get("message")))]
    return []


def _argo_problem(app: dict) -> str | None:
    conditions = (app.get("status") or {}).get("conditions") or []
    return next((c.get("message") for c in conditions if "Error" in (c.get("type") or "")), None)


def _reviewed(app: dict) -> dict:
    """What a sync review shows and rests on; anything else may move between review and apply."""
    status = app.get("status") or {}
    return {
        "uid": _uid(app),
        "spec": app.get("spec"),
        "sync": status.get("sync"),
        "out": out_of_sync(app),
    }


class ArgoRefreshAction:
    kinds = ARGO

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        app = await _read(api, spec, target)
        summary = [REFRESH_MEANS]
        automated = ((app.get("spec") or {}).get("syncPolicy") or {}).get("automated")
        on = automated is not None and automated.get("enabled") is not False
        if on:
            summary.append(AUTOMATED)
            if automated.get("prune"):
                summary.append(AUTOMATED_PRUNE)
        asked = ARGO_REFRESH in (app["metadata"].get("annotations") or {})
        return Planned(
            title=f"Refresh {spec.kind} {target.name}",
            summary=summary,
            blocked=[REFRESH_ASKED] if asked else [],
            apply_label="Refresh",
            state={"uid": _uid(app), "spec": app.get("spec")},
        )

    async def apply(
        self, ctx: ApplyContext, target: Target, spec: KindSpec, planned: Planned
    ) -> Applied:
        app = await _read(ctx.api, spec, target)
        if {"uid": _uid(app), "spec": app.get("spec")} != planned.state:
            raise _changed()
        await _annotate(ctx, spec, target, app, ARGO_REFRESH, "normal")
        return Applied(f"Asked Argo CD to refresh {_where(target)}.")


class ArgoSyncAction:
    kinds = ARGO

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        app = await _read(api, spec, target)
        blocked = _argo_blocked(app)
        compared = ((app.get("status") or {}).get("sync") or {}).get("status")
        if not blocked and (compared not in ("Synced", "OutOfSync") or not argo_revisions(app)):
            blocked = [NOT_COMPARED.format(why=_told(_argo_problem(app)))]
        out = out_of_sync(app)
        where, here = argo_target(app, f"cluster {cluster.name}")
        revision = ", ".join(argo_revisions(app)) or "unknown"
        summary = [
            f"Argo CD applies {target.name} at revision {revision} to {where}.",
        ]
        if out:
            shown = [named(r) + (" (not in the source)" if r["extra"] else "") for r in out]
            more = f" and {len(shown) - LISTED} more" if len(shown) > LISTED else ""
            summary.append(f"Out of sync: {', '.join(shown[:LISTED])}{more}.")
        elif compared == "Synced":
            summary.append("Nothing is out of sync.")
        else:
            summary.append("Argo CD names no object that is out of sync.")
        summary += [CAN_REPLACE, NO_PRUNE]
        options = ((app.get("spec") or {}).get("syncPolicy") or {}).get("syncOptions") or []
        if options:
            summary.append(f"The app's own sync options stay: {', '.join(options)}.")
        warnings = [] if here else [ELSEWHERE.format(tool="Argo CD")]
        if "Replace=true" in options:
            warnings.append(REPLACES)
        return Planned(
            title=f"Sync {spec.kind} {target.name}",
            summary=summary,
            warnings=warnings,
            blocked=blocked,
            apply_label="Sync",
            state=_reviewed(app),
        )

    async def apply(
        self, ctx: ApplyContext, target: Target, spec: KindSpec, planned: Planned
    ) -> Applied:
        app = await _read(ctx.api, spec, target)
        if blocked := _argo_blocked(app):
            raise ActionError(CONFLICT_STATUS, " ".join(blocked))
        if _reviewed(app) != planned.state:
            raise _changed()
        policy = app["spec"].get("syncPolicy") or {}
        found = app["status"]["sync"]
        # The revision the review named, not whatever the branch points at by now.
        sync = {k: found[k] for k in ("revision", "revisions") if found.get(k)}
        operation = {
            "initiatedBy": {"username": "OmniKrux"},
            "sync": {**sync, "prune": False, "syncOptions": policy.get("syncOptions") or []},
        }
        if policy.get("retry"):
            operation["retry"] = policy["retry"]
        op = {"op": "add", "path": "/operation", "value": operation}
        await _patch(ctx.api, spec, target, [*_unmoved(app), op])
        return Applied(f"Asked Argo CD to sync {_where(target)}. Its details show how it goes.")


# --- Flux ---------------------------------------------------------------------------------------


def _flux_blocked(spec: KindSpec, obj: dict) -> list[str]:
    name, status = obj["metadata"].get("name"), obj.get("status") or {}
    if obj["metadata"].get("deletionTimestamp"):
        return [DELETING.format(name=name)]
    if (obj.get("spec") or {}).get("suspend"):
        return [SUSPENDED.format(name=name)]
    if spec.kind == "HelmRepository" and (obj.get("spec") or {}).get("type") == "oci":
        return [OCI]
    for c in status.get("conditions") or []:
        # ProgressingWithRetry: the last try failed and Flux waits for the next one, so asking helps
        if (c.get("type"), c.get("status")) == ("Reconciling", "True") and (
            c.get("reason") != "ProgressingWithRetry"
        ):
            return [RECONCILING.format(name=name, message=_told(c.get("message")))]
    return [RECONCILE_ASKED] if flux_waiting(obj) else []


class FluxReconcileAction:
    kinds = FLUX

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        obj = await _read(api, spec, target)
        own = obj.get("spec") or {}
        warnings = []
        revision = flux_revision(obj)
        if spec.group == "source.toolkit.fluxcd.io":
            summary = [FLUX_SOURCE]
        else:
            where, here = flux_target(obj, f"cluster {cluster.name}")
            summary = [FLUX_APPLY, f"It deploys to {where}.", CAN_REPLACE]
            if not here:
                warnings.append(ELSEWHERE.format(tool="Flux"))
            if own.get("prune"):
                warnings.append(FLUX_PRUNE)
        if revision:
            summary.append(f"Revision now: {revision}.")
        return Planned(
            title=f"Reconcile {spec.kind} {target.name} now",
            summary=summary,
            warnings=warnings,
            blocked=_flux_blocked(spec, obj),
            apply_label="Reconcile now",
            state={"uid": _uid(obj), "spec": obj.get("spec")},
        )

    async def apply(
        self, ctx: ApplyContext, target: Target, spec: KindSpec, planned: Planned
    ) -> Applied:
        obj = await _read(ctx.api, spec, target)
        if blocked := _flux_blocked(spec, obj):
            raise ActionError(CONFLICT_STATUS, " ".join(blocked))
        if {"uid": _uid(obj), "spec": obj.get("spec")} != planned.state:
            raise _changed()
        await _annotate(ctx, spec, target, obj, FLUX_REQUESTED, datetime.now(UTC).isoformat())
        return Applied(
            f"Asked Flux to reconcile {spec.kind} {_where(target)}. Its details show how it goes."
        )
