import json

from omnikrux.resources.describe import Link, describe_pod


def oom_pod() -> dict:
    return {
        "metadata": {
            "name": "oom",
            "namespace": "demo",
            "uid": "u-oom",
            "resourceVersion": "77",
            "labels": {"app": "oom"},
            "annotations": {"note": "x"},
            "ownerReferences": [
                {"kind": "Node", "name": "not-the-controller"},
                {"kind": "ReplicaSet", "name": "oom-5d4f", "controller": True},
            ],
        },
        "spec": {
            "nodeName": "kind-control-plane",
            "serviceAccountName": "default",
            "containers": [
                {
                    "name": "app",
                    "image": "busybox:1.36",
                    "resources": {
                        "requests": {"memory": "16Mi", "cpu": "10m"},
                        "limits": {"memory": "32Mi"},
                    },
                    "ports": [{"containerPort": 8080}, {"containerPort": 53, "protocol": "UDP"}],
                    "livenessProbe": {"httpGet": {"path": "/healthz", "port": 8080}},
                    "readinessProbe": {"tcpSocket": {"port": 8080}, "periodSeconds": 5},
                    "startupProbe": {"exec": {"command": ["cat", "/tmp/ready"]}},
                    "volumeMounts": [
                        {"name": "data", "mountPath": "/data"},
                        {"name": "token", "mountPath": "/var/run/token", "readOnly": True},
                    ],
                }
            ],
        },
        "status": {
            "phase": "Running",
            "podIP": "10.244.0.7",
            "hostIP": "172.18.0.2",
            "qosClass": "Burstable",
            "startTime": "2026-11-06T10:00:00Z",
            "conditions": [
                {"type": "Ready", "status": "False", "reason": "ContainersNotReady"},
                {"type": "PodScheduled", "status": "True"},
            ],
            "containerStatuses": [
                {
                    "name": "app",
                    "ready": False,
                    "restartCount": 4,
                    "state": {"waiting": {"reason": "CrashLoopBackOff"}},
                    "lastState": {
                        "terminated": {
                            "reason": "OOMKilled",
                            "exitCode": 137,
                            "finishedAt": "2026-11-06T10:05:00Z",
                        }
                    },
                }
            ],
        },
    }


def test_old_oom_not_limit_hit():
    [c] = describe_pod(oom_pod(), []).containers  # killed in 2026-11, long ago
    assert c.limit_hit == []


def test_oomkilled_last_state_and_limit_hit():
    from datetime import UTC, datetime

    pod = oom_pod()
    last = pod["status"]["containerStatuses"][0]["lastState"]["terminated"]
    last["finishedAt"] = datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
    d = describe_pod(pod, [])
    [c] = d.containers
    assert c.last_state == "Terminated: OOMKilled (exit 137)"
    assert c.limit_hit == ["memory"]
    assert c.requests == {"memory": "16Mi", "cpu": "10m"} and c.limits == {"memory": "32Mi"}
    assert c.restarts == 4 and c.ready is False and c.image == "busybox:1.36"
    assert c.ports == ["8080/TCP", "53/UDP"]
    assert c.probes == {
        "liveness": "GET :8080/healthz every 10s",
        "readiness": "TCP :8080 every 5s",
        "startup": "exec cat /tmp/ready every 10s",
    }
    assert c.mounts == ["/data from data", "/var/run/token from token (ro)"]
    p = d.pod
    assert (p.name, p.namespace, p.status, p.status_class) == (
        "oom",
        "demo",
        "CrashLoopBackOff",
        "bad",
    )
    assert (p.node, p.pod_ip, p.host_ip, p.qos, p.service_account) == (
        "kind-control-plane",
        "10.244.0.7",
        "172.18.0.2",
        "Burstable",
        "default",
    )
    assert p.owner is not None and (p.owner.kind, p.owner.name) == ("ReplicaSet", "oom-5d4f")
    assert p.started_at == "2026-11-06T10:00:00Z" and p.resource_version == "77"
    assert [(x.type, x.status, x.reason) for x in d.conditions] == [
        ("Ready", "False", "ContainersNotReady"),
        ("PodScheduled", "True", None),
    ]
    assert d.labels == {"app": "oom"} and d.annotations == {"note": "x"}


def test_waiting_crashloop_state_text():
    [c] = describe_pod(oom_pod(), []).containers
    assert (c.state, c.state_class) == ("Waiting: CrashLoopBackOff", "bad")

    pod = oom_pod()
    status = pod["status"]["containerStatuses"][0]
    status["state"] = {"running": {"startedAt": "2026-11-06T10:06:00Z"}}
    status["ready"] = True
    [c] = describe_pod(pod, []).containers
    assert (c.state, c.state_class) == ("Running", "ok")

    status["state"] = {"terminated": {"reason": "Error", "exitCode": 1}}
    [c] = describe_pod(pod, []).containers
    assert (c.state, c.state_class) == ("Terminated: Error (exit 1)", "bad")

    status["state"] = {"waiting": {"reason": "ContainerCreating"}}
    [c] = describe_pod(pod, []).containers
    assert (c.state, c.state_class) == ("Waiting: ContainerCreating", "warn")


def test_environment_declarations_serialize_without_secret_values():
    pod = oom_pod()
    pod["spec"]["containers"][0]["env"] = [
        {"name": "MODE", "value": "fast"},
        {"name": "EMPTY", "value": ""},
        {"name": "UNEXPANDED", "value": "$(MODE)/data"},
        {
            "name": "DB_PASSWORD",
            "value": "hunter2",  # A malformed reference must still omit the value.
            "valueFrom": {"secretKeyRef": {"name": "db", "key": "password"}},
        },
        {
            "name": "LEVEL",
            "valueFrom": {"configMapKeyRef": {"name": "payments-config", "key": "level"}},
        },
        {"name": "NODE", "valueFrom": {"fieldRef": {"fieldPath": "spec.nodeName"}}},
        {"name": "POD_NAMESPACE", "valueFrom": {"fieldRef": {"fieldPath": "metadata.namespace"}}},
        {"name": "MEM", "valueFrom": {"resourceFieldRef": {"resource": "limits.memory"}}},
    ]
    pod["spec"]["containers"][0]["envFrom"] = [
        {"secretRef": {"name": "api-keys"}},
        {"prefix": "APP_", "configMapRef": {"name": "settings"}},
    ]
    [c] = describe_pod(pod, []).containers
    assert [(e.name, e.value, e.source) for e in c.env] == [
        ("MODE", "fast", None),
        ("EMPTY", "", None),
        ("UNEXPANDED", "$(MODE)/data", None),
        ("DB_PASSWORD", None, "Secret db key password"),
        ("LEVEL", None, "ConfigMap payments-config key level"),
        ("NODE", None, "Field spec.nodeName"),
        ("POD_NAMESPACE", "demo", "Field metadata.namespace"),
        ("MEM", None, "Resource limits.memory"),
        ("(all keys)", None, "Secret api-keys"),
        ("(all keys)", None, "ConfigMap settings (prefix APP_)"),
    ]
    assert "hunter2" not in json.dumps(describe_pod(pod, []).model_dump())


def test_namespace_field_ref_stays_source_only_when_namespace_is_missing():
    pod = oom_pod()
    del pod["metadata"]["namespace"]
    pod["spec"]["containers"][0]["env"] = [
        {"name": "POD_NAMESPACE", "valueFrom": {"fieldRef": {"fieldPath": "metadata.namespace"}}},
    ]
    [entry] = describe_pod(pod, []).containers[0].env
    assert (entry.value, entry.source, entry.link) == (None, "Field metadata.namespace", None)


def event(reason, count=None, *, type_="Warning", message="Back-off restarting", **extra):
    ev = {
        "type": type_,
        "reason": reason,
        "message": message,
        "involvedObject": {"uid": "u-oom"},
        **extra,
    }
    if count is not None:
        ev["count"] = count
    return ev


def test_events_grouped_warnings_first():
    events = [
        event("Pulled", 1, type_="Normal", message="pulled", lastTimestamp="2026-11-06T10:09:00Z"),
        event("BackOff", 20, lastTimestamp="2026-11-06T10:01:00Z"),
        event("BackOff", 30, lastTimestamp="2026-11-06T10:03:00Z"),
        event(
            "BackOff",
            series={"count": 8, "lastObservedTime": "2026-11-06T10:04:00.000000Z"},
            eventTime="2026-11-06T10:00:00.000000Z",
        ),
        event("Failed", message="other", lastTimestamp="2026-11-06T10:02:00Z"),
        event("Scheduled", type_="Normal", message="assigned", eventTime="2026-11-06T09:59:00Z"),
    ]
    out = describe_pod(oom_pod(), events).events
    assert [(e.type, e.reason, e.count, e.last_seen) for e in out] == [
        ("Warning", "BackOff", 58, "2026-11-06T10:04:00.000000Z"),
        ("Warning", "Failed", 1, "2026-11-06T10:02:00Z"),
        ("Normal", "Pulled", 1, "2026-11-06T10:09:00Z"),
        ("Normal", "Scheduled", 1, "2026-11-06T09:59:00Z"),
    ]
    assert out[0].message == "Back-off restarting"


def test_init_and_ephemeral_containers_listed():
    pod = oom_pod()
    pod["spec"]["initContainers"] = [
        {"name": "migrate", "image": "migrate:1", "env": [{"name": "INIT", "value": "1"}]},
    ]
    pod["spec"]["ephemeralContainers"] = [
        {
            "name": "debugger-abc",
            "image": "busybox:1.36",
            "env": [{"name": "DEBUG", "value": "on"}],
        },
    ]
    pod["status"]["initContainerStatuses"] = [
        {
            "name": "migrate",
            "ready": True,
            "restartCount": 0,
            "state": {"terminated": {"reason": "Completed", "exitCode": 0}},
        }
    ]
    pod["status"]["ephemeralContainerStatuses"] = [
        {"name": "debugger-abc", "state": {"running": {}}, "ready": False, "restartCount": 0}
    ]
    d = describe_pod(pod, [])
    assert [c.name for c in d.containers] == ["app"]
    assert d.containers[0].env == []
    [init] = d.init_containers
    assert (init.name, init.image, init.state, init.state_class) == (
        "migrate",
        "migrate:1",
        "Terminated: Completed (exit 0)",
        "done",
    )
    assert [(e.name, e.value) for e in init.env] == [("INIT", "1")]
    [eph] = d.ephemeral_containers
    assert (eph.name, eph.image, eph.state) == ("debugger-abc", "busybox:1.36", "Running")
    assert [(e.name, e.value) for e in eph.env] == [("DEBUG", "on")]


def test_missing_fields_do_not_crash():
    d = describe_pod({}, [{}])
    assert d.pod.name == "" and d.pod.resource_version == ""
    assert d.pod.owner is None and d.pod.node is None and d.pod.started_at is None
    assert d.containers == d.init_containers == d.ephemeral_containers == []
    assert d.conditions == [] and d.labels == {} and d.annotations == {}
    assert [(e.type, e.reason, e.count, e.last_seen) for e in d.events] == [("Normal", "", 1, None)]

    bare = {"metadata": {"name": "p"}, "spec": {"containers": [{"name": "c"}]}, "status": None}
    [c] = describe_pod(bare, []).containers
    assert (c.name, c.image, c.state, c.ready, c.restarts) == ("c", "", "Waiting", False, 0)
    assert c.last_state is None and c.last_finished_at is None and c.limit_hit == []
    assert c.requests == c.limits == {} and c.ports == [] and c.probes == {}
    assert c.env == [] and c.mounts == []


def test_running_ephemeral_container_is_ok_though_never_ready():
    pod = oom_pod()
    pod["spec"]["ephemeralContainers"] = [{"name": "debug-abcde", "image": "busybox:1.36"}]
    pod["status"]["ephemeralContainerStatuses"] = [
        {"name": "debug-abcde", "state": {"running": {}}, "ready": False, "restartCount": 0}
    ]
    [eph] = describe_pod(pod, []).ephemeral_containers
    assert (eph.state, eph.state_class) == ("Running", "ok")


def test_terminated_without_reason_invents_none():
    pod = oom_pod()
    status = pod["status"]["containerStatuses"][0]
    status["state"] = {"terminated": {"exitCode": 2}}
    status["lastState"] = {"terminated": {"exitCode": 0}}
    [c] = describe_pod(pod, []).containers
    assert (c.state, c.state_class) == ("Terminated (exit 2)", "bad")
    assert c.last_state == "Terminated (exit 0)"

    status["state"] = {"terminated": {}}
    [c] = describe_pod(pod, []).containers
    assert c.state == "Terminated"


def linked_pod() -> dict:
    pod = oom_pod()
    pod["metadata"]["ownerReferences"] = [
        {"apiVersion": "apps/v1", "kind": "ReplicaSet", "name": "oom-5d4f", "controller": True}
    ]
    container = pod["spec"]["containers"][0]
    container["env"] = [
        {"name": "PLAIN", "value": "x"},
        {"name": "DB_PASSWORD", "valueFrom": {"secretKeyRef": {"name": "db", "key": "password"}}},
        {"name": "MODE", "valueFrom": {"configMapKeyRef": {"name": "settings", "key": "mode"}}},
        {"name": "POD_IP", "valueFrom": {"fieldRef": {"fieldPath": "status.podIP"}}},
    ]
    container["envFrom"] = [
        {"secretRef": {"name": "api-keys"}},
        {"configMapRef": {"name": "common"}},
    ]
    pod["spec"]["volumes"] = [
        {"name": "data", "persistentVolumeClaim": {"claimName": "data-oom"}},
        {"name": "token", "secret": {"secretName": "token"}},
        {"name": "conf", "configMap": {"name": "settings"}},
        {"name": "scratch", "emptyDir": {}},
    ]
    return pod


def test_pod_describe_links_owner_env_sources_volumes():
    d = describe_pod(linked_pod(), [])

    assert d.pod.owner.link == Link(kind_key="replicasets.apps", namespace="demo", name="oom-5d4f")
    assert d.pod.node_link == Link(kind_key="nodes", namespace=None, name="kind-control-plane")
    assert d.pod.service_account_link == Link(
        kind_key="serviceaccounts", namespace="demo", name="default"
    )
    assert [(e.name, e.value, e.link) for e in d.containers[0].env] == [
        ("PLAIN", "x", None),
        ("DB_PASSWORD", None, Link(kind_key="secrets", namespace="demo", name="db")),
        ("MODE", None, Link(kind_key="configmaps", namespace="demo", name="settings")),
        ("POD_IP", None, None),
        ("(all keys)", None, Link(kind_key="secrets", namespace="demo", name="api-keys")),
        ("(all keys)", None, Link(kind_key="configmaps", namespace="demo", name="common")),
    ]
    assert [(v.name, v.type, v.link) for v in d.volumes] == [
        (
            "data",
            "persistentVolumeClaim",
            Link(kind_key="persistentvolumeclaims", namespace="demo", name="data-oom"),
        ),
        ("token", "secret", Link(kind_key="secrets", namespace="demo", name="token")),
        ("conf", "configMap", Link(kind_key="configmaps", namespace="demo", name="settings")),
        ("scratch", "emptyDir", None),
    ]


def test_pod_owner_link_cluster_scoped_or_unknown():
    pod = linked_pod()
    pod["metadata"]["ownerReferences"] = [
        {"apiVersion": "v1", "kind": "Node", "name": "kind-worker", "controller": True}
    ]
    assert describe_pod(pod, []).pod.owner.link == Link(
        kind_key="nodes", namespace=None, name="kind-worker"
    )
    pod["metadata"]["ownerReferences"] = [
        {"apiVersion": "example.dev/v1", "kind": "Gizmo", "name": "g", "controller": True}
    ]
    owner = describe_pod(pod, []).pod.owner
    assert (owner.kind, owner.name, owner.link) == ("Gizmo", "g", None)  # no key to go to

    bare = oom_pod()
    del bare["spec"]["nodeName"], bare["spec"]["serviceAccountName"]
    d = describe_pod(bare, [])
    assert (d.pod.node_link, d.pod.service_account_link, d.volumes) == (None, None, [])
