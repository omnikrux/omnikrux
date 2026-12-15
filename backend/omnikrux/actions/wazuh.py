"""The Wazuh changes Security asks the Kubernetes app for (S6): install a Wazuh, add the agent to
every node, add a source's config block. Like `CreateAction` they are not in `ACTIONS`: only
`/internal/wazuh/plan` builds them (the browser can never ask for them), and each applies through
the ordinary `POST /api/actions/{plan_id}/apply` with its audit record and, with compliance mode
on, a second person on every cluster (`Planned.second_person`)."""

import asyncio
import base64

from kubernetes_asyncio.client import ApiClient
from kubernetes_asyncio.client.exceptions import ApiException

from omnikrux.actions.pipeline import (
    ActionError,
    Applied,
    ApplyContext,
    ClusterRef,
    Planned,
    Target,
)
from omnikrux.actions.workloads import RESTARTED_AT, _now
from omnikrux.kube.http import call_json
from omnikrux.kube.pods import REQUEST_TIMEOUT
from omnikrux.kubernetes.wazuh import certs, reads
from omnikrux.kubernetes.wazuh import manifests as m
from omnikrux.resources.kinds import KindSpec
from omnikrux.resources.yaml_out import mask_secret

ALREADY = "A Wazuh is already installed in namespace {namespace}. Link it instead."
AGENTS_THERE = "The Wazuh agent already runs on every node of this cluster (namespace {namespace})."
NO_PASSWORD = "Give the enrollment password of the Wazuh the agents join."
NOT_INSTALLED = "No Wazuh OmniKrux installed is in namespace {namespace}."
NOT_OURS = "{kind} {where} already exists and isn't OmniKrux's."
OTHER_PASSWORD = "The install that stopped halfway in {namespace} has another enrollment password."
CHANGED = "The manager's config changed since this review. Review it again."
LOAD_BALANCER = "A LoadBalancer may bill in your cloud."
CLUSTER_IP = "Agents outside this cluster can't reach a ClusterIP Service."

_PLURALS = {
    "Namespace": "namespaces",
    "Secret": "secrets",
    "ConfigMap": "configmaps",
    "Service": "services",
    "StatefulSet": "statefulsets",
    "DaemonSet": "daemonsets",
    "ServiceAccount": "serviceaccounts",
}


def _path(obj: dict) -> str:
    plural = _PLURALS[obj["kind"]]
    base = "/api/v1" if obj["apiVersion"] == "v1" else f"/apis/{obj['apiVersion']}"
    namespace = obj["metadata"].get("namespace")
    return f"{base}/namespaces/{namespace}/{plural}" if namespace else f"{base}/{plural}"


async def _get(api: ApiClient, path: str) -> dict | None:
    try:
        return await call_json(api, "GET", path, timeout=REQUEST_TIMEOUT)
    except ApiException as exc:
        if exc.status == 404:
            return None
        raise


def _shown(objects: list[dict]) -> dict:
    """The objects as the review and the audit show them: every Secret value masked."""
    items = [mask_secret(o) if o["kind"] == "Secret" else o for o in objects]
    return {"apiVersion": "v1", "kind": "List", "items": items}


async def _create(api: ApiClient, objects: list[dict]) -> int:
    made = 0
    for obj in objects:
        try:
            await call_json(api, "POST", _path(obj), timeout=REQUEST_TIMEOUT, body=obj)
            made += 1
        except ApiException as exc:
            if exc.status == 409 and obj["kind"] == "Namespace":
                continue  # a namespace that came meanwhile is fine; the rest is checked by name
            if exc.status == 409:
                where = f"{obj['metadata'].get('namespace')}/{obj['metadata']['name']}"
                raise ActionError(409, f"{obj['kind']} {where} already exists.") from None
            raise
    return made


def _ours(live: dict) -> bool:
    return m.LABELS.items() <= (live["metadata"].get("labels") or {}).items()


def _ns(namespace: str) -> str:
    return f"/api/v1/namespaces/{namespace}"


async def _installed(api: ApiClient) -> dict | None:
    try:
        return await reads.find_install(api)
    except reads.WazuhUnreachable as exc:  # two installs: the person removes one first
        raise ActionError(409, exc.message) from None


async def _missing(api: ApiClient, every: list[dict], namespace: str) -> list[dict]:
    """The objects not there yet: an install that stopped halfway keeps what it made, and
    never takes over an object someone else made (a namespace stays as it is)."""
    objects = []
    for obj in every:
        live = await _get(api, f"{_path(obj)}/{obj['metadata']['name']}")
        if live is None:
            objects.append(obj)
        elif obj["kind"] != "Namespace" and not _ours(live):
            where = f"{namespace}/{obj['metadata']['name']}"
            raise ActionError(409, NOT_OURS.format(kind=obj["kind"], where=where))
    return objects


def _password(secret: dict | None) -> str | None:
    data = (secret or {}).get("data") or {}
    return (
        base64.b64decode(data["enrollment-password"]).decode()
        if data.get("enrollment-password")
        else None
    )


class InstallAction:
    kinds = None

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        namespace, service_type = target.name, params["service_type"]
        if installed := await _installed(api):  # one Wazuh per cluster: reads find it
            raise ActionError(409, ALREADY.format(namespace=installed["metadata"]["namespace"]))
        logins = certs.make_logins()
        if params.get("enrollment_password"):  # Security's stored one, for the agents it installs
            logins["enrollment-password"] = params["enrollment_password"]
        # An install that stopped halfway keeps what it made: its passwords stay those in use.
        kept = await _get(api, f"{_ns(namespace)}/secrets/{m.LOGINS}")
        if kept and _ours(kept):
            old = {k: base64.b64decode(v).decode() for k, v in (kept.get("data") or {}).items()}
            if params.get("enrollment_password") not in (None, old.get("enrollment-password")):
                raise ActionError(409, OTHER_PASSWORD.format(namespace=namespace))
            logins = old
        every = m.install_objects(
            namespace,
            service_type,
            params["agents_on_nodes"],
            params["agent_group"],
            await asyncio.to_thread(certs.make_certs, namespace),  # RSA keys: off the loop
            logins,
        )
        objects = await _missing(api, every, namespace)
        summary = [
            (
                f"Install Wazuh {m.VERSION} in namespace {namespace}: one indexer"
                f" ({m.INDEXER_GIB} GiB volume) and one manager ({m.MANAGER_GIB} GiB volume)."
            ),
            "Make its own certificates and passwords, kept only in this cluster's Secrets.",
            f"Agents reach the manager through a {service_type} Service on ports 1514 and 1515.",
        ]
        if params["agents_on_nodes"]:
            summary.append("Add the Wazuh agent to every node of this cluster.")
        if len(every) - len(objects) > 1:  # more than a namespace that was there
            summary.append(
                f"Keep {len(every) - len(objects)} objects an install that stopped made."
            )
        live_ns = await _get(api, _ns(namespace))
        if live_ns is not None and not _ours(live_ns):
            summary.append(f"Label namespace {namespace} as OmniKrux's Wazuh.")
        warnings = {"LoadBalancer": [LOAD_BALANCER], "ClusterIP": [CLUSTER_IP]}
        return Planned(
            title=f"Install Wazuh in {namespace}",
            summary=summary,
            warnings=warnings.get(service_type, []),
            after=_shown(objects),
            second_person=True,
            apply_label="Install",
            state={"objects": objects},
        )

    async def apply(
        self, ctx: ApplyContext, target: Target, spec: KindSpec, planned: Planned
    ) -> Applied:
        # A second person may approve a day later: another install may have come meanwhile.
        if (installed := await _installed(ctx.api)) and installed["metadata"][
            "namespace"
        ] != target.name:
            raise ActionError(409, ALREADY.format(namespace=installed["metadata"]["namespace"]))
        made = await _create(ctx.api, planned.state["objects"])
        # The label marks where the install is (reads.find_install); it needs the whole cluster.
        await call_json(ctx.api, "PATCH", _ns(target.name), timeout=REQUEST_TIMEOUT,
                        body={"metadata": {"labels": m.LABELS}},
                        content_type="application/merge-patch+json")  # fmt: skip
        return Applied(f"Created {made} objects of Wazuh in {target.name}; it starts in minutes.")


class AgentsAction:
    kinds = None

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        namespace = target.namespace
        daemonset = f"/apis/apps/v1/namespaces/{namespace}/daemonsets/{m.AGENT}"
        if await _get(api, daemonset) is not None:
            raise ActionError(409, AGENTS_THERE.format(namespace=namespace))
        password = params.get("enrollment_password")
        if not password:  # an install of ours in this cluster: its own password
            password = _password(await _get(api, f"{_ns(namespace)}/secrets/{m.LOGINS}"))
            if password is None:
                raise ActionError(422, NO_PASSWORD)
        # An agent install that stopped halfway keeps its Secret: only with that same password.
        kept = await _get(api, f"{_ns(namespace)}/secrets/{m.AGENT}")
        if kept and _ours(kept) and _password(kept) != password:
            raise ActionError(409, OTHER_PASSWORD.format(namespace=namespace))
        namespace_obj = {"apiVersion": "v1", "kind": "Namespace", "metadata": {
            "name": namespace, "labels": m.LABELS}}  # fmt: skip
        every = [namespace_obj] + m.agent_objects(
            namespace, params["manager_address"], params["agent_group"], password
        )
        objects = await _missing(api, every, namespace)
        return Planned(
            title="Add the Wazuh agent to every node",
            summary=[
                (
                    f"Run the Wazuh agent {m.VERSION} on every node of this cluster, in"
                    f" namespace {namespace}, named after its node."
                ),
                (
                    f"It joins the Wazuh at {params['manager_address']} in group"
                    f" {params['agent_group']}, and reads the node's /var/log only."
                ),
            ],
            after=_shown(objects),
            second_person=True,
            apply_label="Add agent",
            state={"objects": objects},
        )

    async def apply(
        self, ctx: ApplyContext, target: Target, spec: KindSpec, planned: Planned
    ) -> Applied:
        await _create(ctx.api, planned.state["objects"])
        return Applied("The Wazuh agent starts on every node.")


class ConfigAction:
    """A source's block in the manager's config and its secret files, then a manager restart."""

    kinds = None

    async def plan(
        self, api: ApiClient, spec: KindSpec, target: Target, params: dict, *, cluster: ClusterRef
    ) -> Planned:
        namespace, source_id = target.namespace, params["source_id"]
        live = await _get(api, f"{_ns(namespace)}/configmaps/{m.MANAGER_CONFIG}")
        manager = f"/apis/apps/v1/namespaces/{namespace}/statefulsets/{m.MANAGER}"
        conf = ((live or {}).get("data") or {}).get("ossec.conf")
        if conf is None or await _get(api, manager) is None:
            raise ActionError(404, NOT_INSTALLED.format(namespace=namespace))
        try:
            new = m.with_block(conf, source_id, params["block"])
        except ValueError as exc:
            raise ActionError(422, f"Can't add the block: {exc}.") from None
        after = {**live, "data": {**live["data"], "ossec.conf": new}}
        files = dict(params["secret_files"])  # by the names Security gives, as they are
        summary = [f"Add the config block of {source_id} to the Wazuh manager in {namespace}."]
        if files:
            summary.append(
                f"Keep {len(files)} secret files in Secret {m.SOURCES}, under {m.SOURCES_DIR}: "
                + ", ".join(sorted(files))
                + "."
            )
        summary.append("Restart the manager to read it (about a minute).")
        return Planned(
            title=f"Add {source_id} to Wazuh",
            summary=summary,
            before=live,
            after=after,
            second_person=True,
            apply_label="Add to Wazuh",
            state={"body": after, "files": files, "source_id": source_id},
        )

    async def apply(
        self, ctx: ApplyContext, target: Target, spec: KindSpec, planned: Planned
    ) -> Applied:
        namespace, files = target.namespace, planned.state["files"]
        try:  # the reviewed resourceVersion is the precondition
            await call_json(
                ctx.api,
                "PUT",
                f"{_ns(namespace)}/configmaps/{m.MANAGER_CONFIG}",
                timeout=REQUEST_TIMEOUT,
                body=planned.state["body"],
            )
        except ApiException as exc:
            if exc.status == 409:
                raise ActionError(409, CHANGED) from None
            raise
        if files:
            data = {k: base64.b64encode(v.encode()).decode() for k, v in files.items()}
            path = f"{_ns(namespace)}/secrets/{m.SOURCES}"
            if await _get(ctx.api, path) is None:
                await _create(ctx.api, [m.secret(m.SOURCES, namespace, {})])
            await call_json(
                ctx.api,
                "PATCH",
                path,
                timeout=REQUEST_TIMEOUT,
                body={"data": data},
                content_type="application/merge-patch+json",
            )
        await call_json(
            ctx.api,
            "PATCH",
            f"/apis/apps/v1/namespaces/{namespace}/statefulsets/{m.MANAGER}",
            timeout=REQUEST_TIMEOUT,
            body={"spec": {"template": {"metadata": {"annotations": {RESTARTED_AT: _now()}}}}},
            content_type="application/merge-patch+json",
        )
        source_id = planned.state["source_id"]
        return Applied(f"Added {source_id} to Wazuh; the manager restarts (about a minute).")
