"""Why a Pod is not healthy, from plain rules over facts we read: the Pod and, when given, its
events. When no rule fits it says what Kubernetes says, or nothing; it never guesses."""

import re
from datetime import datetime
from typing import Literal

from pydantic import BaseModel


class Why(BaseModel):
    key: str
    label: str  # a few words, for the list
    sentence: str
    container: str | None = None
    # Which run's log to read: the crashed one, the current one, or none worth reading.
    log: Literal["previous", "current"] | None = None


EXIT_MEANINGS = {
    1: "the program reported an error",
    137: "it was killed",
    139: "it crashed with a memory access fault",
}
IMAGE_WAITS = {"ImagePullBackOff", "ErrImagePull", "InvalidImageName"}
QUIET_WAITS = {"ContainerCreating", "PodInitializing", None}
MISSING = re.compile(
    r'(secret|configmap|persistentvolumeclaim)\s+"([^"]+)"\s+not found', re.IGNORECASE
)
MISSING_KEY = re.compile(r"couldn't find key (\S+) in (ConfigMap|Secret) [^/\s]+/(\S+)")
NOUNS = {"secret": "Secret", "configmap": "ConfigMap", "persistentvolumeclaim": "volume claim"}


def why_pod(pod: dict, events: list[dict]) -> Why | None:
    status = pod.get("status") or {}
    spec = pod.get("spec") or {}
    phase = status.get("phase")
    # A Pod on its way out ends its containers on purpose.
    if phase == "Succeeded" or (pod.get("metadata") or {}).get("deletionTimestamp"):
        return None
    if phase == "Failed" and status.get("reason") == "Evicted":
        said = status.get("message")
        return Why(
            key="evicted",
            label="evicted",
            sentence=_said("The node evicted this Pod", said),
        )
    # Failed by Kubernetes itself (a deadline, a node shutting down): the containers' exit says less.
    if phase == "Failed" and status.get("reason"):
        return _from_status(status)
    if phase == "Pending" and (found := _unscheduled(status)):
        return found
    sidecars = {
        c.get("name")
        for c in spec.get("initContainers") or []
        if c.get("restartPolicy") == "Always"
    }
    specs = {
        c.get("name"): c
        for c in [*(spec.get("initContainers") or []), *(spec.get("containers") or [])]
    }
    said_nothing: Why | None = None
    for field, init in (("initContainerStatuses", True), ("containerStatuses", False)):
        for cs in status.get(field) or []:
            name = cs.get("name") or ""
            role = "sidecar" if init and name in sidecars else "init" if init else "main"
            container = specs.get(name) or {}
            if found := _container(cs, container, role, events):
                return found
            said_nothing = said_nothing or _kubernetes_says(cs, role)
    if phase == "Pending" and (found := _missing_volume(events)):
        return found
    if said_nothing:
        return said_nothing
    if phase in ("Failed", "Pending") and (status.get("reason") or status.get("message")):
        return _from_status(status)
    return None


def _from_status(status: dict) -> Why:
    words = ": ".join(w for w in (status.get("reason"), status.get("message")) if w)
    return Why(
        key="other",
        label=status.get("reason") or "failed",
        sentence=_said("Kubernetes says", words),
    )


def _said(lead: str, words: str | None) -> str:
    text = (words or "").strip().rstrip(".")
    return f"{lead}: {text}." if text else f"{lead}."


def _unscheduled(status: dict) -> Why | None:
    condition = next(
        (
            c
            for c in status.get("conditions") or []
            if c.get("type") == "PodScheduled" and c.get("status") == "False"
        ),
        None,
    )
    if condition is None or condition.get("reason") == "SchedulingGated":
        return None
    message = condition.get("message") or ""
    if found := MISSING.search(message):
        return _missing(found.group(1), found.group(2), None, "main")
    short = sorted(set(re.findall(r"Insufficient ([\w./-]*\w)", message)))
    if "too many pods" in message.lower():
        short.append("pod slots")
    if short:
        what = " and ".join(short)
        return Why(
            key="no_room",
            label=f"no room: {what}",
            sentence=f"This Pod is waiting because no node has room for it (not enough {what}).",
        )
    if not message:
        return None
    return Why(
        key="unschedulable",
        label="no node fits",
        sentence=_said("No node can take this Pod", message),
    )


def _who(name: str, role: str) -> str:
    return {"init": "Init container", "sidecar": "Sidecar", "main": "Container"}[role] + f" {name}"


def _missing(kind: str, target: str, name: str | None, role: str) -> Why:
    noun = NOUNS[kind.lower()]
    who = _who(name, role) if name else "This Pod"
    return Why(
        key="missing_volume" if noun == "volume claim" else "missing_config",
        label=f"missing {noun}",
        sentence=f"{who} cannot start: the {noun} {target} does not exist.",
        container=name,
    )


def _missing_volume(events: list[dict]) -> Why | None:
    # An image being pulled means the volumes did mount: an older mount error has passed.
    if any(e.get("reason") in ("Pulling", "Pulled") for e in events):
        return None
    for event in events:
        if event.get("reason") in ("FailedMount", "FailedAttachVolume"):
            message = event.get("message") or ""
            if found := MISSING.search(message):
                return _missing(found.group(1), found.group(2), None, "main")
            return Why(
                key="volume",
                label="volume not mounted",
                sentence=_said("A volume cannot be mounted", message),
            )
    return None


def _event_about(events: list[dict], name: str, starts: str) -> str | None:
    """The newest matching event's message for one container (or one with no container named)."""
    for event in reversed(events):
        path = (event.get("involvedObject") or {}).get("fieldPath") or ""
        message = event.get("message") or ""
        if (not path or path.endswith(f"{{{name}}}")) and message.startswith(starts):
            return message
    return None


def _image(cs: dict, spec: dict, role: str, events: list[dict]) -> Why:
    name = cs.get("name") or ""
    who = _who(name, role)
    image = spec.get("image") or cs.get("image") or "its image"
    waiting = (cs.get("state") or {}).get("waiting") or {}
    if waiting.get("reason") == "InvalidImageName":
        return Why(
            key="image_name",
            label="bad image name",
            container=name,
            sentence=f"{who} cannot start: {image} is not a valid image name.",
        )
    words = " ".join(
        [waiting.get("message") or "", _event_about(events, name, "Failed to pull image") or ""]
    )
    lower = words.lower()
    if any(
        w in lower for w in ("unauthorized", "denied", "authentication required", "403 forbidden")
    ):
        return Why(
            key="image_access",
            label="image cannot be pulled",
            container=name,
            sentence=f"{who} cannot pull {image}: the registry refused access, or the image does not exist.",
        )
    if "not found" in lower or "manifest unknown" in lower:
        return Why(
            key="image_not_found",
            label="image cannot be pulled",
            container=name,
            sentence=f"{who} cannot start: the image {image} was not found.",
        )
    return Why(
        key="image_pull",
        label="image cannot be pulled",
        container=name,
        sentence=_said(f"{who} cannot pull {image}", waiting.get("message")),
    )


def _seconds(run: dict) -> int | None:
    try:
        started = datetime.fromisoformat(run["startedAt"])
        return round((datetime.fromisoformat(run["finishedAt"]) - started).total_seconds())
    except (KeyError, TypeError, ValueError):
        return None


def _container(cs: dict, spec: dict, role: str, events: list[dict]) -> Why | None:
    name = cs.get("name") or ""
    who = _who(name, role)
    state = cs.get("state") or {}
    waiting = state.get("waiting") or {}
    reason = waiting.get("reason")
    ended = state.get("terminated")
    last = (cs.get("lastState") or {}).get("terminated")
    restarts = cs.get("restartCount") or 0

    if reason in IMAGE_WAITS:
        return _image(cs, spec, role, events)
    if reason == "CreateContainerConfigError":
        message = waiting.get("message") or ""
        if found := MISSING.search(message):
            return _missing(found.group(1), found.group(2), name, role)
        if found := MISSING_KEY.search(message):
            key, noun, target = found.groups()
            return Why(
                key="missing_config",
                label=f"missing key in {noun}",
                container=name,
                sentence=f"{who} cannot start: the {noun} {target} has no key {key}.",
            )
        return Why(
            key="config",
            label="bad configuration",
            container=name,
            sentence=_said(f"{who} cannot be set up", message),
        )
    if reason in ("CreateContainerError", "RunContainerError"):
        return Why(
            key="start_failed",
            label="cannot start",
            container=name,
            sentence=_said(f"{who} cannot be started", waiting.get("message")),
        )

    running = "running" in state
    if running:
        if cs.get("ready") or role == "init":
            return None
        for kind, word in (("Startup", "start"), ("Readiness", "ready")):
            if message := _event_about(events, name, f"{kind} probe failed"):
                return Why(
                    key=f"{word}_check",
                    label=f"{word} check fails",
                    container=name,
                    log="current",
                    sentence=_said(
                        f"{who} is not ready: its {word} check fails", message.split(": ", 1)[-1]
                    ),
                )
        return None

    run = ended if ended and ended.get("exitCode", 0) != 0 else None
    if reason == "CrashLoopBackOff":
        run = run or last
    if run is None:
        return None
    crashed_log = "previous" if reason == "CrashLoopBackOff" else "current"
    key = {"init": "init_failed", "sidecar": "sidecar_failed"}.get(role)
    code = run.get("exitCode", 0)

    if run.get("reason") == "OOMKilled":
        limit = ((spec.get("resources") or {}).get("limits") or {}).get("memory")
        room = f" (its limit is {limit})" if limit else ""
        return Why(
            key=key or "oom",
            label="out of memory",
            container=name,
            log=crashed_log,
            sentence=f"{who} ran out of memory and was killed{room}.",
        )
    if run.get("reason") in ("StartError", "ContainerCannotRun"):
        return Why(
            key=key or "start_failed",
            label="cannot start",
            container=name,
            sentence=_said(f"{who} cannot be started", run.get("message")),
        )
    # Only the kubelet's own restart note blames the check: a failed probe alone lingers for an hour.
    if code in (0, 137, 143) and _event_about(
        events, name, f"Container {name} failed liveness probe"
    ):
        message = _event_about(events, name, "Liveness probe failed") or ""
        return Why(
            key=key or "live_check",
            label="live check fails",
            container=name,
            log=crashed_log,
            sentence=_said(
                f"{who} is restarted because its live check fails", message.split(": ", 1)[-1]
            ),
        )

    meaning = EXIT_MEANINGS.get(code)
    after = _seconds(run)
    if code == 0:
        sentence = f"{who} keeps ending cleanly and being started again."
        label = "keeps ending"
    else:
        meant = f" ({meaning})" if meaning else ""
        timing = f" about {after} seconds after each start" if after is not None else ""
        if reason == "CrashLoopBackOff" or restarts:
            sentence = f"{who} keeps crashing: it ends with exit code {code}{meant}{timing}. Its last run may say why in the logs."
        else:
            sentence = f"{who} failed: it ended with exit code {code}{meant}. Its logs may say why."
        label = f"exit code {code}"
    return Why(key=key or "crash", label=label, container=name, log=crashed_log, sentence=sentence)


def _kubernetes_says(cs: dict, role: str) -> Why | None:
    name = cs.get("name") or ""
    waiting = (cs.get("state") or {}).get("waiting") or {}
    reason = waiting.get("reason")
    if reason in QUIET_WAITS or not waiting.get("message"):
        return None
    return Why(
        key="other",
        label=reason,
        container=name,
        sentence=_said(f"{_who(name, role)}: Kubernetes says {reason}", waiting["message"]),
    )
