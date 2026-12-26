"""What Kubernetes tells the assistant about itself (spec 2026-12-16 section 6, D21): read tools
over the app's own GET routes, and the changes it may prepare. Every change points at the shared
action pipeline's plan step, which only plans; the person applies from the review sheet."""

from fastapi import APIRouter, HTTPException, Request
from kubernetes_asyncio.client import ApiClient

from omnikrux.actions import authz
from omnikrux.appkit_assistant import pack_path, validate_pack
from omnikrux.kubernetes import KUBERNETES_VERSION
from omnikrux.resources.api import _call, _get_json, _kind_spec
from omnikrux.resources.kinds import target_problem
from omnikrux.security.identity import identity_of, scopes

router = APIRouter()

NS = {"type": "string", "description": "The namespace; leave out for a cluster-scoped kind."}
CLUSTER = {"type": "string", "description": "The cluster id, from the page or list_clusters."}
KIND = {"type": "string", "description": "The kind key, like deployments.apps, pods or nodes."}
NAME = {"type": "string", "description": "The object name."}
MY = "/api/clusters/{cluster_id}"
LISTED = 200  # objects read per list: the pack keeps 100, `more` says there are others


def _read(name, description, path, props, required, keep, items=None):
    return {
        "name": name,
        "description": description,
        "method": "GET",
        "path": path,
        "args_schema": {
            "type": "object",
            "properties": props,
            "required": required,
            "additionalProperties": False,
        },
        # Each tool reads one cluster, so a failed call is its only gap (coverage null).
        "shape": {"keep": keep, "limit": 100, "items": items, "coverage": None},
    }


def _change(kind, description, params, destructive=False, target="The object to change."):
    return {
        "kind": kind,
        "description": description,
        "args_schema": {
            "type": "object",
            "properties": {
                "action": {"const": kind},
                "target": {
                    "type": "object",
                    "description": target,
                    "properties": {
                        "cluster_id": CLUSTER,
                        "kind_key": KIND,
                        "namespace": NS,
                        "name": NAME,
                    },
                    "required": ["cluster_id", "kind_key", "name"],
                    "additionalProperties": False,
                },
                "params": {"type": "object", **params},
            },
            "required": ["action", "target", "params"],
            "additionalProperties": False,
        },
        "plan": {"method": "POST", "path": "/api/actions/plan"},
        "destructive": destructive,
    }


_NONE = {"properties": {}, "additionalProperties": False}

PACK = {
    "app": "kubernetes",
    "version": KUBERNETES_VERSION,
    "summary": (
        "Kubernetes clusters and their workloads: what runs where, its state, events and"
        " revisions, and changes prepared for review (scale, restart, edit, cordon, delete)."
    ),
    "instructions": (
        "Always name the cluster and the namespace of an object, and say when a cluster is"
        " production. Read the object (describe_resource or describe_pod) before saying why it"
        " is unhealthy; the events say most. To edit, read resource_yaml first and send the whole"
        " document back changed; never edit or create a Secret and never ask for a Secret's values."
        " Scale, restart and rollback work on workloads, cordon, uncordon and drain on nodes,"
        " evict on a pod. To find out why a pod crashes, read describe_pod, then pod_logs with"
        " previous true. To roll out a new app, prepare one object per step and give each a"
        " `then`: first the namespace (create, kind_key namespaces), then the Deployment"
        " (deployments.apps), then its Service (services), each as one YAML document; the"
        " next step only after the person applied the one before. Delete, drain and evict are"
        " destructive: say what goes with them. You prepare changes only; the person reviews"
        " and applies them."
    ),
    "tools": [
        _read(
            "list_clusters",
            "The clusters this person can read: id, name, environment, provider and state."
            " A state of unknown means not opened since the start, not that the cluster is down.",
            "/api/kubernetes/assistant/clusters",
            {},
            [],
            ["id", "name", "environment", "provider", "state", "message"],
        ),
        _read(
            "list_resources",
            "Objects of one kind in a namespace (or the whole cluster when left out), each with"
            " its status columns: what runs in a namespace, which pods are not ready.",
            f"{MY}/assistant/resources/{{kind_key}}",
            {"cluster_id": CLUSTER, "kind_key": KIND, "namespace": NS},
            ["cluster_id", "kind_key"],
            ["items", "more"],
            items="items",
        ),
        _read(
            "describe_resource",
            "One object of any kind: its fields, conditions, labels, owner and events.",
            f"{MY}/resources/{{kind_key}}/{{name}}/describe",
            {"cluster_id": CLUSTER, "kind_key": KIND, "name": NAME, "namespace": NS},
            ["cluster_id", "kind_key", "name"],
            [
                "kind",
                "name",
                "namespace",
                "created_at",
                "fields",
                "sections",
                "conditions",
                "labels",
                "owner",
                "events",
                "events_error",
                "pod_selector",
            ],
        ),
        _read(
            "describe_pod",
            "One pod: status, node, owner, each container's state and restarts, and events.",
            f"{MY}/pods/{{namespace}}/{{name}}/describe",
            {"cluster_id": CLUSTER, "namespace": NS, "name": NAME},
            ["cluster_id", "namespace", "name"],
            [
                "pod",
                "containers",
                "init_containers",
                "conditions",
                "labels",
                "events",
                "events_error",
            ],
        ),
        _read(
            "pod_logs",
            "The last lines of one container's log (previous true: the run before the last restart,"
            " which says why it crashed). Needs the namespace and pod name from list_resources.",
            f"{MY}/assistant/logs/{{namespace}}/{{name}}",
            {
                "cluster_id": CLUSTER,
                "namespace": NS,
                "name": {"type": "string", "description": "The pod name."},
                "container": {"type": "string", "description": "Leave out for the first one."},
                "previous": {"type": "boolean"},
                "lines": {"type": "integer", "minimum": 1, "maximum": 200},
            },
            ["cluster_id", "namespace", "name"],
            ["container", "previous", "lines", "cut"],
        ),
        _read(
            "resource_yaml",
            "One object as YAML, with a Secret's values masked.",
            f"{MY}/resources/{{kind_key}}/{{name}}/yaml",
            {"cluster_id": CLUSTER, "kind_key": KIND, "name": NAME, "namespace": NS},
            ["cluster_id", "kind_key", "name"],
            ["yaml"],
        ),
        _read(
            "deployment_revisions",
            "A deployment's revisions (its ReplicaSets), newest first.",
            f"{MY}/deployments/{{namespace}}/{{name}}/revisions",
            {"cluster_id": CLUSTER, "namespace": NS, "name": NAME},
            ["cluster_id", "namespace", "name"],
            ["revision", "created_at", "images", "current"],
        ),
    ],
    "changes": [
        _change(
            "create",
            "Create one new object from one YAML document (a Namespace, Deployment, Service,"
            " ConfigMap...), never a Secret. The target names the same object as the YAML. One that can"
            " give rights or open something (a ClusterRoleBinding, a privileged or host-mounted"
            " workload, a LoadBalancer, any other kind) always waits for the person.",
            {
                "properties": {"yaml": {"type": "string", "maxLength": 100000}},
                "required": ["yaml"],
                "additionalProperties": False,
            },
            target="The object to create: its kind_key, namespace (none for a Namespace) and name.",
        ),
        _change(
            "scale",
            "Set the replicas of a Deployment, StatefulSet or ReplicaSet.",
            {
                "properties": {"replicas": {"type": "integer", "minimum": 0, "maximum": 1000}},
                "required": ["replicas"],
                "additionalProperties": False,
            },
            destructive=True,
        ),
        _change(
            "restart",
            "Rolling restart of a Deployment, StatefulSet or DaemonSet.",
            _NONE,
            destructive=True,
        ),
        _change(
            "rollback",
            "Roll a Deployment back to an earlier revision (see deployment_revisions).",
            {
                "properties": {"revision": {"type": "integer", "minimum": 1}},
                "required": ["revision"],
                "additionalProperties": False,
            },
            destructive=True,
        ),
        _change(
            "edit",
            "Replace an object with changed YAML (never a Secret). Read resource_yaml first. One that"
            " adds rights or opens something up always waits for the person.",
            {
                "properties": {"yaml": {"type": "string", "maxLength": 1000000}},
                "required": ["yaml"],
                "additionalProperties": False,
            },
        ),
        _change(
            "suspend",
            "Stop a CronJob from starting new runs (kind_key cronjobs).",
            _NONE,
            destructive=True,
        ),
        _change("resume", "Let a suspended CronJob start runs again (kind_key cronjobs).", _NONE),
        _change(
            "run_now", "Start a CronJob's run now, outside its schedule (kind_key cronjobs).", _NONE
        ),
        _change(
            "argo_refresh",
            "Ask Argo CD to compare an app with its source again (kind_key applications.argoproj.io).",
            _NONE,
        ),
        _change(
            "argo_sync",
            "Ask Argo CD to apply an app's source to the cluster, without deleting extra objects"
            " (kind_key applications.argoproj.io). It can replace running things.",
            _NONE,
            destructive=True,
        ),
        _change(
            "flux_reconcile",
            "Ask Flux to reconcile a Kustomization, HelmRelease or source now (kind_key such as"
            " kustomizations.kustomize.toolkit.fluxcd.io).",
            _NONE,
            destructive=True,
        ),
        _change("cordon", "Mark a node unschedulable (kind_key nodes).", _NONE, destructive=True),
        _change("uncordon", "Mark a node schedulable again (kind_key nodes).", _NONE),
        _change("delete", "Delete an object. It is gone for good.", _NONE, destructive=True),
        _change(
            "drain",
            "Cordon a node and evict its pods so they run elsewhere (kind_key nodes).",
            {
                "properties": {
                    "force": {
                        "type": "boolean",
                        "description": "Also evict pods no controller owns.",
                    },
                    "delete_emptydir_data": {
                        "type": "boolean",
                        "description": "Also evict pods whose emptyDir data is lost.",
                    },
                    "timeout_s": {"type": "integer", "minimum": 1, "maximum": 3600},
                },
                "additionalProperties": False,
            },
            destructive=True,
        ),
        _change(
            "evict",
            "Evict one pod, respecting its disruption budget (kind_key pods).",
            _NONE,
            destructive=True,
        ),
    ],
    "related": {"path": "/internal/hub/related"},
}


@router.get(pack_path("kubernetes"))
async def assistant_pack() -> dict:
    return PACK


@router.get("/api/kubernetes/assistant/clusters")
async def assistant_clusters(request: Request) -> list[dict]:
    """The clusters the caller reads anywhere in, so the assistant finds a cluster id (X101)."""
    identity, state = identity_of(request), request.app.state
    seen = scopes(identity, "kubernetes")
    return [
        {"id": c.id, "name": c.name, "environment": c.environment.value,
         "provider": c.provider.value, **dict(zip(("state", "message"), state.hub.status(c.id)))}
        for c in await state.registry.list()
        if identity is None or seen.sees_cluster(c.id)
    ]  # fmt: skip


@router.get(f"{MY}/assistant/resources/{{kind_key}}")
async def assistant_resources(
    cluster_id: str, kind_key: str, request: Request, namespace: str = ""
) -> dict:
    """Up to `LISTED` objects of one kind as the console's rows (X101); cluster-wide needs the
    whole cluster."""
    ns = namespace or None
    await authz.require_read(request, cluster_id, ns)
    spec = await _kind_spec(request, cluster_id, kind_key)
    if ns and (problem := target_problem(spec, spec.plural, ns)):  # a node has no namespace
        raise HTTPException(status_code=422, detail=problem)
    query = (("limit", str(LISTED)),)
    if spec.label_selector:  # Helm releases are the Secrets labelled for Helm
        query += (("labelSelector", spec.label_selector),)

    async def run(api: ApiClient) -> dict:
        body = await _get_json(api, spec.list_path(ns), query)
        rows = [spec.to_row(o, cluster_id) for o in body.get("items") or []]
        items = [{"kind": r.kind, "namespace": r.namespace, "name": r.name, **r.columns}
                 for r in rows]  # fmt: skip
        return {"items": items, "more": bool((body.get("metadata") or {}).get("continue"))}

    return await _call(request, cluster_id, f"list {spec.plural}", run)


validate_pack(PACK)  # a pack outside the contract fails at import, never at the first ask
