"""The Falco install Security asks the Kubernetes app for (S7). Like the Wazuh actions it is not in
`ACTIONS`: only `/internal/falco/{cluster_id}/plan` builds it, and it applies through the ordinary
`POST /api/actions/{plan_id}/apply`, with a second person on any cluster when compliance mode is on.
"""

from kubernetes_asyncio.client import ApiClient

from omnikrux.actions.pipeline import (
    ActionError,
    Applied,
    ApplyContext,
    ClusterRef,
    Planned,
    Target,
)
from omnikrux.actions.wazuh import _create, _get, _path, _shown
from omnikrux.kube.http import call_json
from omnikrux.kube.pods import REQUEST_TIMEOUT
from omnikrux.kubernetes.falco import manifests as m
from omnikrux.kubernetes.falco import reads
from omnikrux.resources.kinds import KindSpec

SELF_RUN = ("kind", "onprem")
ALREADY = "A Falco is already installed in namespace {namespace}."
MANAGED = "Only a cluster whose API server you run can send Falco its audit log."
NOT_OURS = "{kind} {where} already exists and isn't OmniKrux's."
OTHER_SETTINGS = (
    "The install that stopped halfway in {namespace} used other settings. Plan it again with"
    " the same settings, or delete namespace {namespace} first."
)
OPEN_PORT = (
    f"Port {m.WEBHOOK_PORT} for the audit log opens on every node's address with no login:"
    " anyone who reaches a node can send Falco audit events."
)
FLAGS_LATER = "The API server sends its audit log only once you add two flags OmniKrux shows you."


def _ours(live: dict) -> bool:
    return m.LABELS.items() <= (live["metadata"].get("labels") or {}).items()


async def _installed(api: ApiClient) -> None:
    if found := await reads.find(api):  # one Falco per cluster, ours or not
        raise ActionError(409, ALREADY.format(namespace=found["metadata"]["namespace"]))


class InstallAction:
    kinds = None

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        k8saudit = params["k8saudit"]
        if k8saudit and cluster.provider not in SELF_RUN:
            raise ActionError(422, MANAGED)
        await _installed(api)
        objects = []
        # An install that stopped halfway keeps what it made, if it made it the same way.
        for obj in m.install_objects(k8saudit):
            name = obj["metadata"]["name"]
            live = await _get(api, f"{_path(obj)}/{name}")
            if live is None:
                objects.append(obj)
            elif not _ours(live):  # a namespace someone else made never turns privileged
                where = name if obj["kind"] == "Namespace" else f"{m.NAMESPACE}/{name}"
                raise ActionError(409, NOT_OURS.format(kind=obj["kind"], where=where))
            elif obj["kind"] == "ConfigMap" and live.get("data") != obj["data"]:
                raise ActionError(409, OTHER_SETTINGS.format(namespace=m.NAMESPACE))
        summary = [
            f"Install Falco {m.VERSION} in namespace {m.NAMESPACE}, one pod on every node.",
            "It watches each node's system calls through eBPF; its pods run privileged.",
            f"Let namespace {m.NAMESPACE} run privileged pods.",
        ]
        if k8saudit:
            summary.append(
                f"Also read the Kubernetes API audit log, on port {m.WEBHOOK_PORT} through a"
                f" NodePort Service."
            )
        if kept := len(m.install_objects(k8saudit)) - len(objects):
            summary.append(f"Keep {kept} objects an install that stopped made.")
        return Planned(
            title=f"Install Falco in {m.NAMESPACE}",
            summary=summary,
            warnings=[OPEN_PORT, FLAGS_LATER] if k8saudit else [],
            after=_shown(objects),
            second_person=True,
            apply_label="Install",
            state={"objects": objects},
        )

    async def apply(
        self, ctx: ApplyContext, target: Target, spec: KindSpec, planned: Planned
    ) -> Applied:
        await _installed(ctx.api)  # a second person may approve a day later
        made_later = await _get(ctx.api, f"/api/v1/namespaces/{m.NAMESPACE}")
        if made_later and not _ours(made_later):
            raise ActionError(409, NOT_OURS.format(kind="Namespace", where=m.NAMESPACE))
        objects = planned.state["objects"]
        pods = [o for o in objects if o["kind"] == "DaemonSet"]
        made = await _create(ctx.api, [o for o in objects if o["kind"] != "DaemonSet"])
        await call_json(ctx.api, "PATCH", f"/api/v1/namespaces/{m.NAMESPACE}",
                        timeout=REQUEST_TIMEOUT, body={"metadata": {"labels": m.PRIVILEGED}},
                        content_type="application/merge-patch+json")  # fmt: skip
        made += await _create(ctx.api, pods)  # after the label, or pod security refuses its pods
        return Applied(f"Created {made} objects of Falco in {m.NAMESPACE}; it starts in minutes.")
