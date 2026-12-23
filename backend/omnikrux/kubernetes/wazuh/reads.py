"""What the Kubernetes app reads for Security's SIEM (S6): the needs check before an install, the
state of a Wazuh OmniKrux installed, and that Wazuh's agents and alerts.

The Wazuh is read through the cluster with the Kubernetes app's own credentials: a port forward
to its pods (the API server's service proxy drops the Authorization header both Wazuh parts need),
bridged by a loopback listener that lives for one read. TLS is checked against the install's own
CA; logins come from its Secrets and are never answered."""

import asyncio
import base64
import contextlib
import json
import logging
import re
import ssl
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import aiohttp
from kubernetes_asyncio.client import ApiClient
from kubernetes_asyncio.client.exceptions import ApiException

from omnikrux.kube.http import call_json
from omnikrux.kube.pods import REQUEST_TIMEOUT
from omnikrux.kubernetes.wazuh import manifests as m
from omnikrux.portforward.channel import ForwardError, PortForwardChannel
from omnikrux.resources.quantity import parse_bytes, parse_cpu_m

log = logging.getLogger(__name__)

GIB = 2**30
MIN_VERSION = (1, 27)
INDEXER_NEEDS = (4 * GIB, 2000)  # bytes, millicores
MANAGER_NEEDS = (1 * GIB, 1000)
DEFAULT_CLASS = (
    "storageclass.kubernetes.io/is-default-class",
    "storageclass.beta.kubernetes.io/is-default-class",
)
READ_SECONDS = 7  # all of one opened Wazuh, under the hub relay's 8 s
MAX_ANSWER = 5 * 1024 * 1024
ALERT_FIELDS = [  # never full_log or data: they can hold user names and secrets
    "id",
    "timestamp",
    "rule.level",
    "rule.id",
    "rule.description",
    "agent.id",
    "agent.name",
    "agent.ip",
    "location",
]
SOURCE_TAGS = ("azure", "ms-graph", "office365", "gcp", "github")  # plus aws.<data.aws.source>


class WazuhUnreachable(Exception):
    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


async def _get(api: ApiClient, path: str, query=()) -> dict | None:
    try:
        return await call_json(api, "GET", path, timeout=REQUEST_TIMEOUT, query=query)
    except ApiException as exc:
        if exc.status == 404:
            return None
        raise


def _items(answer: dict | None) -> list[dict]:
    items = (answer or {}).get("items")
    return [i for i in items if isinstance(i, dict)] if isinstance(items, list) else []


def _version(git: str) -> tuple[int, int] | None:
    found = re.match(r"v?(\d+)\.(\d+)", git or "")
    return (int(found[1]), int(found[2])) if found else None


def _gib(n: int) -> str:
    return f"{n / GIB:.1f} GiB"


def _cpu(n: int) -> str:
    return f"{n / 1000:g} CPU"


def _requests(pod: dict) -> tuple[int, int]:
    memory = cpu = 0
    for container in (pod.get("spec") or {}).get("containers") or []:
        asked = (container.get("resources") or {}).get("requests") or {}
        with contextlib.suppress(ValueError):
            memory += parse_bytes(asked["memory"]) if "memory" in asked else 0
        with contextlib.suppress(ValueError):
            cpu += parse_cpu_m(asked["cpu"]) if "cpu" in asked else 0
    return memory, cpu


def _schedulable(node: dict) -> bool:
    spec = node.get("spec") or {}
    if spec.get("unschedulable"):
        return False
    if any(t.get("effect") in ("NoSchedule", "NoExecute") for t in spec.get("taints") or []):
        return False
    conditions = (node.get("status") or {}).get("conditions") or []
    return any(c.get("type") == "Ready" and c.get("status") == "True" for c in conditions)


async def free_per_node(api: ApiClient) -> dict[str, tuple[int, int]]:
    """Memory and millicores allocatable and not requested, per node new pods can land on."""
    nodes, pods = await asyncio.gather(
        _get(api, "/api/v1/nodes"),
        _get(
            api,
            "/api/v1/pods",
            query=[("fieldSelector", "status.phase!=Succeeded,status.phase!=Failed")],
        ),
    )
    free: dict[str, list[int]] = {}
    for node in _items(nodes):
        if not _schedulable(node):
            continue
        allocatable = (node.get("status") or {}).get("allocatable") or {}
        try:
            mem, cpu = parse_bytes(allocatable["memory"]), parse_cpu_m(allocatable["cpu"])
        except (KeyError, ValueError):
            continue
        free[node["metadata"]["name"]] = [mem, cpu]
    for pod in _items(pods):
        name = (pod.get("spec") or {}).get("nodeName")
        if name in free:
            mem, cpu = _requests(pod)
            free[name][0] -= mem
            free[name][1] -= cpu
    return {name: (mem, cpu) for name, (mem, cpu) in free.items()}


def _place(free: dict[str, tuple[int, int]]) -> tuple[str | None, bool]:
    """The node the indexer fits best on, and whether the manager then fits on some node."""
    fits = [
        n for n, (mem, cpu) in free.items() if mem >= INDEXER_NEEDS[0] and cpu >= INDEXER_NEEDS[1]
    ]
    if not fits:
        return None, False
    best = max(fits, key=lambda n: free[n])
    left = dict(free)
    left[best] = (free[best][0] - INDEXER_NEEDS[0], free[best][1] - INDEXER_NEEDS[1])
    manager = any(mem >= MANAGER_NEEDS[0] and cpu >= MANAGER_NEEDS[1] for mem, cpu in left.values())
    return best, manager


async def find_install(api: ApiClient) -> dict | None:
    """The manager StatefulSet of a Wazuh OmniKrux installed on this cluster, or None. Only a
    namespace labelled ours counts: labelling one needs the whole cluster, unlike the labels
    on a StatefulSet anyone with Operator in a namespace can set."""
    selector = [("labelSelector", m.INSTALLED_SELECTOR)]
    namespaces, answer = await asyncio.gather(
        _get(api, "/api/v1/namespaces", query=selector),
        _get(api, "/apis/apps/v1/statefulsets", query=selector),
    )
    ours = {n["metadata"]["name"] for n in _items(namespaces)}
    found = [
        s
        for s in _items(answer)
        if s["metadata"].get("name") == m.MANAGER and s["metadata"].get("namespace") in ours
    ]
    if len(found) > 1:
        where = ", ".join(sorted(s["metadata"]["namespace"] for s in found))
        raise WazuhUnreachable(f"Two Wazuh installs are on this cluster ({where}). Remove one.")
    return found[0] if found else None


def _image_version(statefulset: dict) -> str | None:
    containers = ((statefulset.get("spec") or {}).get("template") or {}).get("spec", {})
    for container in containers.get("containers") or []:
        image = container.get("image") or ""
        if "wazuh-manager:" in image:
            return image.rpartition(":")[2]
    return None


async def check(api: ApiClient) -> dict:
    version_answer, classes, free, existing = await asyncio.gather(
        _get(api, "/version"),
        _get(api, "/apis/storage.k8s.io/v1/storageclasses"),
        free_per_node(api),
        find_install(api),
    )
    git = str((version_answer or {}).get("gitVersion") or "")
    version = _version(git)
    defaults = sorted(
        s["metadata"]["name"]
        for s in _items(classes)
        if any(((s["metadata"].get("annotations") or {}).get(k)) == "true" for k in DEFAULT_CLASS)
    )
    storage = defaults[0] if defaults else None
    best, manager_fits = _place(free)
    most = max(free.values(), default=(0, 0))
    needs = [
        {
            "name": "Kubernetes version",
            "need": "1.27 or newer",
            "have": git or "unknown",
            "ok": version is not None and version >= MIN_VERSION,
        },
        {
            "name": "Indexer node",
            "need": f"one node with {_gib(INDEXER_NEEDS[0])} and {_cpu(INDEXER_NEEDS[1])} free",
            "have": (
                f"{best}: {_gib(free[best][0])}, {_cpu(free[best][1])} free"
                if best
                else f"most free on one node: {_gib(max(most[0], 0))}, {_cpu(max(most[1], 0))}"
            ),
            "ok": best is not None,
        },
        {
            "name": "Manager",
            "need": f"{_gib(MANAGER_NEEDS[0])} and {_cpu(MANAGER_NEEDS[1])} free on a node",
            "have": "fits" if manager_fits else "no node has it left beside the indexer",
            "ok": manager_fits,
        },
        {
            "name": "Default StorageClass",
            "need": "one marked default",
            "have": storage or "none",
            "ok": storage is not None,
        },
        {
            "name": "Volumes",
            "need": f"{m.INDEXER_GIB + m.MANAGER_GIB} GiB ({m.INDEXER_GIB} indexer,"
            f" {m.MANAGER_GIB} manager)",
            "have": f"claimed from {storage}" if storage else "no StorageClass to claim from",
            "ok": storage is not None,
        },
    ]
    found = (
        {"namespace": existing["metadata"]["namespace"], "version": _image_version(existing)}
        if existing
        else None
    )
    return {
        "ok": all(n["ok"] for n in needs) and found is None,
        "kubernetes_version": git or None,
        "storage_class": storage,
        "needs": needs,
        "existing": found,
    }


def _ready(statefulset: dict | None) -> bool:
    return bool(statefulset and ((statefulset.get("status") or {}).get("readyReplicas") or 0) >= 1)


def _node_ips(node: dict) -> list[str]:
    addresses = (node.get("status") or {}).get("addresses") or []
    return [a["address"] for a in addresses if a.get("type") in ("InternalIP", "ExternalIP")]


def _agent_address(service: dict | None, nodes: list[dict]) -> str | None:
    """The address agents outside the cluster use, once there is one (a ClusterIP has none)."""
    spec = (service or {}).get("spec") or {}
    if spec.get("type") == "LoadBalancer":
        ingress = ((service.get("status") or {}).get("loadBalancer") or {}).get("ingress") or []
        return next((i.get("ip") or i.get("hostname") for i in ingress if i), None)
    if spec.get("type") == "NodePort":
        ips = [ip for node in nodes for ip in _node_ips(node)]
        return ips[0] if ips else None
    return None


def _agent_ports(service: dict | None) -> dict | None:
    """The ports on that address: a NodePort's are not 1514 and 1515."""
    spec = (service or {}).get("spec") or {}
    if spec.get("type") not in ("LoadBalancer", "NodePort"):
        return None
    key = "nodePort" if spec["type"] == "NodePort" else "port"
    ports = {p.get("name"): p.get(key) for p in spec.get("ports") or []}
    return {"manager": ports.get("agents"), "registration": ports.get("enroll")}


async def state(api: ApiClient) -> dict:
    nodes_answer, manager = await asyncio.gather(_get(api, "/api/v1/nodes"), find_install(api))
    nodes = _items(nodes_answer)
    out = {
        "installed": manager is not None,
        "namespace": None,
        "version": None,
        "manager_ready": False,
        "indexer_ready": False,
        "agent_address": None,
        "agent_ports": None,
        "nodes_total": len(nodes),
        "nodes_with_agent": 0,
        "nodes": [{"name": n["metadata"]["name"], "ips": _node_ips(n)} for n in nodes],
        "sources": [],
    }
    if manager is None:
        return out
    ns = manager["metadata"]["namespace"]
    indexer, service, daemonset, config = await asyncio.gather(
        _get(api, f"/apis/apps/v1/namespaces/{ns}/statefulsets/{m.INDEXER}"),
        _get(api, f"/api/v1/namespaces/{ns}/services/{m.AGENTS_SERVICE}"),
        _get(api, f"/apis/apps/v1/namespaces/{ns}/daemonsets/{m.AGENT}"),
        _get(api, f"/api/v1/namespaces/{ns}/configmaps/{m.MANAGER_CONFIG}"),
    )
    conf = ((config or {}).get("data") or {}).get("ossec.conf") or ""
    out |= {
        "namespace": ns,
        "version": _image_version(manager),
        "manager_ready": _ready(manager),
        "indexer_ready": _ready(indexer),
        "agent_address": _agent_address(service, nodes),
        "agent_ports": _agent_ports(service),
        "nodes_with_agent": ((daemonset or {}).get("status") or {}).get("numberReady") or 0,
        "sources": m.sources_in(conf),
    }
    return out


# --- reading the Wazuh itself -----------------------------------------------------------------


@contextlib.asynccontextmanager
async def _tunnel(connections, cluster_id: str, namespace: str, pod: str, port: int):
    """A loopback port bridged to `pod`'s `port`, one port forward per TCP connection."""
    handlers: set[asyncio.Task] = set()

    async def bridge(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        handlers.add(asyncio.current_task())
        channel = None
        try:
            channel = await PortForwardChannel.open(connections, cluster_id, namespace, pod, port)

            async def up() -> None:
                while data := await reader.read(65536):
                    await channel.write(data)

            async def down() -> None:
                while (data := await channel.read()) is not None:
                    writer.write(data)
                    await writer.drain()

            tasks = [asyncio.create_task(up()), asyncio.create_task(down())]
            try:
                await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
            finally:
                for task in tasks:
                    task.cancel()
                await asyncio.gather(*tasks, return_exceptions=True)
        except (ApiException, KeyError, ForwardError, OSError, aiohttp.ClientError) as exc:
            log.info("wazuh read: the port forward to %s failed: %s", pod, type(exc).__name__)
        finally:
            if channel is not None:
                await channel.close()
            writer.close()
            handlers.discard(asyncio.current_task())

    server = await asyncio.start_server(bridge, "127.0.0.1", 0)
    try:
        yield server.sockets[0].getsockname()[1]
    finally:
        server.close()
        for task in list(handlers):
            task.cancel()
        await asyncio.gather(*handlers, return_exceptions=True)


def _decoded(secret: dict | None, key: str) -> str:
    data = (secret or {}).get("data") or {}
    if key not in data:
        raise WazuhUnreachable(f"The install's Secrets lack {key}.")
    return base64.b64decode(data[key]).decode()


def _basic(user: str, password: str) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"{user}:{password}".encode()).decode()}


class Wazuh:
    """One read of a Wazuh OmniKrux installed: open with `opened`, then ask."""

    def __init__(self, session: aiohttp.ClientSession, manager: int, indexer: int, logins: dict):
        self._session, self._manager, self._indexer, self._logins = (
            session,
            manager,
            indexer,
            logins,
        )
        self._token: str | None = None

    async def _ask(self, method: str, url: str, host: str, **kwargs) -> dict:
        try:
            async with self._session.request(
                method, url, server_hostname=host, allow_redirects=False, **kwargs
            ) as answer:
                try:  # read(n) returns only what has arrived so far
                    await answer.content.readexactly(MAX_ANSWER + 1)
                except asyncio.IncompleteReadError as exc:
                    body = exc.partial
                else:
                    raise WazuhUnreachable(f"The {host} answer is over 5 MB.")
                if answer.status >= 400:
                    raise WazuhUnreachable(f"{host} answered HTTP {answer.status}.")
                return await asyncio.to_thread(_json, body, host)
        except (aiohttp.ClientError, TimeoutError) as exc:
            raise WazuhUnreachable(f"{host} can't be read: {type(exc).__name__}.") from None

    async def manager(self, path: str, query: dict | None = None) -> dict:
        url = f"https://127.0.0.1:{self._manager}"
        if self._token is None:
            auth = _basic(self._logins.get("api_user", m.API_USER), self._logins["api"])
            answer = await self._ask(
                "POST", f"{url}/security/user/authenticate", m.MANAGER, headers=auth
            )
            self._token = ((answer.get("data") or {}).get("token")) or ""
        headers = {"Authorization": f"Bearer {self._token}"}
        return await self._ask("GET", f"{url}{path}", m.MANAGER, params=query, headers=headers)

    async def search(self, index: str, body: dict) -> dict:
        auth = _basic(self._logins.get("indexer_user", m.INDEXER_USER), self._logins["indexer"])
        url = f"https://127.0.0.1:{self._indexer}/{index}/_search"
        query = {"ignore_unavailable": "true", "allow_no_indices": "true"}
        return await self._ask("POST", url, m.INDEXER, json=body, headers=auth, params=query)

    async def bulk(self, lines: str) -> dict:
        url = f"https://127.0.0.1:{self._indexer}/_bulk"
        headers = _basic(self._logins.get("indexer_user", m.INDEXER_USER), self._logins["indexer"])
        headers["Content-Type"] = "application/x-ndjson"
        return await self._ask("POST", url, m.INDEXER, data=lines, headers=headers)


def _json(body: bytes, host: str) -> dict:
    try:
        out = json.loads(body)
    except ValueError:
        raise WazuhUnreachable(f"{host} answered something that isn't JSON.") from None
    return out if isinstance(out, dict) else {}


async def _pod_of(api: ApiClient, namespace: str, service: str) -> str:
    """A running pod behind a Service, by its selector."""
    svc = await _get(api, f"/api/v1/namespaces/{namespace}/services/{service}")
    selector = ((svc or {}).get("spec") or {}).get("selector") or {}
    if not selector:
        raise WazuhUnreachable(f"The Service {service} has no pods behind it.")
    query = [("labelSelector", ",".join(f"{k}={v}" for k, v in selector.items()))]
    pods = _items(await _get(api, f"/api/v1/namespaces/{namespace}/pods", query=query))
    running = [p for p in pods if (p.get("status") or {}).get("phase") == "Running"]
    if not running:
        raise WazuhUnreachable(f"No pod of the Service {service} is running.")
    return running[0]["metadata"]["name"]


@contextlib.asynccontextmanager
async def opened(
    api: ApiClient, connections, cluster_id: str, target: dict | None = None
) -> AsyncIterator[Wazuh]:
    """The Wazuh OmniKrux installed, or, with `target`, one that was already there: its
    namespace, its two Services, its logins and its CA, all given by Security's stored link."""
    if target is None:
        manager = await find_install(api)
        if manager is None:
            raise WazuhUnreachable("No Wazuh OmniKrux installed is on this cluster.")
        ns = manager["metadata"]["namespace"]
        logins, certs = await asyncio.gather(
            _get(api, f"/api/v1/namespaces/{ns}/secrets/{m.LOGINS}"),
            _get(api, f"/api/v1/namespaces/{ns}/secrets/{m.CERTS}"),
        )
        passwords = {
            "api": _decoded(logins, "api-password"),
            "indexer": _decoded(logins, "indexer-password"),
        }
        context = ssl.create_default_context(cadata=_decoded(certs, "root-ca.pem"))
        manager_pod, indexer_pod = f"{m.MANAGER}-0", f"{m.INDEXER}-0"
    else:
        ns, passwords = target["namespace"], target["logins"]
        manager_pod, indexer_pod = await asyncio.gather(
            _pod_of(api, ns, target["manager_service"]), _pod_of(api, ns, target["indexer_service"])
        )
        context = ssl.create_default_context(cadata=target["ca_pem"])
        # a Wazuh that was already there names its certificates its own way: the chain is checked
        context.check_hostname = False
    timeout = aiohttp.ClientTimeout(total=READ_SECONDS)
    try:
        async with (
            asyncio.timeout(READ_SECONDS),
            _tunnel(connections, cluster_id, ns, manager_pod, 55000) as manager_port,
            _tunnel(connections, cluster_id, ns, indexer_pod, 9200) as indexer_port,
            aiohttp.ClientSession(
                timeout=timeout, connector=aiohttp.TCPConnector(ssl=context)
            ) as session,
        ):
            yield Wazuh(session, manager_port, indexer_port, passwords)
    except TimeoutError:
        raise WazuhUnreachable(f"Wazuh didn't answer in {READ_SECONDS} seconds.") from None


async def target_state(wazuh: Wazuh) -> dict:
    """What Security shows of a Wazuh that was already there: its version, read from itself."""
    got = await wazuh.manager("/manager/info")
    items = (got.get("data") or {}).get("affected_items") or [{}]
    version = str(items[0].get("version") or "").lstrip("v")
    return {"installed": True, "version": version or None, "agent_address": None}


async def agents(wazuh: Wazuh, offset: int, limit: int) -> dict:
    answer = await wazuh.manager(
        "/agents",
        {
            "offset": str(offset),
            "limit": str(limit),
            "q": "id!=000",  # the manager itself
            "select": "id,name,ip,status,os.name,os.version,version,group,lastKeepAlive",
        },
    )
    data = answer.get("data") or {}
    items = []
    for a in data.get("affected_items") or []:
        os = a.get("os") or {}
        group = a.get("group")
        items.append(
            {
                "id": a.get("id"),
                "name": a.get("name"),
                "ip": a.get("ip"),
                "status": a.get("status"),
                "os": " ".join(x for x in (os.get("name"), os.get("version")) if x) or None,
                "version": a.get("version"),
                "group": ",".join(group) if isinstance(group, list) else group,
                "last_keep_alive": a.get("lastKeepAlive"),
            }
        )
    return {"total": data.get("total_affected_items", len(items)), "items": items}


async def alerts(
    wazuh: Wazuh, since: datetime, min_level: int, size: int, agent_id: str | None
) -> dict:
    filters: list[dict] = [
        {"range": {"timestamp": {"gte": since.isoformat()}}},
        {"range": {"rule.level": {"gte": min_level}}},
    ]
    if agent_id:
        filters.append({"term": {"agent.id": agent_id}})
    body = {
        "size": size,
        "sort": [{"timestamp": {"order": "desc"}}],
        "_source": ALERT_FIELDS,
        "query": {"bool": {"filter": filters}},
    }
    answer = await wazuh.search("wazuh-alerts-*", body)
    items = []
    for hit in (answer.get("hits") or {}).get("hits") or []:
        src = hit.get("_source") or {}
        rule, agent = src.get("rule") or {}, src.get("agent") or {}
        items.append(
            {
                "id": src.get("id") or hit.get("_id"),
                "timestamp": src.get("timestamp"),
                "level": rule.get("level"),
                "rule_id": rule.get("id"),
                "description": rule.get("description"),
                "agent": {"id": agent.get("id"), "name": agent.get("name"), "ip": agent.get("ip")},
                "location": src.get("location"),
            }
        )
    return {"items": items}


async def source_counts(wazuh: Wazuh, since: datetime) -> dict:
    last = {"last": {"max": {"field": "timestamp"}}}
    aggs = {
        f"s{i}": {"filter": {"exists": {"field": f"data.{tag}"}}, "aggs": last}
        for i, tag in enumerate(SOURCE_TAGS)
    }
    aggs["aws"] = {"terms": {"field": "data.aws.source", "size": 50}, "aggs": last}
    body = {"size": 0, "query": {"range": {"timestamp": {"gte": since.isoformat()}}}, "aggs": aggs}
    found = (await wazuh.search("wazuh-alerts-*", body)).get("aggregations") or {}
    counts = {}
    for i, tag in enumerate(SOURCE_TAGS):
        agg = found.get(f"s{i}") or {}
        if agg.get("doc_count"):
            counts[tag] = {
                "events": agg["doc_count"],
                "last_event": (agg.get("last") or {}).get("value_as_string"),
            }
    for bucket in (found.get("aws") or {}).get("buckets") or []:
        counts[f"aws.{bucket.get('key')}"] = {
            "events": bucket.get("doc_count", 0),
            "last_event": (bucket.get("last") or {}).get("value_as_string"),
        }
    return {"counts": counts}


MONTH = re.compile(r"\d{4}-\d{2}")


async def index(wazuh: Wazuh, events: list[dict]) -> dict:
    """Write Security's events to `omnikrux-events-YYYY.MM` of each event's own month."""
    lines = []
    for event in events:
        at = str(event.get("at") or "")
        month = at[:7] if MONTH.fullmatch(at[:7]) else datetime.now(UTC).strftime("%Y-%m")
        lines.append(
            json.dumps({"index": {"_index": f"omnikrux-events-{month.replace('-', '.')}"}})
        )
        lines.append(json.dumps(event))
    answer = await wazuh.bulk("\n".join(lines) + "\n")
    errors = sum(1 for item in answer.get("items") or [] if (item.get("index") or {}).get("error"))
    return {"written": len(events) - errors, "errors": errors}
