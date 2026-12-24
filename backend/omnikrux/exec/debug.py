"""Ephemeral debug containers and node shells: the pods and containers a shell is opened into
when the pod's own containers can't be used, or when the node itself is the thing to look at.

Both wait (polling the pod) until the new container is running, so the browser can open the
shell straight away. A node-shell pod that never starts is deleted again; one that does is
deleted when its shell session ends (see `exec.api`), and stops by itself after 15 minutes."""

import asyncio
import logging
import re
import secrets
import string

from kubernetes_asyncio.client import ApiClient, CoreV1Api
from kubernetes_asyncio.client.exceptions import ApiException

from omnikrux.asyncutil import finish_even_if_cancelled
from omnikrux.kube.http import read_json
from omnikrux.kube.pods import (
    FINISHED_PHASES,
    REQUEST_TIMEOUT,
    container_names,
    container_status,
    read_pod,
    state_words,
)

log = logging.getLogger(__name__)

START_SECONDS = 60  # how long a new container may take to start
POLL_SECONDS = 0.5  # between reads of the pod while it starts

NODE_SHELL_NAMESPACE = "default"
NODE_SHELL_CONTAINER = "shell"
NODE_SHELL_LABEL = "omnikrux.dev/node-shell"
NODE_SHELL_PREFIX = "omnikrux-node-shell-"
NODE_SHELL_DEADLINE = 900  # seconds: the pod stops by itself even if nobody deletes it
# Into the host's mount, UTS, IPC, network and PID namespaces, through PID 1 (hostPID).
NSENTER = ["nsenter", "-t", "1", "-m", "-u", "-i", "-n", "-p", "--", "sh"]
STRATEGIC_MERGE = "application/strategic-merge-patch+json"
_SUFFIX_ALPHABET = string.ascii_lowercase + string.digits


FINISHED_WORDS = "This pod has finished, a debug container needs a running pod."


class DebugError(Exception):
    """The container didn't start; `message` says why in plain words."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def _suffix() -> str:
    return "".join(secrets.choice(_SUFFIX_ALPHABET) for _ in range(5))


def new_debug_container_name() -> str:
    """Chosen before the container is added, so its audit record can name it."""
    return f"debug-{_suffix()}"


def new_node_shell_pod_name() -> str:
    """Chosen before the pod is created, so its audit record can name it."""
    return f"{NODE_SHELL_PREFIX}{_suffix()}"


def is_node_shell(pod: dict) -> bool:
    return ((pod.get("metadata") or {}).get("labels") or {}).get(NODE_SHELL_LABEL) == "true"


# What the kubelet writes in a pod's status.reason when it refuses the pod, in plain words.
_REFUSED = {
    "OutOfcpu": "This node has no free CPU, so the {what} can't start. Free some on it or use another node.",
    "OutOfmemory": "This node has no free memory, so the {what} can't start. Free some on it or use another node.",
    "Evicted": "The node evicted the {what} to free resources. Try again or use another node.",
    "NodeAffinity": "The pod can't run on this node, so the {what} can't start.",
}


def stopped_words(what: str, pod: dict, state: dict) -> str:
    """Why a finished pod or container never ran, for a person. The kubelet's own word stays in the
    log (and in brackets when there is no plain version). `what` reads "shell" for a node shell."""
    status = pod.get("status") or {}
    raw = status.get("reason") or ((state.get("terminated") or {}).get("reason") if state else None)
    noun = "shell" if what == "node shell" else what
    if raw == "OutOfpods":
        # The kubelet's message names the node's pod limit: "... used: 110, capacity: 110".
        limit = re.search(r"capacity: (\d+)", status.get("message") or "")
        size = f" ({limit.group(1)} pods is its limit)" if limit else ""
        log.info("%s refused by the node: %s", what, raw)
        return (
            f"This node is full{size}, so the {noun} can't start. "
            "Free a pod on it or use another node."
        )
    if raw in _REFUSED:
        log.info("%s refused by the node: %s", what, raw)
        return _REFUSED[raw].format(what=noun)
    words = state_words(state) if state else (raw or status.get("phase"))
    return f"The {what} stopped before it started ({words})."


async def _wait_running(
    api: ApiClient, namespace: str, pod: str, container: str, what: str, timeout: float
) -> None:
    """Poll until `container` runs. DebugError if it stops first or takes longer than `timeout`."""
    loop = asyncio.get_running_loop()
    deadline = loop.time() + timeout
    while True:
        found = await read_pod(api, namespace, pod, timeout=REQUEST_TIMEOUT)
        state = container_status(found, container).get("state") or {}
        if "running" in state:
            return
        phase = (found.get("status") or {}).get("phase")
        if "terminated" in state or phase in FINISHED_PHASES:
            raise DebugError(stopped_words(what, found, state))
        left = deadline - loop.time()
        if left <= 0:
            raise DebugError(
                f"The {what} didn't start within {timeout:g} s (last state: {state_words(state)})."
            )
        await asyncio.sleep(min(POLL_SECONDS, left))


async def add_debug_container(
    api: ApiClient,
    ns: str,
    pod: str,
    *,
    target: str | None,
    image: str,
    timeout: float | None = None,
    name: str | None = None,
) -> tuple[str, str | None]:
    """Add an ephemeral `sh` container to the pod, wait until it runs and return (its name, the
    target used). It can't be removed again.

    With `target` it shares that container's process namespace, but only if the target is
    running: the kubelet can't start a container that targets a stopped one ("invalid target
    container ... is not running") and the pod would only ever say ContainerCreating. So a
    stopped target is dropped, and the returned target is None. `name`: the container's name
    (a new one unless given)."""
    name = name or new_debug_container_name()
    found = await read_pod(api, ns, pod, timeout=REQUEST_TIMEOUT)
    if (found.get("status") or {}).get("phase") in FINISHED_PHASES:
        raise DebugError(FINISHED_WORDS)
    container = {"name": name, "image": image, "command": ["sh"], "stdin": True, "tty": True}
    if target:
        running = "running" in (container_status(found, target).get("state") or {})
        if running or target not in container_names(found):  # the API server names a bad one
            container["targetContainerName"] = target
        else:
            target = None
    target = target or None
    # A strategic merge patch merges by name, so only the new container is sent (as kubectl
    # does); a JSON merge patch would replace the list.
    await read_json(
        CoreV1Api(api).patch_namespaced_pod_ephemeralcontainers(
            pod,
            ns,
            {"spec": {"ephemeralContainers": [container]}},
            _content_type=STRATEGIC_MERGE,
            _preload_content=False,
            _request_timeout=REQUEST_TIMEOUT,
        )
    )
    await _wait_running(api, ns, pod, name, "debug container", _timeout(timeout))
    return name, target


def node_shell_pod(name: str, node: str, image: str) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Pod",
        "metadata": {
            "name": name,
            "namespace": NODE_SHELL_NAMESPACE,
            "labels": {"app.kubernetes.io/managed-by": "omnikrux", NODE_SHELL_LABEL: "true"},
        },
        "spec": {
            "nodeName": node,
            "hostPID": True,
            "hostNetwork": True,
            "restartPolicy": "Never",
            "activeDeadlineSeconds": NODE_SHELL_DEADLINE,
            "tolerations": [{"operator": "Exists"}],
            "containers": [
                {
                    "name": NODE_SHELL_CONTAINER,
                    "image": image,
                    "securityContext": {"privileged": True},
                    "command": NSENTER,
                    "stdin": True,
                    "tty": True,
                }
            ],
        },
    }


async def create_node_shell_pod(
    api: ApiClient,
    node: str,
    *,
    image: str,
    timeout: float | None = None,
    name: str | None = None,
) -> tuple[str, str, str]:
    """Start a privileged pod on `node` with a shell in the host's namespaces; wait until it runs
    and return (namespace, pod, container). If it doesn't start (or the wait is cancelled), the
    pod is deleted again; so is one whose create may have reached the API server unanswered.
    `name`: the pod's name (a new one unless given)."""
    name = name or new_node_shell_pod_name()
    try:
        await read_json(
            CoreV1Api(api).create_namespaced_pod(
                NODE_SHELL_NAMESPACE,
                node_shell_pod(name, node, image),
                _preload_content=False,
                _request_timeout=REQUEST_TIMEOUT,
            )
        )
        await _wait_running(
            api, NODE_SHELL_NAMESPACE, name, NODE_SHELL_CONTAINER, "node shell", _timeout(timeout)
        )
    except BaseException:
        await finish_even_if_cancelled(_delete_quietly(api, NODE_SHELL_NAMESPACE, name))
        raise
    return NODE_SHELL_NAMESPACE, name, NODE_SHELL_CONTAINER


async def delete_node_shell_pod(api: ApiClient, ns: str, name: str) -> int:
    """Delete the pod by name, but only while it carries the node-shell label (a collection
    delete by name and label), so the label is enforced even when the pod couldn't be read. One
    that is already gone (or never existed) is fine. Returns how many pods were deleted (0 or
    1).

    A role without the `deletecollection` verb is refused (403, or 405 from some proxies); then
    the pod is read and, only if it carries the label, deleted by name with its uid as a
    precondition, so a pod that replaced it under the same name is never deleted."""
    try:
        deleted = await read_json(
            CoreV1Api(api).delete_collection_namespaced_pod(
                ns,
                label_selector=f"{NODE_SHELL_LABEL}=true",
                field_selector=f"metadata.name={name}",
                _preload_content=False,
                _request_timeout=REQUEST_TIMEOUT,
            )
        )
    except ApiException as exc:
        if exc.status not in (403, 405):
            raise
        return await _delete_by_name(api, ns, name)
    items = deleted.get("items")
    return len(items) if isinstance(items, list) else 0


async def _delete_by_name(api: ApiClient, ns: str, name: str) -> int:
    try:
        found = await read_pod(api, ns, name, timeout=REQUEST_TIMEOUT)
    except ApiException as exc:
        if exc.status == 404:
            return 0
        raise
    if not is_node_shell(found):
        return 0  # not ours: never delete it
    uid = (found.get("metadata") or {}).get("uid")
    if not uid:  # without a uid the precondition can't protect against a replacement
        return 0
    try:
        await read_json(
            CoreV1Api(api).delete_namespaced_pod(
                name,
                ns,
                body={"preconditions": {"uid": uid}},
                _preload_content=False,
                _request_timeout=REQUEST_TIMEOUT,
            )
        )
    except ApiException as exc:
        if exc.status == 404:
            return 0
        raise
    return 1


def failure_words(exc: BaseException) -> str:
    """The exception's type, and the HTTP status when the API answered with one."""
    status = getattr(exc, "status", None)
    return f"{type(exc).__name__} {status}" if isinstance(status, int) else type(exc).__name__


async def _delete_quietly(api: ApiClient, ns: str, name: str) -> None:
    try:
        await delete_node_shell_pod(api, ns, name)
    except Exception as exc:  # noqa: BLE001 (it stops by itself after the deadline anyway)
        log.warning("Could not delete node-shell pod %s/%s (%s)", ns, name, failure_words(exc))


def _timeout(timeout: float | None) -> float:
    return START_SECONDS if timeout is None else timeout
