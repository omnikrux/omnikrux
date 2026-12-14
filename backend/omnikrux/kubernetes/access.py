"""Who reaches what in one cluster, read only, for the Compliance Access area through the hub
relay: every RoleBinding and ClusterRoleBinding with its subjects, and a short set of risky flags
taken from the role it binds. Nothing here changes the cluster."""

import asyncio
from datetime import datetime

from kubernetes_asyncio.client import ApiClient

from omnikrux.kubernetes.security import _d, _list, _read

RBAC = "/apis/rbac.authorization.k8s.io/v1"
BUILT_IN = ("kubernetes.io/bootstrapping", "rbac-defaults")
READS = {"get", "list", "watch", "*"}


def _role(raw: dict) -> tuple[tuple[str, str], list[str]]:
    """A role's key and its risky flags: cluster_admin, secrets (can read Secrets), exec."""
    meta, flags = _d(raw.get("metadata")), set()
    for rule in _list(raw.get("rules")):
        rule = _d(rule)
        groups, kinds, verbs = (
            set(_list(rule.get(k))) for k in ("apiGroups", "resources", "verbs")
        )
        core = bool(groups & {"", "*"})
        if {"*"} <= groups and {"*"} <= kinds and {"*"} <= verbs:
            flags.add("cluster_admin")
        if core and kinds & {"secrets", "*"} and verbs & READS:
            flags.add("secrets")
        # exec and attach are a create (a get on older clusters)
        if core and kinds & {"pods/exec", "pods/attach", "*"} and verbs & {"create", "get", "*"}:
            flags.add("exec")
    if meta.get("name") == "cluster-admin" and not meta.get("namespace"):
        flags.add("cluster_admin")
    return (meta.get("namespace") or "", meta["name"]), sorted(flags)


def _binding(raw: dict) -> dict:
    meta, ref = _d(raw.get("metadata")), _d(raw.get("roleRef"))
    built_in = _d(meta.get("labels")).get(BUILT_IN[0]) == BUILT_IN[1]
    return {
        "kind": "RoleBinding" if meta.get("namespace") else "ClusterRoleBinding",
        "namespace": meta.get("namespace"),
        "name": meta["name"],
        "uid": meta.get("uid"),  # so a link can open this one binding
        "role": {"kind": ref["kind"], "name": ref["name"]},
        "subjects": [
            {"kind": s["kind"], "name": s["name"], "namespace": s.get("namespace")}
            for s in map(_d, _list(raw.get("subjects")))
        ],
        "built_in": built_in or str(meta["name"]).startswith("system:"),
    }


async def summary(api: ApiClient, now: datetime) -> dict:
    """Every binding with its subjects and flags. A role that was not read leaves the flags
    unknown (None), never empty; a cut page says `truncated`."""
    roles, cluster_roles, bound, cluster_bound = await asyncio.gather(
        _read(api, f"{RBAC}/roles", "list Roles", _role),
        _read(api, f"{RBAC}/clusterroles", "list ClusterRoles", _role),
        _read(api, f"{RBAC}/rolebindings", "list RoleBindings", _binding),
        _read(api, f"{RBAC}/clusterrolebindings", "list ClusterRoleBindings", _binding),
    )
    known = {
        k: v
        for part in (roles, cluster_roles)
        if part and "items" in part
        for k, v in part["items"]
    }
    roles_whole = all(p and "items" in p and not p["truncated"] for p in (roles, cluster_roles))
    out = {"read_at": now.isoformat()}
    for part in (bound, cluster_bound):
        if not part or "error" in part:
            out["error"] = (part or {}).get("error") or "Couldn't list RBAC bindings: not served."
            return out
    items = bound["items"] + cluster_bound["items"]
    for b in items:
        key = ((b["namespace"] or "") if b["role"]["kind"] == "Role" else "", b["role"]["name"])
        # Missing from a whole read: the role is gone, so the binding grants nothing.
        b["flags"] = known.get(key, [] if roles_whole else None)
    return out | {"items": items, "truncated": bound["truncated"] or cluster_bound["truncated"]}
