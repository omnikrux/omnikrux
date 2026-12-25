"""What the hub reads from Kubernetes for one person's attention list (hub relay, read only, not
audited): clusters that cannot be reached and failing pods the person may see. Nothing is held
between visits (a pod watch lives only while a browser watches), so each cluster is read now,
all at once, each with its own short limit; one that cannot answer is named in `partial`."""

import asyncio
import time
from urllib.parse import quote

from aiohttp import ClientError
from fastapi import APIRouter, Query, Request
from kubernetes_asyncio.client import CoreV1Api
from kubernetes_asyncio.client.exceptions import ApiException

from omnikrux.actions.authz import sees_row
from omnikrux.kube.http import read_json
from omnikrux.kube.tokens import ClusterUnavailable
from omnikrux.resources.rows import pod_status
from omnikrux.security.identity import identity_of, scopes

internal = APIRouter(prefix="/internal")

READ_SECONDS = 2.5
MOST = 50
RESOURCES = 8  # resources named in Ctrl K
PAGE, PAGES = 500, 10  # up to 5,000 pods a cluster
RANK = {"critical": 0, "warning": 1}
SHARE_SECONDS = 30
FAILED_SECONDS = 3  # long enough to stop a refresh storm, short enough for Try again
# shortcut: 30 s per-process cache, move to the watch cache if one exists
_read_at: dict[str, tuple[float, list[dict] | Exception]] = {}
_reading: dict[str, asyncio.Task] = {}


class Pods(list):
    """Every pod of one cluster, cut down to what the hub uses; `capped` when the read stopped at PAGES pages."""

    capped = False


async def _pods(request: Request, cluster_id: str) -> Pods:
    out, token = Pods(), None
    async with request.app.state.connections.api(cluster_id) as api:
        for page in range(PAGES):
            found = await read_json(
                CoreV1Api(api).list_pod_for_all_namespaces(
                    limit=PAGE,
                    _continue=token,
                    _preload_content=False,
                    _request_timeout=READ_SECONDS,
                )
            )
            # kept 30 s for Ctrl K and Today: name, namespace and the status worked out now, nothing else
            for p in found.get("items") or []:
                meta = p.get("metadata") or {}
                reason, klass = pod_status(p)
                out.append(
                    {
                        "namespace": meta.get("namespace") or "",
                        "name": meta.get("name") or "",
                        "reason": reason,
                        "klass": klass,
                        "failed": (p.get("status") or {}).get("phase") == "Failed",
                    }
                )
            token = (found.get("metadata") or {}).get("continue")
            if not token:
                return out
    out.capped = True
    return out


async def _read(request: Request, cluster_id: str) -> list[dict] | Exception:
    try:
        got = await asyncio.wait_for(_pods(request, cluster_id), READ_SECONDS)
    except Exception as exc:  # noqa: BLE001 (any failure is said, never hidden)
        got = exc
    _read_at[cluster_id] = (time.monotonic(), got)
    return got


async def _shared(request: Request, cluster_id: str) -> list[dict] | Exception:
    """One read per cluster for everyone: a fresh answer is reused (a failure only briefly),
    askers in flight share it."""
    hit = _read_at.get(cluster_id)
    ttl = FAILED_SECONDS if hit and isinstance(hit[1], Exception) else SHARE_SECONDS
    if hit and time.monotonic() - hit[0] < ttl:
        return hit[1]
    task = _reading.get(cluster_id)
    if task is None:
        task = _reading[cluster_id] = asyncio.ensure_future(_read(request, cluster_id))
        task.add_done_callback(lambda _: _reading.pop(cluster_id, None))
    return await asyncio.shield(task)  # one asker leaving must not cancel the others' read


@internal.get("/hub/attention")
async def attention(request: Request) -> dict:
    person = identity_of(request)
    seen = scopes(person, "kubernetes")
    clusters = [c for c in await request.app.state.registry.list() if seen.sees_cluster(c.id)]

    answers = await asyncio.gather(*(_shared(request, c.id) for c in clusters))
    items: list[dict] = []
    partial: list[dict] = []
    pods: list[dict] = []
    for cluster, got in zip(clusters, answers, strict=True):
        name = cluster.name[:80]
        if isinstance(got, Exception):
            gone = False
            if isinstance(got, TimeoutError):
                why = "Took too long to answer, its pods were not checked."
            elif isinstance(got, ApiException):
                why = "Its pods could not be listed."
            elif not isinstance(got, ClusterUnavailable | ClientError | OSError):
                why = "Its pods could not be read."
            else:
                why, gone = "Not reachable, its pods were not read.", True
            partial.append({"name": name, "why": why})
            # an unread cluster is a row of its own: silence here would look like healthy pods
            title = "is not reachable" if gone else "pods were not checked"
            items.append(
                {
                    "id": f"cluster:{cluster.id}",
                    "severity": "critical" if gone else "warning",
                    "label": "Cluster",
                    "title": f"{cluster.name}{' ' if gone else ': '}{title}"[:200],
                    "detail": "Its pods were not checked." if gone else why,
                    "link": "#/kubernetes"
                    if gone
                    else f"#kind=pods?cluster={quote(cluster.id, safe='')}",
                    "at": None,
                }
            )
            continue
        if getattr(got, "capped", False):
            partial.append({"name": name, "why": f"Only the first {PAGE * PAGES} pods were read."})
        for pod in got:
            ns, pod_name, reason = pod["namespace"], pod["name"], pod["reason"]
            if (
                pod["klass"] != "bad"
                or not pod_name
                or not sees_row(person, cluster.id, "pods", {"namespace": ns})
            ):
                continue
            critical = reason == "CrashLoopBackOff" or pod["failed"]
            pods.append(
                {
                    "id": f"pod:{cluster.id}/{ns}/{pod_name}"[:200],
                    "severity": "critical" if critical else "warning",
                    "label": "Pod",
                    "title": f"{pod_name} is {reason}"[:200],
                    "detail": f"{ns} on {cluster.name}"[:300],
                    "link": f"#kind=pods?cluster={quote(cluster.id, safe='')}"
                    f"&namespace={quote(ns, safe='')}&name={quote(pod_name, safe='')}",
                    "at": None,
                }
            )
    items += sorted(pods, key=lambda i: (RANK[i["severity"]], i["title"]))
    items.sort(key=lambda i: RANK[i["severity"]])
    if len(items) > MOST:
        partial.append(
            {"name": "Kubernetes", "why": f"Only the first {MOST} of {len(items)} are shown."}
        )
    return {"items": items[:MOST], "partial": partial[:20]}


# The kind keys the console lists by, for the workload kinds other apps name.
KIND_KEYS = {
    "Pod": "pods",
    "Node": "nodes",
    "Deployment": "deployments.apps",
    "StatefulSet": "statefulsets.apps",
    "DaemonSet": "daemonsets.apps",
    "ReplicaSet": "replicasets.apps",
    "Job": "jobs.batch",
    "CronJob": "cronjobs.batch",
}


@internal.get("/hub/related")
async def related(request: Request) -> dict:
    """Where the object lives in Kubernetes: one link, for an object the person may see. The link
    filters the kind's list to it; a gone object shows an empty list, not a stale row."""
    person = identity_of(request)
    seen = scopes(person, "kubernetes")
    q = request.query_params
    cluster_id, namespace = q.get("cluster", ""), q.get("namespace")
    kind = q.get("kind")
    if not seen.sees_cluster(cluster_id) or (
        namespace and not seen.sees_namespace(cluster_id, namespace)
    ):
        return {"items": [], "partial": []}
    cluster = next((c for c in await request.app.state.registry.list() if c.id == cluster_id), None)
    if cluster is None:
        return {"items": [], "partial": []}
    base = f"cluster={quote(cluster_id, safe='')}"
    if kind == "cluster":
        title, link = f"{cluster.name} in Kubernetes", f"#kind=pods?{base}"
    elif kind == "namespace":
        title = f"Namespace {namespace} in Kubernetes"
        link = f"#kind=namespaces?{base}&name={quote(namespace or '', safe='')}"
    elif kind == "workload" and q.get("workload_kind") in KIND_KEYS:
        name = q.get("name", "")
        title = f"{q['workload_kind']} {name} in Kubernetes"
        link = f"#kind={KIND_KEYS[q['workload_kind']]}?{base}&name={quote(name, safe='')}"
        if namespace:
            link += f"&namespace={quote(namespace, safe='')}"
    else:
        return {"items": [], "partial": []}
    item = {
        "id": f"k8s:{kind}:{cluster_id}/{namespace or ''}/{q.get('name', '')}"[:200],
        "title": title[:200],
        "detail": f"On {cluster.name}"[:300],
        "link": link[:500],
        "severity": None,
        "group": "Kubernetes",
    }
    return {"items": [item], "partial": []}


@internal.get("/hub/search")
async def search(request: Request, q: str = Query(max_length=100)) -> dict:
    """Palette: the clusters the person may see whose name matches, and their pods by name (the 30 s shared read, at most READ_SECONDS wait)."""
    q = q.strip().lower()
    if not q:
        return {"items": [], "partial": []}
    seen = scopes(identity_of(request), "kubernetes")
    clusters = [c for c in await request.app.state.registry.list() if seen.sees_cluster(c.id)]
    items = [
        {
            "id": f"cluster:{c.id}"[:200],
            "title": c.name[:200],
            "detail": " ".join(filter(None, (c.provider.upper(), c.region)))[:300],
            "link": f"#kind=pods?cluster={quote(c.id, safe='')}",
            "group": "Clusters",
        }
        for c in clusters
        if q in c.name.lower()
    ]
    # shortcut: pods only, from the 30 s shared read; add the other kinds when people ask.
    partial: list[dict] = []
    found: list[dict] = []
    person = identity_of(request)
    answers = await asyncio.gather(*(_shared(request, c.id) for c in clusters))
    for cluster, got in zip(clusters, answers, strict=True):
        if isinstance(got, Exception):
            partial.append({"name": cluster.name[:80], "why": "Its pods were not read."})
            continue
        for pod in got:
            ns, pod_name = pod["namespace"], pod["name"]
            if q not in pod_name.lower() or not sees_row(
                person, cluster.id, "pods", {"namespace": ns}
            ):
                continue
            found.append(
                {
                    "id": f"pod:{cluster.id}/{ns}/{pod_name}"[:200],
                    "title": pod_name[:200],
                    "detail": f"Pod, {ns} on {cluster.name}"[:300],
                    "link": f"#kind=pods?cluster={quote(cluster.id, safe='')}"
                    f"&namespace={quote(ns, safe='')}&name={quote(pod_name, safe='')}",
                    "group": "Resources",
                }
            )
    found.sort(key=lambda i: (len(i["title"]), i["title"]))
    return {"items": items[:12] + found[:RESOURCES], "partial": partial[:20]}
