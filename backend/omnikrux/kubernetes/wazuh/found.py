"""A Wazuh that was already running on a cluster (X159): found by its Services, and its logins read
from the Secrets its pods name. Nothing here changes the cluster. `find` answers names only;
`read_logins` is the one place a Secret value leaves, for the administrator who asked for the link."""

import asyncio
import base64

from kubernetes_asyncio.client import ApiClient

from omnikrux.kubernetes.wazuh import manifests as m
from omnikrux.kubernetes.wazuh.reads import WazuhUnreachable, _get, _items, _pod_of
from omnikrux.resources.kinds import object_name_problem

# What the official manifests, the OmniKrux install and the common charts agree on: the manager's
# API on 55000 and the indexer's on 9200, in Services that say wazuh or indexer.
MANAGER_PORT, INDEXER_PORT = 55000, 9200
ENV_NAMES = {  # a pod's own names for its logins, as the official manifests give them
    "API_USERNAME": "api_user",
    "API_PASSWORD": "api",
    "INDEXER_USERNAME": "indexer_user",
    "INDEXER_PASSWORD": "indexer",
}
OMNIKRUX_LAYOUT = {  # the install that OmniKrux's own manifests make, whoever applied it
    "api": (m.LOGINS, "api-password"),
    "indexer": (m.LOGINS, "indexer-password"),
}
CA_KEY = "root-ca.pem"
CA_SECRETS = (m.CERTS, "indexer-certs")


def _says_wazuh(svc: dict, word: str) -> bool:
    meta = svc.get("metadata") or {}
    text = " ".join([meta.get("name", ""), *map(str, (meta.get("labels") or {}).values())]).lower()
    return word in text


def _ports(svc: dict) -> set[int]:
    return {p.get("port") for p in (svc.get("spec") or {}).get("ports") or []}


async def _all_services(api: ApiClient) -> list[dict]:
    services, token = [], None
    while True:  # every page; the caller's time limit ends a cluster that has too many
        query = [("limit", "500")] + ([("continue", token)] if token else [])
        got = await _get(api, "/api/v1/services", query=query)
        services += _items(got)
        token = ((got or {}).get("metadata") or {}).get("continue")
        if not token:
            return services


async def find(api: ApiClient) -> list[dict]:
    """Namespaces with a manager Service and an indexer Service that OmniKrux did not install."""
    services = await _all_services(api)
    by_ns: dict[str, dict[str, list[str]]] = {}
    for svc in services:
        meta = svc["metadata"]
        if (meta.get("labels") or {}).get("app.kubernetes.io/managed-by") == "omnikrux":
            continue  # the install OmniKrux made is read as installed
        part = by_ns.setdefault(meta["namespace"], {"manager": [], "indexer": []})
        if MANAGER_PORT in _ports(svc) and _says_wazuh(svc, "wazuh"):
            part["manager"].append(meta["name"])
        if INDEXER_PORT in _ports(svc) and (
            _says_wazuh(svc, "wazuh") or _says_wazuh(svc, "indexer")
        ):
            part["indexer"].append(meta["name"])
    return [
        {"namespace": ns, "manager_service": min(p["manager"], key=len),
         "indexer_service": min(p["indexer"], key=len)}
        for ns, p in sorted(by_ns.items())
        if p["manager"] and p["indexer"]
    ]  # fmt: skip


def _safe(name: object, namespace: str) -> bool:
    """A Secret name from a pod is data: it goes into a URL only when it is a plain object name."""
    return isinstance(name, str) and object_name_problem(name, namespace) is None


def _value(secret: dict | None, key: str) -> str | None:
    raw = ((secret or {}).get("data") or {}).get(key)
    try:
        return base64.b64decode(raw).decode() if raw else None
    except ValueError:
        return None


async def read_logins(api: ApiClient, namespace: str, manager_service: str) -> dict:
    """The logins and the CA of the Wazuh behind `manager_service`: from the Secrets its pod names
    in its environment, else from the layout OmniKrux's own manifests use. `read` names the
    Secrets that were read (never a value); `missing` says in words what could not be found."""
    try:
        pod = await _get(
            api,
            f"/api/v1/namespaces/{namespace}/pods/{await _pod_of(api, namespace, manager_service)}",
        )
    except WazuhUnreachable:
        pod = None
    spec = (pod or {}).get("spec") or {}
    wanted: dict[str, tuple[str, str]] = {}  # login part -> (Secret, key)
    for env in (e for c in spec.get("containers") or [] for e in c.get("env") or []):
        ref = ((env.get("valueFrom") or {}).get("secretKeyRef")) or {}
        if env.get("name") in ENV_NAMES and _safe(ref.get("name"), namespace) and ref.get("key"):
            wanted[ENV_NAMES[env["name"]]] = (ref["name"], ref["key"])
    if not {"api", "indexer"} <= wanted.keys():
        wanted = {**OMNIKRUX_LAYOUT, **wanted}
    mounted = [
        (v.get("secret") or {}).get("secretName") for v in spec.get("volumes") or []
    ]  # the CA lives in a Secret the pod mounts, or in one of the usual names
    ca_names = [n for n in (*mounted, *CA_SECRETS) if _safe(n, namespace)]
    names = list(dict.fromkeys([s for s, _ in wanted.values()] + ca_names))
    secrets = dict(
        zip(
            names,
            await asyncio.gather(
                *(_get(api, f"/api/v1/namespaces/{namespace}/secrets/{n}") for n in names)
            ),
            strict=True,
        )
    )
    logins = {
        part: v for part, (s, k) in wanted.items() if (v := _value(secrets.get(s), k)) is not None
    }
    ca = next((v for n in ca_names if (v := _value(secrets.get(n), CA_KEY))), None)
    used = {n for n, got in secrets.items() if got is not None}  # every Secret that answered
    # the user names have a plain default when no Secret holds them
    logins.setdefault("api_user", m.API_USER)
    logins.setdefault("indexer_user", m.INDEXER_USER)
    labels = {"api": "the manager password", "indexer": "the indexer password"}
    missing = [t for p, t in labels.items() if p not in logins]
    if ca is None:
        missing.append("the certificate")
    return {"logins": logins, "ca_pem": ca, "read": sorted(used), "missing": missing}
