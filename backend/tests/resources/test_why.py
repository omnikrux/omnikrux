import pytest

from omnikrux.resources.why import why_pod


def pod(state=None, *, last=None, ready=False, restarts=0, phase="Running", init=False,
        sidecar=False, limits=None, conditions=None):  # fmt: skip
    cs = {"name": "api", "ready": ready, "restartCount": restarts, "state": state or {}}
    if last:
        cs["lastState"] = {"terminated": last}
    container = {"name": "api", "image": "nginx:nope"}
    if limits:
        container["resources"] = {"limits": limits}
    if sidecar:
        container["restartPolicy"] = "Always"
    key, spec_key = (
        ("initContainerStatuses", "initContainers")
        if init or sidecar
        else ("containerStatuses", "containers")
    )
    return {
        "spec": {spec_key: [container]},
        "status": {"phase": phase, key: [cs], "conditions": conditions or []},
    }


def waiting(reason, message=""):
    return {"waiting": {"reason": reason, "message": message}}


def ended(code, reason="Error"):
    return {
        "exitCode": code,
        "reason": reason,
        "startedAt": "2026-12-26T10:00:00Z",
        "finishedAt": "2026-12-26T10:00:04Z",
    }


def event(reason, message, container="api"):
    return {
        "reason": reason,
        "message": message,
        "involvedObject": {"fieldPath": f"spec.containers{{{container}}}"},
    }


@pytest.mark.parametrize(
    ("message", "key"),
    [
        ("failed to pull and unpack image: nginx:nope: not found", "image_not_found"),
        ("pull access denied, authorization failed", "image_access"),
        ('Back-off pulling image "nginx:nope"', "image_pull"),
    ],
)
def test_image(message, key):
    why = why_pod(pod(waiting("ErrImagePull", message), phase="Pending"), [])
    assert why.key == key and "nginx:nope" in why.sentence


def test_image_event_says_more_than_the_backoff():
    events = [event("Failed", 'Failed to pull image "nginx:nope": not found')]
    found = why_pod(pod(waiting("ImagePullBackOff"), phase="Pending"), events)
    assert found.key == "image_not_found"


def test_crash():
    why = why_pod(pod(waiting("CrashLoopBackOff"), last=ended(1), restarts=3), [])
    assert (why.key, why.log, why.container) == ("crash", "previous", "api")
    assert "exit code 1 (the program reported an error) about 4 seconds" in why.sentence


def test_unknown_exit_code_is_not_explained():
    why = why_pod(pod(waiting("CrashLoopBackOff"), last=ended(42), restarts=1), [])
    assert "exit code 42 about" in why.sentence


def test_failed_once_reads_the_current_log():
    why = why_pod(pod({"terminated": ended(2)}, phase="Failed"), [])
    assert why.log == "current" and "keeps" not in why.sentence


def test_out_of_memory():
    state = pod(
        waiting("CrashLoopBackOff"),
        last=ended(137, "OOMKilled"),
        restarts=2,
        limits={"memory": "64Mi"},
    )
    why = why_pod(state, [])
    assert why.key == "oom" and "64Mi" in why.sentence


def test_ready_check_with_its_message():
    events = [event("Unhealthy", "Readiness probe failed: HTTP probe failed with statuscode: 500")]
    why = why_pod(pod({"running": {}}), events)
    assert why.key == "ready_check"
    assert why.sentence.endswith("HTTP probe failed with statuscode: 500.")
    assert why_pod(pod({"running": {}}), []) is None  # the list has no events: plain status


def test_live_check():
    events = [
        event("Unhealthy", "Liveness probe failed: connection refused"),
        event("Killing", "Container api failed liveness probe, will be restarted"),
    ]
    why = why_pod(pod(waiting("CrashLoopBackOff"), last=ended(137), restarts=4), events)
    assert why.key == "live_check" and "connection refused" in why.sentence


def test_no_room():
    condition = {
        "type": "PodScheduled",
        "status": "False",
        "reason": "Unschedulable",
        "message": "0/1 nodes are available: 1 Insufficient cpu, 1 Insufficient memory.",
    }
    why = why_pod(pod(phase="Pending", conditions=[condition]), [])
    assert why.key == "no_room" and "cpu and memory" in why.sentence


@pytest.mark.parametrize(
    ("message", "words"),
    [
        ('configmap "app-cfg" not found', "ConfigMap app-cfg"),
        ('secret "db" not found', "Secret db"),
        ("couldn't find key port in ConfigMap demo/app", "no key port"),
    ],
)
def test_missing_config(message, words):
    why = why_pod(pod(waiting("CreateContainerConfigError", message), phase="Pending"), [])
    assert why.key == "missing_config" and words in why.sentence


def test_missing_volume_from_an_event_only_while_pending():
    events = [
        event("FailedMount", 'MountVolume.SetUp failed for volume "v" : secret "x" not found')
    ]
    stuck = pod(waiting("ContainerCreating"), phase="Pending")
    assert "Secret x" in why_pod(stuck, events).sentence
    assert why_pod(pod({"running": {}}, ready=True), events) is None


def test_evicted():
    evicted = {"status": {"phase": "Failed", "reason": "Evicted", "message": "low on memory"}}
    assert why_pod(evicted, []).sentence == "The node evicted this Pod: low on memory."


def test_init_and_sidecar():
    crashed = {"last": ended(1), "restarts": 1}
    init = why_pod(pod(waiting("CrashLoopBackOff"), init=True, **crashed), [])
    assert init.key == "init_failed" and init.sentence.startswith("Init container api")
    side = why_pod(pod(waiting("CrashLoopBackOff"), sidecar=True, **crashed), [])
    assert side.key == "sidecar_failed" and side.sentence.startswith("Sidecar api")


def test_no_rule_says_what_kubernetes_says():
    why = why_pod(pod(waiting("SomethingNew", "the thing broke"), phase="Pending"), [])
    assert why.sentence == "Container api: Kubernetes says SomethingNew: the thing broke."
    assert why_pod(pod(waiting("ContainerCreating"), phase="Pending"), []) is None


def test_healthy_and_done_say_nothing():
    assert why_pod(pod({"running": {}}, ready=True, last=ended(1), restarts=2), []) is None
    assert why_pod(pod({"terminated": ended(0, "Completed")}, phase="Succeeded"), []) is None


def test_a_pod_being_deleted_says_nothing():
    going = pod({"terminated": ended(137)})
    going["metadata"] = {"deletionTimestamp": "2026-12-26T10:00:00Z"}
    assert why_pod(going, []) is None


def test_an_old_probe_failure_does_not_take_the_blame_for_a_crash():
    crashed = pod(waiting("CrashLoopBackOff"), last=ended(1), restarts=3)
    events = [event("Unhealthy", "Liveness probe failed: connection refused")]
    assert why_pod(crashed, events).key == "crash"


def test_a_deadline_is_said_before_the_exit_code():
    late = pod({"terminated": ended(137)}, phase="Failed")
    late["status"]["reason"] = "DeadlineExceeded"
    assert why_pod(late, []).sentence == "Kubernetes says: DeadlineExceeded."


def test_an_extended_resource_keeps_its_whole_name():
    full = {"status": {"phase": "Pending", "conditions": [{
        "type": "PodScheduled", "status": "False",
        "message": "0/1 nodes are available: 1 Insufficient nvidia.com/gpu.",
    }]}}  # fmt: skip
    assert why_pod(full, []).label == "no room: nvidia.com/gpu"
