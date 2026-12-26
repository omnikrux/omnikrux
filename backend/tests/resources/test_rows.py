import pytest

from omnikrux.resources.rows import pod_row, pod_status


def pod(phase="Running", statuses=(), init=(), deleting=False, reason=None):
    md = {
        "uid": "u1",
        "name": "p",
        "namespace": "ns",
        "creationTimestamp": "2026-11-06T10:00:00Z",
        "resourceVersion": "812",
    }
    if deleting:
        md["deletionTimestamp"] = "2026-11-06T11:00:00Z"
    st = {"phase": phase, "containerStatuses": list(statuses), "initContainerStatuses": list(init)}
    if reason:
        st["reason"] = reason
    return {"metadata": md, "spec": {"nodeName": "n1"}, "status": st}


def c(ready=True, restarts=0, waiting=None, terminated=None, last_finished=None):
    state = (
        {"waiting": {"reason": waiting}}
        if waiting
        else {"terminated": {"reason": terminated, "exitCode": 1}}
        if terminated
        else {"running": {}}
    )
    last = (
        {"terminated": {"reason": "OOMKilled", "exitCode": 137, "finishedAt": last_finished}}
        if last_finished
        else {}
    )
    return {
        "name": "c",
        "ready": ready,
        "restartCount": restarts,
        "state": state,
        "lastState": last,
    }


@pytest.mark.parametrize(
    "p,expected",
    [
        (pod(statuses=[c()]), ("Running", "ok")),
        (pod(statuses=[c(ready=False)]), ("Not ready", "warn")),
        (pod(statuses=[c(ready=False, waiting="CrashLoopBackOff")]), ("CrashLoopBackOff", "bad")),
        (pod(statuses=[c(ready=False, waiting="ImagePullBackOff")]), ("ImagePullBackOff", "bad")),
        (
            pod("Pending", statuses=[c(ready=False, waiting="ContainerCreating")]),
            ("ContainerCreating", "warn"),
        ),
        (pod("Pending"), ("Pending", "warn")),
        (pod("Succeeded"), ("Completed", "done")),
        (pod("Failed", reason="Evicted"), ("Evicted", "bad")),
        (pod(statuses=[c()], deleting=True), ("Terminating", "warn")),
        (
            pod("Pending", init=[c(ready=False, waiting="CrashLoopBackOff")]),
            ("Init:CrashLoopBackOff", "bad"),
        ),
        (pod(statuses=[c(ready=False, terminated="OOMKilled")]), ("OOMKilled", "bad")),
    ],
)
def test_pod_status(p, expected):
    assert pod_status(p) == expected


def test_pod_row_columns():
    r = pod_row(
        pod(
            statuses=[
                c(
                    restarts=14,
                    ready=False,
                    waiting="CrashLoopBackOff",
                    last_finished="2026-11-06T14:04:14Z",
                ),
                c(),
            ]
        ),
        "cl1",
    )
    assert (r.uid, r.cluster_id, r.kind, r.namespace, r.name) == ("u1", "cl1", "Pod", "ns", "p")
    assert r.columns["ready"] == "1/2" and r.columns["restarts"] == 14
    assert r.columns["node"] == "n1" and r.columns["last_restart_at"] == "2026-11-06T14:04:14Z"
    assert r.columns["resource_version"] == "812"


def test_pod_row_tolerates_missing_fields():
    r = pod_row({"metadata": {"uid": "u2", "name": "bare"}}, "cl1")
    assert r.namespace is None and r.created_at is None
    assert r.columns["ready"] == "0/0" and r.columns["restarts"] == 0
    assert r.columns["node"] is None and r.columns["last_restart_at"] is None
    assert r.columns["status"] == "Unknown" and r.columns["resource_version"] is None


def test_pod_row_created_at_is_aware_utc():
    assert pod_row(pod(), "cl1").created_at.utcoffset().total_seconds() == 0


def test_pod_row_null_restart_count():
    r = pod_row(pod(statuses=[{**c(), "restartCount": None}, c(restarts=2)]), "cl1")
    assert r.columns["restarts"] == 2


def test_pod_row_sums_restarts_and_picks_latest_restart():
    r = pod_row(
        pod(
            statuses=[
                c(restarts=3, last_finished="2026-11-06T14:04:14Z"),
                c(restarts=4, last_finished="2026-11-06T09:00:00Z"),
            ]
        ),
        "cl1",
    )
    assert r.columns["restarts"] == 7
    assert r.columns["last_restart_at"] == "2026-11-06T14:04:14Z"


def test_pod_row_requests_limits_labels_images():
    p = pod(statuses=[c()])
    p["metadata"]["labels"] = {"app": "web"}
    p["spec"]["containers"] = [
        {
            "name": "a",
            "image": "nginx:1",
            "resources": {
                "requests": {"cpu": "250m", "memory": "64Mi"},
                "limits": {"cpu": "500m", "memory": "128Mi"},
            },
        },
        {
            "name": "b",
            "image": "busybox",
            "resources": {"requests": {"cpu": "0.5"}, "limits": {"cpu": "1"}},
        },
    ]
    p["spec"]["initContainers"] = [
        {"name": "i", "image": "init", "resources": {"requests": {"cpu": "4"}}}
    ]
    row = pod_row(p, "c1")
    assert row.labels == {"app": "web"}
    assert row.columns["images"] == ["nginx:1", "busybox"]
    assert row.columns["cpu_request_m"] == 750 and row.columns["cpu_limit_m"] == 1500
    assert row.columns["memory_request_b"] == 64 * 2**20
    assert row.columns["memory_limit_b"] is None  # container b has no memory limit
    p["spec"]["containers"][1]["resources"]["limits"]["memory"] = "128Mi"
    assert pod_row(p, "c1").columns["memory_limit_b"] == 256 * 2**20
    bare = pod_row(pod(), "c1")
    assert bare.columns["cpu_request_m"] == 0 and bare.columns["cpu_limit_m"] is None
    assert bare.columns["images"] == []


def test_pod_row_unreadable_quantities_are_none_not_zero():
    p = pod()
    p["spec"]["containers"] = [
        {
            "name": "a",
            "image": "x",
            "resources": {"requests": {"cpu": "1e999999999", "memory": "junk"}},
        },
        {"name": "b", "image": "y", "resources": {"requests": {"cpu": "100m", "memory": "1Mi"}}},
    ]
    row = pod_row(p, "c1")
    assert row.columns["cpu_request_m"] is None and row.columns["memory_request_b"] is None
    assert row.columns["images"] == ["x", "y"]


def test_node_row_survives_an_absurd_allocatable():
    from omnikrux.resources.kind_rows import node_row

    n = {"metadata": {"name": "n"}, "status": {"allocatable": {"cpu": "1e999999999", "pods": "x"}}}
    row = node_row(n, "c1")
    assert row.columns["allocatable_cpu_m"] is None and row.columns["allocatable_pods"] is None


def states_for(containers, statuses=(), init_containers=(), init_statuses=()):
    p = pod(statuses=statuses, init=init_statuses)
    p["spec"]["containers"] = containers
    p["spec"]["initContainers"] = init_containers
    return pod_row(p, "c1").columns["containers"]


def test_container_states_ready_running_waiting():
    assert states_for(
        [{"name": "ready"}, {"name": "starting"}, {"name": "creating"}],
        [
            {**c(waiting="ContainerCreating"), "name": "creating"},
            {**c(), "name": "ready"},
            {**c(ready=False), "name": "starting"},
        ],
    ) == [
        {"name": "ready", "init": False, "state": "ready", "reason": None, "restarts": 0},
        {"name": "starting", "init": False, "state": "running", "reason": None, "restarts": 0},
        {
            "name": "creating",
            "init": False,
            "state": "waiting",
            "reason": "ContainerCreating",
            "restarts": 0,
        },
    ]


@pytest.mark.parametrize(
    "state,reason",
    [
        ({"waiting": {"reason": "CrashLoopBackOff"}}, "CrashLoopBackOff"),
        ({"waiting": {"reason": "ErrImagePull"}}, "ErrImagePull"),
        ({"terminated": {"reason": "OOMKilled", "exitCode": 137}}, "OOMKilled"),
        ({"terminated": {"exitCode": 2}}, "Exit code 2"),
    ],
)
def test_container_states_failing_reasons(state, reason):
    assert states_for([{"name": "app"}], [{"name": "app", "state": state}]) == [
        {"name": "app", "init": False, "state": "failing", "reason": reason, "restarts": 0}
    ]


@pytest.mark.parametrize("reason,expected", [(None, "Completed"), ("Succeeded", "Succeeded")])
def test_container_states_done_is_exit_zero(reason, expected):
    p = pod(
        "Succeeded",
        statuses=[{"name": "job", "state": {"terminated": {"exitCode": 0, "reason": reason}}}],
    )
    p["spec"]["containers"] = [{"name": "job"}]
    assert pod_row(p, "c1").columns["containers"] == [
        {"name": "job", "init": False, "state": "done", "reason": expected, "restarts": 0}
    ]


def test_init_containers_only_while_running_or_failing():
    assert states_for(
        [{"name": "app"}],
        [{**c(), "name": "app"}],
        [{"name": name} for name in ["finished", "running", "crashing", "pending", "absent"]],
        [
            {"name": "finished", "state": {"terminated": {"exitCode": 0}}},
            {**c(), "name": "running"},
            {**c(waiting="CrashLoopBackOff"), "name": "crashing"},
            {**c(waiting="PodInitializing"), "name": "pending"},
        ],
    ) == [
        {"name": "running", "init": True, "state": "running", "reason": None, "restarts": 0},
        {
            "name": "crashing",
            "init": True,
            "state": "failing",
            "reason": "CrashLoopBackOff",
            "restarts": 0,
        },
        {"name": "app", "init": False, "state": "ready", "reason": None, "restarts": 0},
    ]


@pytest.mark.parametrize(
    "status,expected,reason",
    [
        (c(), "ready", None),
        (c(ready=False), "running", None),
        (c(waiting="ContainerCreating"), "waiting", "ContainerCreating"),
        (c(waiting="CrashLoopBackOff"), "failing", "CrashLoopBackOff"),
        ({"state": {"terminated": {"exitCode": 0}}}, "done", "Completed"),
    ],
)
def test_native_sidecar_init_states_are_retained(status, expected, reason):
    assert states_for(
        [],
        init_containers=[{"name": "sidecar", "restartPolicy": "Always"}],
        init_statuses=[{**status, "name": "sidecar"}],
    ) == [{"name": "sidecar", "init": True, "state": expected, "reason": reason, "restarts": 0}]


def test_container_states_without_statuses_are_waiting():
    assert states_for([{"name": "a"}, {"name": "b"}]) == [
        {"name": "a", "init": False, "state": "waiting", "reason": None, "restarts": 0},
        {"name": "b", "init": False, "state": "waiting", "reason": None, "restarts": 0},
    ]


def test_container_restarts_are_per_container():
    assert states_for(
        [{"name": "a"}, {"name": "b"}],
        [{**c(restarts=3), "name": "b"}, {**c(restarts=7), "name": "a"}],
    ) == [
        {"name": "a", "init": False, "state": "ready", "reason": None, "restarts": 7},
        {"name": "b", "init": False, "state": "ready", "reason": None, "restarts": 3},
    ]


def test_ephemeral_and_unmatched_statuses_are_excluded():
    p = pod(statuses=[{**c(), "name": "removed"}])
    p["spec"]["containers"] = [{"name": "app"}]
    p["spec"]["ephemeralContainers"] = [{"name": "debug"}]
    p["status"]["ephemeralContainerStatuses"] = [{**c(), "name": "debug"}]
    assert pod_row(p, "c1").columns["containers"] == [
        {"name": "app", "init": False, "state": "waiting", "reason": None, "restarts": 0}
    ]


def test_pod_with_a_finished_container_and_a_running_one_is_running():
    done = {"state": {"terminated": {"reason": "Completed", "exitCode": 0}}, "ready": False}
    assert pod_status(pod("Running", [c(), done])) == ("Running", "ok")
    assert pod_status(pod("Running", [done]))[0] == "Completed"


def test_parse_ts_naive_is_utc():
    from datetime import UTC, datetime

    from omnikrux.resources.rows import parse_ts

    assert parse_ts("2024-01-01") == datetime(2024, 1, 1, tzinfo=UTC)
    assert parse_ts("2024-01-01T10:00:00+02:00") == datetime(2024, 1, 1, 8, 0, tzinfo=UTC)


def test_pending_pod_says_why_it_has_no_node():
    pod = {
        "metadata": {"name": "p", "uid": "u", "namespace": "n"},
        "status": {
            "phase": "Pending",
            "conditions": [
                {
                    "type": "PodScheduled",
                    "status": "False",
                    "reason": "Unschedulable",
                    "message": "0/1 nodes are available: 1 Too many pods.",
                }
            ],
        },
    }
    cols = pod_row(pod, "c").columns
    assert cols["status_reason"] == "too many pods"
    assert "Too many pods" in cols["status_title"]
    pod["status"]["phase"] = "Running"
    assert "status_reason" not in pod_row(pod, "c").columns


def test_mixed_scheduler_message_is_not_called_too_many_pods():
    pod = {
        "metadata": {"name": "p", "uid": "u", "namespace": "n"},
        "status": {
            "phase": "Pending",
            "conditions": [
                {
                    "type": "PodScheduled",
                    "status": "False",
                    "reason": "Unschedulable",
                    "message": "0/3 nodes are available: 1 Too many pods, 2 node(s) had untolerated taint.",
                }
            ],
        },
    }
    assert pod_row(pod, "c").columns["status_reason"] == "no node fits"


def test_scheduling_gate_has_its_own_words():
    pod = {
        "metadata": {"name": "p", "uid": "u", "namespace": "n"},
        "status": {
            "phase": "Pending",
            "conditions": [
                {
                    "type": "PodScheduled",
                    "status": "False",
                    "reason": "SchedulingGated",
                    "message": "Scheduling is blocked due to non-empty scheduling gates",
                }
            ],
        },
    }
    assert pod_row(pod, "c").columns["status_reason"] == "held by a scheduling gate"


def test_a_pod_that_has_not_started_says_zero_of_its_containers_not_zero_of_zero():
    pod = {
        "metadata": {"name": "p", "namespace": "ns"},
        "spec": {"containers": [{"name": "a"}, {"name": "b"}]},
        "status": {"phase": "Pending"},
    }
    assert pod_row(pod, "c1").columns["ready"] == "0/2"


def _with_sidecar(phase, app, sidecar):
    obj = pod(phase, [app], init=[{"name": "mesh", **sidecar}])
    obj["spec"]["containers"] = [{"name": "app"}]
    obj["spec"]["initContainers"] = [{"name": "mesh", "restartPolicy": "Always"}]
    return obj


def test_a_finished_job_is_completed_whatever_its_sidecar_ended_with():
    done = {"state": {"terminated": {"exitCode": 0, "reason": "Completed"}}}
    killed = {"state": {"terminated": {"exitCode": 143, "reason": "Error"}}}
    columns = pod_row(_with_sidecar("Succeeded", done, killed), "c").columns
    assert (columns["status"], columns["status_class"]) == ("Completed", "done")


def test_a_sidecar_that_is_not_ready_counts():
    running = {"state": {"running": {}}}
    columns = pod_row(
        _with_sidecar(
            "Running",
            {"ready": True, "restartCount": 0, **running},
            {"ready": False, "restartCount": 7, **running},
        ),
        "c",
    ).columns
    assert (columns["status"], columns["status_class"]) == ("Not ready", "warn")
    assert (columns["ready"], columns["restarts"]) == ("1/2", 7)


def test_pod_row_counts_sidecars_and_names_the_workload():
    p = pod()
    p["spec"]["containers"] = [
        {"name": "a", "image": "x", "resources": {"requests": {"cpu": "100m"}}}
    ]
    p["spec"]["initContainers"] = [
        {"name": "s", "restartPolicy": "Always", "resources": {"requests": {"cpu": "50m"}}},
        {"name": "i", "resources": {"requests": {"cpu": "4"}}},
    ]
    assert pod_row(p, "c1").columns["cpu_request_m"] == 150

    def workload(kind, name, labels=None):
        p["metadata"]["labels"] = labels or {}
        p["metadata"]["ownerReferences"] = [{"kind": kind, "name": name, "controller": True}]
        columns = pod_row(p, "c1").columns
        return columns["workload_kind"], columns["workload"]

    hashed = {"pod-template-hash": "7f9"}
    assert workload("ReplicaSet", "web-7f9", hashed) == ("Deployment", "web")
    assert workload("ReplicaSet", "lone") == ("ReplicaSet", "lone")
    assert workload("StatefulSet", "db") == ("StatefulSet", "db")
    assert workload("Node", "n1") == ("Pod", "p")
    assert pod_row(pod(), "c1").columns["workload"] == "p"
    assert not pod_row(pod(), "c1").columns["finished"]
    assert pod_row(pod(phase="Succeeded"), "c1").columns["finished"]
