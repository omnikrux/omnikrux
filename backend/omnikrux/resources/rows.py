from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal

from pydantic import BaseModel

from omnikrux.resources.quantity import parse_bytes, parse_cpu_m
from omnikrux.resources.why import why_pod

StatusClass = Literal["ok", "warn", "bad", "done"]

BAD_WAITING = {
    "CrashLoopBackOff",
    "ImagePullBackOff",
    "ErrImagePull",
    "CreateContainerConfigError",
    "CreateContainerError",
    "InvalidImageName",
    "RunContainerError",
}


class ResourceRow(BaseModel):
    uid: str
    cluster_id: str
    kind: str
    namespace: str | None
    name: str
    created_at: datetime | None
    columns: dict[str, Any]
    labels: dict[str, str] = {}


def parse_ts(value: str) -> datetime:
    parsed = datetime.fromisoformat(value)
    # a value with no zone is UTC, not the server's local time
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed.astimezone(UTC)


def base_row(obj: dict, cluster_id: str, kind: str) -> ResourceRow:
    """The row every kind can have: identity, age, labels and the resource version (the inspector
    reloads its details, and drops a revealed Secret value, when it changes); the caller adds its
    other columns."""
    md = obj.get("metadata") or {}
    return ResourceRow(
        uid=md.get("uid", ""),
        cluster_id=cluster_id,
        kind=kind,
        namespace=md.get("namespace"),
        name=md.get("name", ""),
        created_at=parse_ts(md["creationTimestamp"]) if md.get("creationTimestamp") else None,
        columns={"resource_version": md.get("resourceVersion")},
        labels=md.get("labels") or {},
    )


def _finished_clean(cs: dict) -> bool:
    terminated = (cs.get("state") or {}).get("terminated")
    return terminated is not None and terminated.get("exitCode", 0) == 0


def _sidecars(pod: dict) -> set[str]:
    """Init containers that restart always: they run beside the pod's own containers."""
    init = (pod.get("spec") or {}).get("initContainers") or []
    return {c.get("name") for c in init if c.get("restartPolicy") == "Always"}


def _sidecar_statuses(pod: dict) -> list[dict]:
    names = _sidecars(pod)
    init = (pod.get("status") or {}).get("initContainerStatuses") or []
    return [cs for cs in init if cs.get("name") in names]


def pod_status(pod: dict) -> tuple[str, StatusClass]:
    if (pod.get("metadata") or {}).get("deletionTimestamp"):
        return "Terminating", "warn"
    status = pod.get("status") or {}

    # A finished pod stops its sidecars with a signal: their exit code says nothing then.
    stopped = _sidecars(pod) if status.get("phase") == "Succeeded" else set()
    for cs in status.get("initContainerStatuses") or []:
        state = cs.get("state") or {}
        reason = (state.get("waiting") or {}).get("reason")
        if reason and reason != "PodInitializing":
            return f"Init:{reason}", "bad"
        terminated = state.get("terminated")
        if terminated and terminated.get("exitCode", 0) != 0 and cs.get("name") not in stopped:
            return "Init:Error", "bad"

    containers = status.get("containerStatuses") or []
    for cs in containers:
        reason = ((cs.get("state") or {}).get("waiting") or {}).get("reason")
        if reason:
            return reason, "bad" if reason in BAD_WAITING else "warn"

    phase = status.get("phase")
    if phase != "Succeeded":
        # Like kubectl: a container that finished cleanly says nothing while another still runs.
        running = any("running" in (cs.get("state") or {}) for cs in containers)
        for cs in containers:
            reason = ((cs.get("state") or {}).get("terminated") or {}).get("reason")
            if reason and not (running and reason == "Completed"):
                return reason, "bad"

    if phase == "Succeeded":
        return "Completed", "done"
    if phase == "Failed":
        return status.get("reason") or "Failed", "bad"
    if phase == "Pending":
        return status.get("reason") or "Pending", "warn"
    if phase == "Running":
        # a container that finished cleanly beside a running one is not "not ready"
        every = containers + _sidecar_statuses(pod)
        if all(cs.get("ready") or (running and _finished_clean(cs)) for cs in every):
            return "Running", "ok"
        return "Not ready", "warn"
    return "Unknown", "warn"


def _quantity(value: Any, parse: Callable[[str], int]) -> int | None:
    try:
        return parse(value)
    except ValueError:
        return None


def _resources(pod: dict) -> dict[str, Any]:
    """Requests and limits summed over the containers that run together: the regular ones and the
    sidecars (other init containers run first and don't add up). A container without a request
    adds nothing; without a limit, the pod has no limit (None). A quantity that can't be read
    makes its sum None: never a made-up number."""
    spec = pod.get("spec") or {}
    own = spec.get("containers") or []
    out: dict[str, Any] = {"images": [c["image"] for c in own if c.get("image")]}
    sidecars = _sidecars(pod)
    containers = own + [c for c in spec.get("initContainers") or [] if c.get("name") in sidecars]
    for prefix, suffix, parse in (("cpu", "m", parse_cpu_m), ("memory", "b", parse_bytes)):
        for field in ("requests", "limits"):
            raw = [((c.get("resources") or {}).get(field) or {}).get(prefix) for c in containers]
            values = [None if v is None else _quantity(v, parse) for v in raw]
            if field == "requests":
                unreadable = any(v is None and r is not None for v, r in zip(values, raw))
                out[f"{prefix}_request_{suffix}"] = (
                    None if unreadable else sum(v or 0 for v in values)
                )
            else:
                out[f"{prefix}_limit_{suffix}"] = (
                    None if not values or None in values else sum(values)
                )
    return out


def container_states(pod: dict) -> list[dict]:
    """Spec-ordered container health, with ordinary init containers only while active."""
    spec, status = pod.get("spec") or {}, pod.get("status") or {}
    result = []
    for init, spec_key, status_key in (
        (True, "initContainers", "initContainerStatuses"),
        (False, "containers", "containerStatuses"),
    ):
        statuses = {cs.get("name"): cs for cs in status.get(status_key) or []}
        for container in spec.get(spec_key) or []:
            name = container["name"]
            cs = statuses.get(name) or {}
            state = cs.get("state") or {}
            label, reason = "waiting", None
            sidecar = init and container.get("restartPolicy") == "Always"
            if "running" in state:
                label = "ready" if cs.get("ready") and (not init or sidecar) else "running"
            elif "waiting" in state:
                reason = (state["waiting"] or {}).get("reason")
                label = "failing" if reason in BAD_WAITING else "waiting"
            elif "terminated" in state:
                terminated = state["terminated"] or {}
                code = terminated.get("exitCode", 0)
                label = "done" if code == 0 else "failing"
                reason = terminated.get("reason") or (
                    "Completed" if code == 0 else f"Exit code {code}"
                )
            if init and not sidecar and label not in {"running", "failing"}:
                continue
            result.append(
                {
                    "name": name,
                    "init": init,
                    "state": label,
                    "reason": reason,
                    "restarts": cs.get("restartCount") or 0,
                }
            )
    return result


# The scheduler's own word for "nothing fits" is "Unschedulable"; say it the way a person would.
_PENDING_WORDS = {"Unschedulable": "no node fits"}


def unscheduled_reason(pod: dict) -> tuple[str, str] | None:
    """Why a Pending pod has no node: a short phrase and the scheduler's full message."""
    status = pod.get("status") or {}
    if status.get("phase") != "Pending":
        return None
    for c in status.get("conditions") or []:
        if c.get("type") == "PodScheduled" and c.get("status") == "False":
            message = c.get("message") or ""
            # A mixed message ("1 Too many pods, 2 had untolerated taint") is not one cause: keep it in the tooltip only.
            reason = c.get("reason") or "not scheduled"
            if reason == "SchedulingGated":
                return "held by a scheduling gate", message
            if "too many pods" in message.lower() and message.count(",") == 0:
                return "too many pods", message
            if message:
                return _PENDING_WORDS.get(reason, reason.lower()), message
    return None


def _workload(pod: dict) -> dict[str, Any]:
    """What runs this pod: its controller, the Deployment behind a ReplicaSet, or itself."""
    md = pod.get("metadata") or {}
    owners = md.get("ownerReferences") or []
    owner = next((o for o in owners if o.get("controller")), None)
    kind, name = (owner["kind"], owner["name"]) if owner else ("Pod", md.get("name", ""))
    suffix = f"-{(md.get('labels') or {}).get('pod-template-hash')}"
    if kind == "ReplicaSet" and name.endswith(suffix):
        kind, name = "Deployment", name.removesuffix(suffix)
    elif kind == "Node":  # a static pod
        kind, name = "Pod", md.get("name", "")
    return {
        "workload_kind": kind,
        "workload": name,
        "finished": (pod.get("status") or {}).get("phase") in ("Succeeded", "Failed"),
    }


def pod_row(pod: dict, cluster_id: str) -> ResourceRow:
    status = pod.get("status") or {}
    containers = status.get("containerStatuses") or []
    label, status_class = pod_status(pod)
    # The total is the pod's own containers: before the kubelet reports any, "0/0" would lie.
    total = len((pod.get("spec") or {}).get("containers") or containers) + len(_sidecars(pod))
    containers = containers + _sidecar_statuses(pod)
    finished = [
        f
        for cs in containers
        if (f := (((cs.get("lastState") or {}).get("terminated")) or {}).get("finishedAt"))
    ]
    last_restart = max(finished, key=parse_ts) if finished else None
    row = base_row(pod, cluster_id, "Pod")
    row.columns.update(
        {
            "status": label,
            "status_class": status_class,
            "ready": f"{sum(1 for cs in containers if cs.get('ready'))}/{total}",
            "restarts": sum((cs.get("restartCount") or 0) for cs in containers),
            "node": (pod.get("spec") or {}).get("nodeName"),
            "last_restart_at": last_restart,
            "containers": container_states(pod),
            **_resources(pod),
            **_workload(pod),
        }
    )
    if (why := unscheduled_reason(pod)) is not None:
        row.columns.update(status_reason=why[0], status_title=why[1])
    if cause := why_pod(pod, []):  # from the list alone: no events, no extra read per pod
        row.columns.update(cause=cause.label, cause_text=cause.sentence)
    return row
