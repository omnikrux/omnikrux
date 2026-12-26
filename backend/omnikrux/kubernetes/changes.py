"""What changed between two readings of an object, for the change timeline (X244).

`facts` keeps of an object only what the timeline may say: a few plain settings with their value,
and for everything else a keyed digest, so "it changed" is known and the value is not. Values of
Secrets, ConfigMaps, `env`, arguments, probe headers, Helm values and annotations are never shown."""

import hashlib
import json
import logging
import re
from collections.abc import Callable
from typing import Any, NamedTuple

from omnikrux.actions.workloads import RESTARTED_AT
from omnikrux.resources.describe_any import flux_revision

log = logging.getLogger(__name__)

MAX_WHAT = 20  # entries, and the lengths, the hub takes
MAX_FIELD = 200
MAX_VALUE = 300
RESTART = "restart"
DEPLOYED = {"target revision", "synced revision", "applied revision", "chart version"}
FROM_STATUS = {"synced revision", "applied revision", "chart version", "kubelet version"}
AUTOSCALER = "kube-controller-manager"  # the manager an autoscaler's scaling is written under
CONTAINERS = ("initContainers", "containers")
PROBES = {"livenessProbe": "liveness", "readinessProbe": "readiness", "startupProbe": "startup"}
TIMINGS = ("initialDelaySeconds", "periodSeconds", "timeoutSeconds", "successThreshold",
           "failureThreshold")  # fmt: skip
ORDERED = {"args", "command"}  # lists whose order means something
MAX_FACTS = 500  # of one object: a bigger one is known as one digest, not to fill the memory
MANY = "settings"
LOGIN = re.compile(r"\A.*@(?![\w+.-]+:[0-9a-fA-F]{32,}$)", re.DOTALL)  # in an image; not its digest

Mark = Callable[[Any], bytes]


class Fact(NamedTuple):
    shown: str | None  # None: it changed, and that is all that may be said
    mark: bytes | None = None  # digest of what `shown` does not say in full
    quiet: bool = False  # written by an autoscaler: known, not a change


def facts(kind: str, obj: dict, key: bytes) -> dict[str, Fact] | None:
    """None when the object is not shaped like its kind: nothing can be said about it."""

    def mark(value: Any) -> bytes:
        text = _plain(value)
        # A page of a list is hundreds of objects: this keyed hash takes a fifth of an HMAC's time.
        return hashlib.blake2b(text.encode(), key=key, digest_size=16).digest()

    out: dict[str, Fact] = {}
    try:
        READERS[kind](out, obj, mark)
    except Exception:  # noqa: BLE001 (it could quote a value, so only the kind is logged)
        log.debug("a %s could not be read for the change timeline", kind)
        return None
    if len(out) > MAX_FACTS:
        every = {n: [f.shown, f.mark and f.mark.hex()] for n, f in out.items() if not f.quiet}
        return {MANY: Fact(None, mark(every))}
    return out


def compare(old: dict[str, Fact] | None, new: dict[str, Fact] | None) -> list[dict]:
    """The contract's `what`: settings with values first."""
    if old is None or new is None:
        return []
    if (MANY in old) != (MANY in new):  # one of the two is too big to say what it holds
        return [{"field": MANY, "before": None, "after": None}]
    found = []
    for field in {**old, **new}:
        was, now = old.get(field), new.get(field)
        if (was and was[:2]) == (now and now[:2]) or (now and now.quiet):
            continue
        name = field[: MAX_FIELD - len(" removed")]
        if field != RESTART and not (was and now):
            name += " added" if now else " removed"
        before, after = was and was.shown, now and now.shown
        if before == after:  # the difference is in the part that is not shown
            before = after = None
        found.append({"field": name, "before": before, "after": after})
    found.sort(key=lambda w: w["before"] is None and w["after"] is None)
    if len(found) > MAX_WHAT:
        more = len(found) - MAX_WHAT + 1
        found[MAX_WHAT - 1 :] = [{"field": f"{more} more settings", "before": None, "after": None}]
    return found


def action_of(what: list[dict]) -> str:
    fields = _fields(what)
    if fields & DEPLOYED:
        return "deployed"
    return "restarted" if fields == {RESTART} else "changed"


def author(obj: dict, what: list[dict]) -> str | None:
    """The tool that wrote last, None when that is not certain. Who writes the status is only
    asked when all that changed is in the status."""
    entries = [
        e
        for e in obj["metadata"].get("managedFields") or []
        if e.get("subresource") != "status" or (what and _fields(what) <= FROM_STATUS)
    ]
    newest = max((e.get("time") or "" for e in entries), default="")
    names = {e.get("manager") for e in entries if (e.get("time") or "") == newest}
    return (names.pop() or "")[:100] or None if len(names) == 1 else None


def _fields(what: list[dict]) -> set[str]:
    return {w["field"].removesuffix(" added").removesuffix(" removed") for w in what}


def _plain(value: Any, name: str = "") -> str:
    """As JSON, the same for lists that differ in their order only. Each part is written once:
    this runs over whole Helm values."""
    if isinstance(value, dict):
        parts = (f"{json.dumps(k)}:{_plain(value[k], k)}" for k in sorted(value))
        return "{" + ",".join(parts) + "}"
    if isinstance(value, list):
        items = [_plain(v) for v in value]
        return "[" + ",".join(items if name in ORDERED else sorted(items)) + "]"
    return json.dumps(value)


def _text(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if not isinstance(value, str | int | float):
        raise TypeError("not a plain value")
    return str(value)


def _show(out: dict, field: str, value: Any, mark: Mark, whole: Any = None) -> None:
    """`whole`: what the field stands for, when `value` leaves some of it out."""
    if value is None or value == "":
        return
    text = _text(value)
    whole = text if whole is None and len(text) > MAX_VALUE else whole
    out[field] = Fact(text[:MAX_VALUE], None if whole is None else mark(whole))


def _rest(out: dict, path: str, part: dict, mark: Mark, *shown: str) -> None:
    for name, value in part.items():
        if name not in shown and value is not None:
            out[f"settings under {path}.{name}"] = Fact(None, mark({name: value}))


def _list(values: list) -> str:
    return ", ".join(sorted(_text(v) for v in values))


def _template(out: dict, path: str, template: dict, mark: Mark) -> None:
    meta = template.get("metadata") or {}
    if restarted := (meta.get("annotations") or {}).get(RESTARTED_AT):
        out[RESTART] = Fact(None, mark(restarted))
    _rest(out, f"{path}.metadata", meta, mark, "annotations", "creationTimestamp")
    spec = template.get("spec") or {}
    _rest(out, f"{path}.spec", spec, mark, *CONTAINERS)
    for group in CONTAINERS:
        for container in spec.get(group) or []:
            _container(out, container, mark)


def _container(out: dict, container: dict, mark: Mark) -> None:
    rest = dict(container)
    of = f"of {_text(rest.pop('name'))}"
    if image := rest.pop("image", None):
        shown = LOGIN.sub("", _text(image))
        _show(out, f"image {of}", shown, mark, None if shown == image else image)
    resources = dict(rest.pop("resources", None) or {})
    for group, word in (("requests", "request"), ("limits", "limit")):
        for name, amount in (resources.pop(group, None) or {}).items():
            _show(out, f"{name} {word} {of}", amount, mark)
    if resources:
        out[f"resources {of}"] = Fact(None, mark(resources))
    if ports := rest.pop("ports", None):
        text = _list([_port(p, "containerPort") for p in ports])
        _show(out, f"ports {of}", text, mark, ports)
    for entry in rest.pop("env", None) or []:
        out[f"env {_text(entry['name'])} {of}"] = Fact(None, mark(entry))
    for name, word in PROBES.items():
        if probe := rest.pop(name, None):
            _probe(out, f"{word} probe", of, dict(probe), mark)
    for name, value in rest.items():
        if value is not None:
            out[f"{name} {of}"] = Fact(None, mark({name: value}))


def _probe(out: dict, word: str, of: str, probe: dict, mark: Mark) -> None:
    http = dict(probe.get("httpGet") or {})
    if path := http.pop("path", None):
        # What follows "?" can be a token, so it is only compared.
        _show(out, f"{word} path {of}", path.partition("?")[0] or "/", mark, path)
    timings = [f"{name} {_text(probe.pop(name))}" for name in TIMINGS if name in probe]
    _show(out, f"{word} timings {of}", ", ".join(timings), mark)
    out[f"{word} {of}"] = Fact(None, mark({**probe, "httpGet": http}))


def _port(port: dict, number: str) -> str:
    to = port.get("targetPort")
    words = [
        port.get("name"),
        port[number],
        f"to {_text(to)}" if to is not None else None,
        port.get("protocol"),
    ]
    return " ".join(_text(w) for w in words if w)


def _workload(out: dict, obj: dict, mark: Mark) -> None:
    spec = obj["spec"]
    if (replicas := spec.get("replicas")) is not None:
        out["replicas"] = Fact(_text(replicas), quiet=_autoscaled(obj))
    _rest(out, "spec", spec, mark, "replicas", "template")
    _template(out, "spec.template", spec.get("template") or {}, mark)


def _autoscaled(obj: dict) -> bool:
    owners = [
        e
        for e in obj["metadata"].get("managedFields") or []
        if "f:replicas" in ((e.get("fieldsV1") or {}).get("f:spec") or {})
    ]
    newest = max(owners, key=lambda e: e.get("time") or "", default={})
    return newest.get("manager") == AUTOSCALER


def _cron_job(out: dict, obj: dict, mark: Mark) -> None:
    spec = obj["spec"]
    _show(out, "schedule", spec.get("schedule"), mark)
    _show(out, "suspend", spec.get("suspend"), mark)
    _rest(out, "spec", spec, mark, "schedule", "suspend", "jobTemplate")
    job = (spec.get("jobTemplate") or {}).get("spec") or {}
    _rest(out, "spec.jobTemplate.spec", job, mark, "template")
    _template(out, "spec.jobTemplate.spec.template", job.get("template") or {}, mark)


def _service(out: dict, obj: dict, mark: Mark) -> None:
    spec = obj["spec"]
    _show(out, "service type", spec.get("type"), mark)
    selector = [f"{k}={_text(v)}" for k, v in (spec.get("selector") or {}).items()]
    _show(out, "selector", _list(selector), mark)
    if ports := spec.get("ports"):
        _show(out, "ports", _list([_port(p, "port") for p in ports]), mark, ports)
    _rest(out, "spec", spec, mark, "type", "selector", "ports")


def _ingress(out: dict, obj: dict, mark: Mark) -> None:
    spec = obj["spec"]
    rules = spec.get("rules") or []
    _show(out, "hosts", _list([r.get("host") or "any host" for r in rules]), mark)
    paths = [  # what follows "?" can be a token, as in a probe
        f"{r.get('host') or ''}{(p.get('path') or '/').partition('?')[0]}"
        for r in rules
        for p in (r.get("http") or {}).get("paths") or []
    ]
    _show(out, "paths", _list(paths), mark, rules)
    _rest(out, "spec", spec, mark, "rules")


def _autoscaler(out: dict, obj: dict, mark: Mark) -> None:
    spec = obj["spec"]
    _show(out, "minimum replicas", spec.get("minReplicas"), mark)
    _show(out, "maximum replicas", spec.get("maxReplicas"), mark)
    _rest(out, "spec", spec, mark, "minReplicas", "maxReplicas")


def _config_map(out: dict, obj: dict, mark: Mark) -> None:
    for group in ("data", "binaryData"):
        for name, value in (obj.get(group) or {}).items():
            out[f"key {name}"] = Fact(None, mark(value))


def _secret(out: dict, obj: dict, mark: Mark) -> None:
    """Read without its data, so the writers of the data say when it was written. Without them,
    any write counts."""
    meta = obj["metadata"]
    writes = [
        [e.get("manager"), e.get("operation"), e.get("time")]
        for e in meta.get("managedFields") or []
        if "f:data" in (e.get("fieldsV1") or {})
    ]
    out["contents"] = Fact(None, mark(writes or meta["resourceVersion"]))


def _node(out: dict, obj: dict, mark: Mark) -> None:
    spec = obj.get("spec") or {}
    _show(out, "unschedulable", bool(spec.get("unschedulable")), mark)
    info = (obj.get("status") or {}).get("nodeInfo") or {}
    _show(out, "kubelet version", info.get("kubeletVersion"), mark)
    _rest(out, "spec", spec, mark, "unschedulable")


def _application(out: dict, obj: dict, mark: Mark) -> None:
    spec = obj["spec"]
    sources = spec.get("sources") or [spec.get("source") or {}]
    _show(out, "target revision", _revisions([s.get("targetRevision") for s in sources]), mark)
    # The history holds what was really synced; status.sync only what was last compared.
    synced = ((obj.get("status") or {}).get("history") or [{}])[-1]
    revisions = synced.get("revisions") or [synced.get("revision")]
    _show(out, "synced revision", _revisions(revisions), mark)
    _rest(out, "spec", spec, mark, "source", "sources")
    _rest(out, "spec.source", spec.get("source") or {}, mark, "targetRevision")
    if spec.get("sources"):
        others = [{k: v for k, v in s.items() if k != "targetRevision"} for s in sources]
        out["settings under spec.sources"] = Fact(None, mark(others))


def _revisions(revisions: list) -> str:
    return ", ".join(_text(r) for r in revisions if r)


def _flux(field: str) -> Callable[[dict, dict, Mark], None]:
    def read(out: dict, obj: dict, mark: Mark) -> None:
        _show(out, field, flux_revision(obj), mark)
        _show(out, "suspend", obj["spec"].get("suspend"), mark)
        _rest(out, "spec", obj["spec"], mark, "suspend")

    return read


READERS: dict[str, Callable[[dict, dict, Mark], None]] = {
    "Deployment": _workload,
    "StatefulSet": _workload,
    "DaemonSet": _workload,
    "CronJob": _cron_job,
    "Service": _service,
    "Ingress": _ingress,
    "HorizontalPodAutoscaler": _autoscaler,
    "ConfigMap": _config_map,
    "Secret": _secret,
    "Node": _node,
    "Application": _application,
    "Kustomization": _flux("applied revision"),
    "HelmRelease": _flux("chart version"),
}
