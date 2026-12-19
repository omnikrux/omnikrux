"""What Kubernetes tells the assistant about itself (spec 2026-12-16 section 6, D21): read tools
over the app's own GET routes, and the changes it may prepare. Every change points at the shared
action pipeline's plan step, which only plans; the person applies from the review sheet."""

from fastapi import APIRouter

from omnikrux.appkit_assistant import pack_path, validate_pack
from omnikrux.kubernetes import KUBERNETES_VERSION

router = APIRouter()

NS = {"type": "string", "description": "The namespace; leave out for a cluster-scoped kind."}
CLUSTER = {"type": "string", "description": "The cluster id, from the page or the clusters list."}
KIND = {"type": "string", "description": "The kind key, like deployments.apps, pods or nodes."}
NAME = {"type": "string", "description": "The object name."}
MY = "/api/clusters/{cluster_id}"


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
        " document back changed; never edit a Secret and never ask for a Secret's values. Scale,"
        " restart and rollback work on workloads, cordon and uncordon on nodes. A delete is"
        " destructive: say what goes with it. You prepare changes only; the person reviews and"
        " applies them."
    ),
    "tools": [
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
            "scale",
            "Set the replicas of a Deployment, StatefulSet or ReplicaSet.",
            {
                "properties": {"replicas": {"type": "integer", "minimum": 0, "maximum": 1000}},
                "required": ["replicas"],
                "additionalProperties": False,
            },
        ),
        _change("restart", "Rolling restart of a Deployment, StatefulSet or DaemonSet.", _NONE),
        _change(
            "rollback",
            "Roll a Deployment back to an earlier revision (see deployment_revisions).",
            {
                "properties": {"revision": {"type": "integer", "minimum": 1}},
                "required": ["revision"],
                "additionalProperties": False,
            },
        ),
        _change(
            "edit",
            "Replace an object with changed YAML (never a Secret). Read resource_yaml first.",
            {
                "properties": {"yaml": {"type": "string", "maxLength": 1000000}},
                "required": ["yaml"],
                "additionalProperties": False,
            },
        ),
        _change("cordon", "Mark a node unschedulable (kind_key nodes).", _NONE),
        _change("uncordon", "Mark a node schedulable again (kind_key nodes).", _NONE),
        _change("delete", "Delete an object. It is gone for good.", _NONE, destructive=True),
    ],
    "related": {"path": "/internal/hub/related"},
}


@router.get(pack_path("kubernetes"))
async def assistant_pack() -> dict:
    return PACK


validate_pack(PACK)  # a pack outside the contract fails at import, never at the first ask
