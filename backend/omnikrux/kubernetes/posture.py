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
    Kind("ExternalSecret", ESO, ("v1", "v1beta1"), "externalsecrets", True, "external_secrets"),
    Kind("SecretStore", ESO, ("v1", "v1beta1"), "secretstores", True),
    Kind("ClusterSecretStore", ESO, ("v1", "v1beta1"), "clustersecretstores", True),
    Kind(
        "ClusterComplianceReport", TRIVY, ("v1alpha1",), "clustercompliancereports", True,
        "trivy_compliance",
    ),
]  # fmt: skip
SECRET = Kind("Secret", "", ("v1",), "secrets")
GITOPS_VALUES = {"Application", "ApplicationSet", "HelmRelease"}  # Helm values can hold secrets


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
        if key == "env" and isinstance(v, list):
            v = [{**e, "value": MASK} if isinstance(e, dict) and "value" in e else e for e in v]
        elif mask_values and key in ("values", "valuesObject"):
            v = MASK
        elif mask_values and key == "parameters" and isinstance(v, list):
            v = [{**p, "value": MASK} if isinstance(p, dict) and "value" in p else p for p in v]
        out[key] = _clean(v, mask_values) if not isinstance(v, str) else v
    return out


def _meta(raw: dict) -> dict:
    keep = ("name", "namespace", "labels", "annotations", "ownerReferences", "creationTimestamp")
    meta = {k: raw[k] for k in keep if k in raw}
    if isinstance(meta.get("annotations"), dict):
        meta["annotations"] = {k: v for k, v in meta["annotations"].items() if k != LAST_APPLIED}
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
        out["status"] = _clean(_d(item.get("status")), False)
    return out


def _secret(row: dict, table: dict) -> dict | None:
    columns = [_d(c).get("name") for c in _list(table.get("columnDefinitions"))]
    meta = _d(_d(row.get("object")).get("metadata"))
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "metadata": _meta(meta),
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
        body = _d(
            await call_json(
                api, "GET", path, timeout=end - loop.time(), query=query,
                accept=TABLE if table else JSON,
            )
        )  # fmt: skip
        if table and body.get("kind") != "Table":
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


async def _kind(api: ApiClient, k: Kind) -> tuple[Kind, list, str | None, bool, bool]:
    """(kind, objects, why it was not read or None, cut short, served). A kind no version of
    which is served gives no objects and no reason."""
    last = None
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
                return k, [], "forbidden", False, True
            last = exc
        except ValueError:  # a 2xx that is not what a list looks like
            return k, [], "unreadable", False, True
    if last is not None:
        raise last
    return k, [], None, False, False


def _pages(objects: list[dict]) -> list[list[dict]]:
    pages: list[list[dict]] = [[]]
    used = 0
    for obj in objects:
        size = _size(obj)
        if size > BUDGET:  # one object alone over the budget: its detail goes, and it says so
            obj = {**obj, "status": {}, "truncated": True}
            size = _size(obj)
        if pages[-1] and used + size > BUDGET:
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
    installed = {t: False for t in ("argocd", "flux", "kyverno", "external_secrets",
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
