"""What the hub reads from Kubernetes for one person's attention list (hub relay, read only, not
audited): clusters that cannot be reached and failing pods the person may see. Nothing is held
between visits (a pod watch lives only while a browser watches), so each cluster is read now,
all at once, each with its own short limit; one that cannot answer is named in `partial`."""

import asyncio
from urllib.parse import quote

from fastapi import APIRouter, Request
from kubernetes_asyncio.client import CoreV1Api
from kubernetes_asyncio.client.exceptions import ApiException

from omnikrux.actions.authz import sees_row
from omnikrux.kube.http import read_json
from omnikrux.resources.rows import pod_status
from omnikrux.security.identity import identity_of, scopes

internal = APIRouter(prefix="/internal")

READ_SECONDS = 2.5
MOST = 50
RANK = {"critical": 0, "warning": 1}


async def _pods(request: Request, cluster_id: str) -> list[dict]:
    async with request.app.state.connections.api(cluster_id) as api:
        found = await read_json(
            CoreV1Api(api).list_pod_for_all_namespaces(
                _preload_content=False, _request_timeout=READ_SECONDS
            )
        )
    return found.get("items") or []


@internal.get("/hub/attention")
async def attention(request: Request) -> dict:
    person = identity_of(request)
    seen = scopes(person, "kubernetes")
    clusters = [c for c in await request.app.state.registry.list() if seen.sees_cluster(c.id)]

    async def read(cluster):
        try:
            return await asyncio.wait_for(_pods(request, cluster.id), READ_SECONDS)
        except Exception as exc:  # noqa: BLE001 (any failure is said, never hidden)
            return exc

    answers = await asyncio.gather(*(read(c) for c in clusters))
    items: list[dict] = []
    partial: list[dict] = []
    pods: list[dict] = []
    for cluster, got in zip(clusters, answers, strict=True):
        name = cluster.name[:80]
        if isinstance(got, Exception):
            if isinstance(got, TimeoutError):
                partial.append({"name": name, "why": "Took too long to answer."})
            elif isinstance(got, ApiException):
                partial.append({"name": name, "why": "Its pods could not be listed."})
            else:
                partial.append({"name": name, "why": "Not reachable, its pods were not read."})
                items.append(
                    {
                        "id": f"cluster:{cluster.id}",
                        "severity": "critical",
                        "label": "Cluster",
                        "title": f"{cluster.name} is not reachable"[:200],
                        "detail": None,
                        "link": "#/kubernetes",
                        "at": None,
                    }
                )
            continue
        for pod in got:
            meta = pod.get("metadata") or {}
            ns, pod_name = meta.get("namespace") or "", meta.get("name") or ""
            reason, klass = pod_status(pod)
            if klass != "bad" or not pod_name or not sees_row(person, cluster.id, "pods", meta):
                continue
            critical = (
                reason == "CrashLoopBackOff" or (pod.get("status") or {}).get("phase") == "Failed"
            )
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
    return {"items": items[:MOST], "partial": partial[:20]}
