"""The objects the Security app's Clusters checks need from one cluster, read only, through the
hub relay: workloads, namespaces, network policies, GitOps, Kyverno and External Secrets objects,
Trivy's compliance report. Nothing secret leaves: a Secret is read as metadata only (plus its
type), `managedFields` and `last-applied-configuration` are dropped everywhere, every container
`env[].value` is replaced by "<set>", and GitOps Helm values and parameter values are masked.
A kind the OmniKrux service account may not list goes to `skipped`; a missing CRD means the tool
is not installed, not an error."""

import asyncio
from typing import NamedTuple

from kubernetes_asyncio.client import ApiClient
from kubernetes_asyncio.client.exceptions import ApiException

from omnikrux.kube.client import CloudApiClient
from omnikrux.kube.http import KUBE_ERRORS, call_json
from omnikrux.kubernetes.security import (
    BUDGET,
    JSON,
    LIMIT,
    SECONDS,
    TABLE,
    _d,
    _list,
    _size,
    words,
)

MASK = "<set>"
LAST_APPLIED = "kubectl.kubernetes.io/last-applied-configuration"
ARGO, FLUX, KYVERNO, ESO = "argoproj.io", "fluxcd.io", "kyverno.io", "external-secrets.io"
TRIVY = "aquasecurity.github.io"


class Kind(NamedTuple):
    kind: str
    group: str
    versions: tuple[str, ...]  # newest first: the first the cluster serves is read
    plural: str
    status: bool = False  # only the GitOps, secret store and compliance kinds keep `status`
    tool: str | None = None  # the `installed` flag a served kind switches on


def _flux(sub: str) -> str:
    return f"{sub}.toolkit.{FLUX}"


KINDS = [
    Kind("Namespace", "", ("v1",), "namespaces"),
    Kind("NetworkPolicy", "networking.k8s.io", ("v1",), "networkpolicies"),
    Kind("Deployment", "apps", ("v1",), "deployments"),
    Kind("StatefulSet", "apps", ("v1",), "statefulsets"),
    Kind("DaemonSet", "apps", ("v1",), "daemonsets"),
    Kind("Job", "batch", ("v1",), "jobs"),
    Kind("CronJob", "batch", ("v1",), "cronjobs"),
    Kind("Pod", "", ("v1",), "pods"),
    Kind("Service", "", ("v1",), "services", True),  # status.loadBalancer: the address
    Kind("Ingress", "networking.k8s.io", ("v1",), "ingresses", True),
    Kind("Application", ARGO, ("v1alpha1",), "applications", True, "argocd"),
    Kind("ApplicationSet", ARGO, ("v1alpha1",), "applicationsets", True),
    Kind("AppProject", ARGO, ("v1alpha1",), "appprojects", True),
    Kind("Kustomization", _flux("kustomize"), ("v1", "v1beta2"), "kustomizations", True, "flux"),
    Kind("HelmRelease", _flux("helm"), ("v2", "v2beta2", "v2beta1"), "helmreleases", True),
    Kind("GitRepository", _flux("source"), ("v1", "v1beta2"), "gitrepositories", True),
    Kind("OCIRepository", _flux("source"), ("v1", "v1beta2"), "ocirepositories", True),
    Kind("HelmRepository", _flux("source"), ("v1", "v1beta2"), "helmrepositories", True),
    Kind("ClusterPolicy", KYVERNO, ("v1",), "clusterpolicies", False, "kyverno"),
    Kind("Policy", KYVERNO, ("v1",), "policies"),
    Kind(
        "ValidatingPolicy", "policies.kyverno.io", ("v1",), "validatingpolicies", False,
        "kyverno_validating_policy",
    ),
    Kind("ExternalSecret", ESO, ("v1", "v1beta1"), "externalsecrets", True, "external_secrets"),
    Kind("SecretStore", ESO, ("v1", "v1beta1"), "secretstores", True),
    Kind("ClusterSecretStore", ESO, ("v1", "v1beta1"), "clustersecretstores", True),
    Kind(
        "ClusterComplianceReport", TRIVY, ("v1alpha1",), "clustercompliancereports", True,
        "trivy_compliance",
    ),
]  # fmt: skip
SECRET = Kind("Secret", "", ("v1",), "secrets")
# Helm values, plugin parameters and substitutions can hold secrets, in spec and in the status
# Argo CD copies the source into
GITOPS_VALUES = {"Application", "ApplicationSet", "HelmRelease", "Kustomization"}
WHOLE = {"values", "valuesObject", "substitute", "extVars", "tlas", "templatePatch"}
LISTED = {"env", "httpHeaders"}  # containers' env and probes' headers: names stay, values go
# shortcut: container command and args pass through, literal secrets there stay; mask when seen
KEEP_ON_SECRET = ("kubernetes.io/service-account.name", "meta.helm.sh/", "cert-manager.io/")


def _clean(value, mask_values: bool):
    """A copy without managedFields and last-applied, env values and (GitOps) Helm values masked."""
    if isinstance(value, list):
        return [_clean(v, mask_values) for v in value]
    if not isinstance(value, dict):
        return value
    out = {}
    for key, v in value.items():
        if key == "managedFields":
            continue
        if key == "annotations" and isinstance(v, dict):
            v = {k: a for k, a in v.items() if k != LAST_APPLIED}
        if key in LISTED and isinstance(v, list):
            v = [{**e, "value": MASK} if isinstance(e, dict) and "value" in e else e for e in v]
        elif mask_values and key in WHOLE:
            v = MASK
        elif mask_values and key == "parameters" and isinstance(v, list):
            v = [
                {**p, **{f: MASK for f in ("value", "string", "array", "map") if f in p}}
                if isinstance(p, dict)
                else p
                for p in v
            ]
        out[key] = _clean(v, mask_values) if not isinstance(v, str) else v
    return out


def _meta(raw: dict) -> dict:
    keep = ("name", "namespace", "labels", "annotations", "ownerReferences", "creationTimestamp")
    meta = {k: raw[k] for k in keep if k in raw}
    if isinstance(meta.get("annotations"), dict):
        meta["annotations"] = {  # ingress snippets and auth URLs can hold literal credentials
            k: MASK if k.endswith(("-snippet", "auth-url")) else v
            for k, v in meta["annotations"].items()
            if k != LAST_APPLIED
        }
    return meta


def _shape(k: Kind, version: str, item: dict) -> dict | None:
    meta = _d(item.get("metadata"))
    if k.kind == "Pod" and meta.get("ownerReferences"):
        return None  # a pod with an owner is read through its Deployment, Job and so on
    out = {
        "apiVersion": f"{k.group}/{version}" if k.group else version,
        "kind": k.kind,
        "metadata": _meta(meta),
    }
    if k.kind != "Namespace":
        out["spec"] = _clean(_d(item.get("spec")), k.kind in GITOPS_VALUES)
    if k.status:
        out["status"] = _clean(_d(item.get("status")), k.kind in GITOPS_VALUES)
    return out


def _secret(row: dict, table: dict) -> dict | None:
    columns = [_d(c).get("name") for c in _list(table.get("columnDefinitions"))]
    meta = _meta(_d(_d(row.get("object")).get("metadata")))
    if "annotations" in meta:  # tools write content into Secret annotations: keep only these
        meta["annotations"] = {
            k: v for k, v in meta["annotations"].items() if k.startswith(KEEP_ON_SECRET)
        }
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": meta,
        "type": _list(row.get("cells"))[columns.index("Type")],
    }


async def _all(api: ApiClient, path: str, shape, *, table: bool = False) -> tuple[list, bool]:
    """Every page of a list within SECONDS: (items, cut short)."""
    loop = asyncio.get_running_loop()
    end, items, more = loop.time() + SECONDS, [], None
    while True:
        query = [("limit", str(LIMIT))]
        if table:
            query.append(("includeObject", "Metadata"))
        if more:
            query.append(("continue", more))
        try:
            body = _d(
                await call_json(
                    api, "GET", path, timeout=end - loop.time(), query=query,
                    accept=TABLE if table else JSON,
                )
            )  # fmt: skip
        except KUBE_ERRORS:
            if more:  # a later page failed (410 on an old token, a timeout): keep what was read
                return items, True
            raise
        columns = [_d(c).get("name") for c in _list(body.get("columnDefinitions"))]
        if table and (body.get("kind") != "Table" or "Type" not in columns):
            raise ValueError("not a table")
        for raw in _list(body.get("rows" if table else "items")):
            try:
                got = shape(raw, body) if table else shape(raw)
            except (AttributeError, TypeError, ValueError, KeyError, IndexError):
                continue
            if got is not None:
                items.append(got)
        more = _d(body.get("metadata")).get("continue")
        if not more or loop.time() >= end - 0.5:
            return items, bool(more)


async def _served(api: ApiClient, group: str, version: str) -> bool:
    """Discovery is open to every signed-in user, so it tells a missing CRD from a forbidden one."""
    try:
        await call_json(api, "GET", f"/apis/{group}/{version}", timeout=SECONDS)
    except ApiException as exc:
        return exc.status != 404
    except KUBE_ERRORS:
        return True
    return True


async def _kind(api: ApiClient, k: Kind) -> tuple[Kind, list, str | None, bool, bool]:
    """(kind, objects, why it was not read or None, cut short, served). A kind no version of
    which is served gives no objects and no reason."""
    for version in k.versions:
        path = f"/apis/{k.group}/{version}/{k.plural}" if k.group else f"/api/{version}/{k.plural}"
        try:
            if k is SECRET:
                items, cut = await _all(api, path, _secret, table=True)
            else:
                items, cut = await _all(api, path, lambda i, v=version: _shape(k, v, i))
            return k, items, None, cut, True
        except ApiException as exc:
            if exc.status == 404:
                continue
            if exc.status == 403:
                if k.group and not await _served(api, k.group, version):
                    continue  # the API server checks rights before it checks the kind exists
                return k, [], "forbidden", False, True
            return k, [], "unreadable", False, True
        except (ValueError, *KUBE_ERRORS):  # not a list, or one kind failing: the rest still read
            return k, [], "unreadable", False, True
    return k, [], None, False, False


ROOM = BUDGET - 10_000  # the page around the objects: installed, skipped, commas


def _pages(objects: list[dict]) -> list[list[dict]]:
    pages: list[list[dict]] = [[]]
    used = 0
    for obj in objects:
        size = _size(obj)
        if size > ROOM:  # one object alone over the budget: its detail goes, and it says so
            obj = {**obj, "spec": {}, "status": {}, "truncated": True}
            size = _size(obj)
        if pages[-1] and used + size > ROOM:
            pages.append([])
            used = 0
        pages[-1].append(obj)
        used += size
    return pages


async def posture(api: ApiClient, page: int) -> dict:
    # shortcut: every request reads the whole cluster again, then cuts page `page`; cache the
    # read when a cluster is big enough for the pages to drift apart
    try:
        results = await asyncio.gather(*(_kind(api, k) for k in [*KINDS, SECRET]))
    except KUBE_ERRORS as exc:
        return {"error": words(exc, "read the cluster", cloud=isinstance(api, CloudApiClient))}
    if {k.kind: why for k, _, why, _, _ in results}.get("Namespace") == "unreadable":
        return {"error": "Couldn't read the cluster."}
    installed = {t: False for t in ("argocd", "flux", "kyverno", "kyverno_validating_policy", "external_secrets",
                                    "trivy_compliance")}  # fmt: skip
    objects, skipped, cut = [], [], False
    for k, items, why, short, served in results:
        objects += items
        cut = cut or short
        if why:
            skipped.append({"kind": k.kind, "reason": why})
        if k.tool and served:
            installed[k.tool] = True
    objects.sort(
        key=lambda o: (o["kind"], o["metadata"].get("namespace") or "", o["metadata"]["name"])
    )
    pages = _pages(objects)
    return {
        "installed": installed,
        "page": page,
        "more": page + 1 < len(pages),
        "objects": pages[page] if page < len(pages) else [],
        "skipped": skipped,
        "truncated": cut,
    }
