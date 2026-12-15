"""What the Kubernetes app reads for Security's detections (S7): the state of the Falco on a
cluster, its alerts from the Falco pods' logs, and the cluster's Kubernetes events.

Alerts and events come in pages after an opaque cursor, `<timestamp>|<id>`: the time and id of
the last item answered, in (time, id) order. A read stops SETTLE before now, so items still on
their way (a log line not yet written, a node's clock a little behind) come on a later page.
An alert's time in the cursor is when its log line was written."""

import asyncio
import hashlib
import json
import re
from contextlib import aclosing
from datetime import UTC, datetime, timedelta

import yaml
from kubernetes_asyncio.client import ApiClient
from kubernetes_asyncio.client.exceptions import ApiException

from omnikrux.kube.http import call_json
from omnikrux.kube.pods import REQUEST_TIMEOUT
from omnikrux.kubernetes.falco import manifests as m
from omnikrux.logs.stream import iter_lines, open_log, split_timestamp, ts_key

MAX_LOG_BYTES = 5 * 1024 * 1024  # all pods of one alerts read together
FIRST_READ = timedelta(hours=24)
STATE_TAIL = 500  # lines of each pod the state looks at for the last alert
TRIM = 500
CMDLINE = 200
SETTLE = timedelta(seconds=10)  # shortcut: node clocks further apart than this lose alerts
EVENT_PAGES = 20  # shortcut: at most 10,000 events a read, page by time when a cluster has more
CURSOR_ID = re.compile(r"[A-Za-z0-9-]{1,64}")
SOURCES = {"syscall": "syscall", "k8s_audit": "k8saudit"}


class BadCursor(ValueError):
    pass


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


def _d(value) -> dict:
    return value if isinstance(value, dict) else {}


def parse_cursor(cursor: str | None) -> tuple[tuple, str, str] | None:
    """(sort key, timestamp, last id) of a cursor, or None for the first read; BadCursor if it
    isn't one this app gave."""
    if cursor is None:
        return None
    ts, sep, last = cursor.partition("|")
    key = ts_key(ts)
    if not sep or key is None or (last and not CURSOR_ID.fullmatch(last)):
        raise BadCursor(cursor)
    return key, ts, last


def _page(rows: list[tuple], after, limit: int) -> tuple[list, str | None]:
    """Rows `(key, ts, id, item)` after the cursor, the first `limit` in (time, id) order, and
    the cursor of the next page. The rows must hold every item up to their last time."""
    if after:
        rows = [r for r in rows if (r[0], r[2]) > (after[0], after[2])]
    rows.sort(key=lambda r: (r[0], r[2]))
    page = rows[:limit]
    if not page:
        return [], None
    return [r[3] for r in page], f"{page[-1][1]}|{page[-1][2]}"


def _settled() -> tuple[tuple, str]:
    moment = datetime.now(UTC) - SETTLE
    return (moment, moment.microsecond * 1000), moment.isoformat().replace("+00:00", "Z")


def _seconds(key: tuple) -> str:
    """A sinceTime: the API server reads whole seconds, so the read starts at or before it."""
    return key[0].strftime("%Y-%m-%dT%H:%M:%SZ")


async def find(api: ApiClient) -> dict | None:
    """The Falco DaemonSet on this cluster, ours or not, in any namespace (the first by
    namespace when there are several)."""
    answer = await _get(api, "/apis/apps/v1/daemonsets", [("labelSelector", m.FOUND_SELECTOR)])
    found = sorted(_items(answer), key=lambda d: d["metadata"].get("namespace") or "")
    return found[0] if found else None


def _version(daemonset: dict) -> str | None:
    for container in (
        _d(_d(daemonset.get("spec")).get("template")).get("spec", {}).get("containers") or []
    ):
        image = str(_d(container).get("image") or "")
        if "/falco:" in image or image.startswith("falco:"):
            return image.rsplit(":", 1)[1]
    return None


async def _pods(api: ApiClient, daemonset: dict) -> list[tuple[str, tuple | None]]:
    """The DaemonSet's pods whose falco container has started, so has a log, each with the key
    of when its previous falco container stopped (None if it never restarted)."""
    namespace = daemonset["metadata"]["namespace"]
    labels = _d(_d(daemonset.get("spec")).get("selector")).get("matchLabels") or {}
    selector = ",".join(f"{k}={v}" for k, v in sorted(labels.items()))
    answer = await _get(api, f"/api/v1/namespaces/{namespace}/pods", [("labelSelector", selector)])
    started = []
    for pod in _items(answer):
        for status in _d(pod.get("status")).get("containerStatuses") or []:
            state = _d(status.get("state"))
            if status.get("name") == "falco" and ("running" in state or "terminated" in state):
                ended = _d(_d(status.get("lastState")).get("terminated")).get("finishedAt")
                started.append((pod["metadata"]["name"], ts_key(ended) if ended else None))
    return sorted(started)


def _alert(line: str) -> dict | None:
    """A Falco JSON alert line as Security gets it, or None for any other line."""
    if not line.startswith("{"):
        return None
    try:
        raw = json.loads(line)
    except ValueError:
        return None
    source = SOURCES.get(raw.get("source")) if isinstance(raw, dict) else None
    key = ts_key(str(raw.get("time") or "")) if source else None
    if key is None:
        return None
    fields = _d(raw.get("output_fields"))

    def text(name: str, size: int = TRIM) -> str | None:
        value = fields.get(name)
        return None if value is None else str(value)[:size]

    # Both nodes of a kind cluster share one kernel, so two Falco pods report the same system
    # call: the id is the event, not the pod. A copy that lands on a later page comes again with
    # the same id, so Security keeps alerts by id (shortcut: copies a millisecond apart get two
    # ids, good enough until a real cluster shows it).
    same = {k: v for k, v in fields.items() if k == "container.id" or not k.startswith(
        ("container.", "k8s.", "evt.time", "evt.hostname"))}  # fmt: skip
    identity = [raw.get("rule"), source, key[0].isoformat(), key[1] // 1_000_000, same]
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True, default=str).encode())
    return {
        "id": digest.hexdigest()[:24],
        "time": raw["time"],
        "rule": str(raw.get("rule") or "")[:TRIM],
        "priority": str(raw.get("priority") or ""),
        "source": source,
        "output": str(raw.get("output") or "")[:TRIM],
        "fields": {
            "k8s_ns": text("k8s.ns.name") or text("ka.target.namespace"),
            "k8s_pod": text("k8s.pod.name"),
            "container": text("container.name"),
            "proc_cmdline": text("proc.cmdline", CMDLINE),
            "user": text("user.name"),
            "ka_user": text("ka.user.name"),
            "ka_verb": text("ka.verb"),
            "ka_resource": text("ka.target.resource"),
            "ka_name": text("ka.target.name"),
        },
    }


async def _read_pod(api, namespace, pod, *, since=None, tail=None, budget=None, after=None,
                    previous=False):  # fmt: skip
    """The pod's alerts as `(log key, log ts, alert)`, and `(key, ts)` of the last time it read
    whole if the byte budget stopped it early. Only lines after the `after` key use the budget,
    so a cut always lands past the cursor."""
    try:
        resp = await open_log(api, namespace, pod, "falco", timestamps=True, since_time=since,
                              tail_lines=tail, previous=previous)  # fmt: skip
    except ApiException as exc:
        if previous and exc.status in (400, 404):  # that container's log is gone already
            return [], None
        raise
    found, used, cut, last = [], 0, None, None
    try:
        async with aclosing(iter_lines(resp.content.iter_any())) as lines:
            async for raw in lines:
                ts, line = split_timestamp(raw)
                key = ts_key(ts) if ts else None
                if key is None:
                    continue
                if budget is not None and used >= budget and key != last[0]:
                    cut = last  # every line up to this time is read
                    break
                if after is None or key > after:
                    used += len(raw) + 1
                if (alert := _alert(line)) is not None:
                    found.append((key, ts, alert))
                last = (key, ts)
    finally:
        resp.close()
    return found, cut


async def state(api: ApiClient, self_run: bool) -> dict:
    daemonset = await find(api)
    audit = {"enabled": False, "receiving": False, "last_event_at": None, "policy_yaml": None,
             "webhook_config_yaml": None, "apiserver_flags": []}  # fmt: skip
    if daemonset is None:
        return {"installed": False, "version": None, "namespace": None, "nodes_total": 0,
                "nodes_running": 0, "last_alert_at": None,
                "self_run": self_run, "k8saudit": audit if self_run else None}  # fmt: skip
    namespace = daemonset["metadata"]["namespace"]
    pods = await _pods(api, daemonset)
    tails = await asyncio.gather(*(_read_pod(api, namespace, p, tail=STATE_TAIL) for p, _ in pods))
    alerts = [a for found, _ in tails for _, _, a in found]

    def last(rows: list[dict]) -> str | None:
        return max(rows, key=lambda a: ts_key(a["time"]))["time"] if rows else None

    status = _d(daemonset.get("status"))
    answer = {
        "installed": True,
        "version": _version(daemonset),
        "namespace": namespace,
        "nodes_total": int(status.get("desiredNumberScheduled") or 0),
        "nodes_running": int(status.get("numberReady") or 0),
        "last_alert_at": last(alerts),
        "self_run": self_run,
        "k8saudit": None,
    }
    if not self_run:
        return answer
    url = await _webhook_url(api, daemonset)
    audits = [a for a in alerts if a["source"] == "k8saudit"]
    audit |= {"enabled": url is not None, "last_event_at": last(audits)}
    audit["receiving"] = audit["last_event_at"] is not None
    if url:
        audit |= {"policy_yaml": m.AUDIT_POLICY, "webhook_config_yaml": m.webhook_config(url),
                  "apiserver_flags": m.APISERVER_FLAGS}  # fmt: skip
    return answer | {"k8saudit": audit}


async def _loads_k8saudit(api: ApiClient, daemonset: dict) -> bool:
    namespace = daemonset["metadata"]["namespace"]
    pod = _d(_d(_d(daemonset.get("spec")).get("template")).get("spec"))
    for volume in pod.get("volumes") or []:
        name = _d(_d(volume).get("configMap")).get("name")
        config = (
            await _get(api, f"/api/v1/namespaces/{namespace}/configmaps/{name}") if name else None
        )
        text = _d(_d(config).get("data")).get("falco.yaml")
        if text:
            try:
                loaded = _d(yaml.safe_load(text)).get("load_plugins") or []
            except yaml.YAMLError:
                return False
            return "k8saudit" in loaded
    return False


async def _webhook_url(api: ApiClient, daemonset: dict) -> str | None:
    """Where the API server sends audit events: a node's address and the NodePort of the
    Service in front of Falco's k8saudit port, when Falco loads that plugin."""
    namespace = daemonset["metadata"]["namespace"]
    services, nodes = await asyncio.gather(
        _get(api, f"/api/v1/namespaces/{namespace}/services"), _get(api, "/api/v1/nodes")
    )
    ports = [
        p.get("nodePort")
        for s in _items(services)
        for p in _d(s.get("spec")).get("ports") or []
        if _d(p).get("targetPort") == m.WEBHOOK_PORT and p.get("nodePort")
    ]
    # The API server runs on a control plane node: its own address is reachable from it.
    ordered = sorted(
        _items(nodes),
        key=lambda n: (
            "node-role.kubernetes.io/control-plane" not in (n["metadata"].get("labels") or {})
        ),
    )
    addresses = [
        a.get("address")
        for n in ordered
        for a in _d(n.get("status")).get("addresses") or []
        if _d(a).get("type") == "InternalIP" and a.get("address")
    ]
    if not ports or not addresses or not await _loads_k8saudit(api, daemonset):
        return None
    host = f"[{addresses[0]}]" if ":" in addresses[0] else addresses[0]
    return f"http://{host}:{ports[0]}{m.WEBHOOK_PATH}"


async def alerts(api: ApiClient, after: str | None, limit: int) -> dict | None:
    """The next alerts of every Falco pod, or None when no Falco is on the cluster. A pod that
    can't be read fails the whole read, so the cursor never skips its alerts."""
    cursor = parse_cursor(after)
    daemonset = await find(api)
    if daemonset is None:
        return None
    namespace = daemonset["metadata"]["namespace"]
    pods = await _pods(api, daemonset)
    start = cursor[0] if cursor else (datetime.now(UTC) - FIRST_READ, 0)
    # shortcut: a log file the kubelet rotated between two reads is lost, poll more often then
    logs = [(p, False) for p, _ in pods] + [
        (p, True) for p, ended in pods if ended and ended > start
    ]
    budget = MAX_LOG_BYTES // max(len(logs), 1)
    reads = await asyncio.gather(*(
        _read_pod(api, namespace, p, since=_seconds(start), budget=budget,
                  after=cursor and cursor[0], previous=previous)
        for p, previous in logs
    ))  # fmt: skip
    cut = min([c for _, c in reads if c] + [_settled()])  # later lines wait for the next read
    best: dict[str, tuple] = {}
    for found, _ in reads:
        for key, ts, alert in found:
            if key > cut[0]:
                continue
            kept = best.get(alert["id"])
            if kept is None or (
                kept[3]["fields"]["k8s_pod"] is None and alert["fields"]["k8s_pod"]
            ):
                best[alert["id"]] = (
                    key,
                    ts,
                    alert["id"],
                    alert,
                )  # the copy from the pod's own node
    page, next_cursor = _page(list(best.values()), cursor, limit)
    if not page and (cursor is None or cut[0] > cursor[0]):
        next_cursor = f"{cut[1]}|"  # nothing but other lines up to the cut: move past them
    return {"alerts": page, "cursor": next_cursor or after}


def _event_time(event: dict) -> str | None:
    series = _d(event.get("series"))
    for ts in (series.get("lastObservedTime"), event.get("lastTimestamp"), event.get("eventTime"),
               event.get("firstTimestamp"), _d(event.get("metadata")).get("creationTimestamp")):  # fmt: skip
        if isinstance(ts, str) and ts_key(ts):
            return ts
    return None


async def events(api: ApiClient, after: str | None, limit: int) -> dict:
    """The cluster's Kubernetes events changed after the cursor; one seen again with a higher
    count comes again, with the same uid."""
    cursor = parse_cursor(after)
    rows, token = [], None
    for _ in range(EVENT_PAGES):
        query = [("limit", "500")] + ([("continue", token)] if token else [])
        answer = await _get(api, "/api/v1/events", query) or {}
        for event in _items(answer):
            meta, involved = _d(event.get("metadata")), _d(event.get("involvedObject"))
            uid, ts = str(meta.get("uid") or ""), _event_time(event)
            if not CURSOR_ID.fullmatch(uid) or ts is None:
                continue
            series = _d(event.get("series"))
            rows.append((ts_key(ts), ts, uid, {
                "uid": uid,
                "time": ts,
                "type": str(event.get("type") or ""),
                "reason": str(event.get("reason") or ""),
                "namespace": involved.get("namespace") or meta.get("namespace"),
                "kind": involved.get("kind"),
                "name": involved.get("name"),
                "message": str(event.get("message") or "")[:TRIM],
                "count": int(series.get("count") or event.get("count") or 1),
            }))  # fmt: skip
        token = _d(answer.get("metadata")).get("continue")
        if not token:
            break
    settled = _settled()[0]
    page, next_cursor = _page([r for r in rows if r[0] <= settled], cursor, limit)
    return {"events": page, "cursor": next_cursor or after}
