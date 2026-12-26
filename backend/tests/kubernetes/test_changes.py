"""What the change timeline says about two readings of an object, and what it must never say."""

import copy
import json
import logging
import time

import pytest

from omnikrux.kubernetes.changes import MAX_WHAT, action_of, author, compare, facts

KEY = b"k" * 32
OLD, NEW = "hunter2-old", "hunter2-new"


def meta(**extra) -> dict:
    return {"name": "web", "namespace": "shop", "resourceVersion": "1", **extra}


def deployment(**container) -> dict:
    return {
        "metadata": meta(),
        "spec": {
            "replicas": 3,
            "selector": {"matchLabels": {"app": "web"}},
            "template": {
                "metadata": {"labels": {"app": "web"}},
                "spec": {"containers": [{"name": "web", "image": "web:1.4", **container}]},
            },
        },
    }


def argo(revision: str, target: str = "main", **source) -> dict:
    return {
        "metadata": meta(),
        "spec": {"source": {"repoURL": "https://git", "targetRevision": target, **source}},
        "status": {"history": [{"revision": "old"}, {"revision": revision}]},
    }


def with_spec(spec: dict) -> dict:
    return {"metadata": meta(), "spec": spec}


def what(kind: str, old: dict, new: dict) -> list[dict]:
    return compare(facts(kind, old, KEY), facts(kind, new, KEY))


def entry(field: str, before: str | None = None, after: str | None = None) -> dict:
    return {"field": field, "before": before, "after": after}


def in_pod(**parts):
    """A Deployment whose pod template holds `parts`, with the value in place of VALUE."""

    def build(value: str) -> dict:
        obj = deployment()
        obj["spec"]["template"]["spec"].update(
            json.loads(json.dumps(parts).replace("VALUE", value))
        )
        return obj

    return build


def in_container(**parts):
    return in_pod(containers=[{"name": "web", **parts}])


HIDDEN = {
    "env": (
        "Deployment",
        in_container(env=[{"name": "DB_PASSWORD", "value": "VALUE"}]),
        "env DB_PASSWORD of web",
    ),
    "args": ("Deployment", in_container(args=["--password", "VALUE"]), "args of web"),
    "command": ("Deployment", in_container(command=["run", "VALUE"]), "command of web"),
    "probe header": (
        "Deployment",
        in_container(
            livenessProbe={
                "httpGet": {"path": "/", "httpHeaders": [{"name": "A", "value": "VALUE"}]}
            }
        ),
        "liveness probe of web",
    ),
    "probe command": (
        "Deployment",
        in_container(readinessProbe={"exec": {"command": ["c", "VALUE"]}}),
        "readiness probe of web",
    ),
    "probe query": (
        "Deployment",
        in_container(startupProbe={"httpGet": {"path": "/up?token=VALUE"}}),
        "startup probe path of web",
    ),
    "hook": (
        "Deployment",
        in_container(lifecycle={"postStart": {"exec": {"command": ["VALUE"]}}}),
        "lifecycle of web",
    ),
    "init container": (
        "Deployment",
        in_pod(initContainers=[{"name": "init", "env": [{"name": "A", "value": "VALUE"}]}]),
        "env A of init",
    ),
    "volume": (
        "Deployment",
        in_pod(volumes=[{"name": "v", "csi": {"volumeAttributes": {"p": "VALUE"}}}]),
        "settings under spec.template.spec.volumes",
    ),
    "config map": (
        "ConfigMap",
        lambda v: {"metadata": meta(), "data": {"app.conf": f"password={v}"}},
        "key app.conf",
    ),
    "helm values": (
        "HelmRelease",
        lambda v: with_spec({"values": {"db": {"password": v}}}),
        "settings under spec.values",
    ),
    "argo helm values": (
        "Application",
        lambda v: argo("1", helm={"parameters": [{"name": "p", "value": v}]}),
        "settings under spec.source.helm",
    ),
    "argo sources": (
        "Application",
        lambda v: with_spec({"sources": [{"helm": {"values": v}}]}),
        "settings under spec.sources",
    ),
    "flux substitutes": (
        "Kustomization",
        lambda v: with_spec({"postBuild": {"substitute": {"p": v}}}),
        "settings under spec.postBuild",
    ),
}


@pytest.mark.parametrize("place", HIDDEN)
def test_a_value_that_can_be_a_secret_is_never_said(place, caplog):
    caplog.set_level(logging.DEBUG)
    kind, build, field = HIDDEN[place]
    old, new = facts(kind, build(OLD), KEY), facts(kind, build(NEW), KEY)
    found = compare(old, new)
    assert found == [entry(field)]
    assert "hunter2" not in repr((old, new, found)) + caplog.text


def test_an_annotation_is_no_change_and_never_said():
    def noted(value: str) -> dict:
        obj = deployment()
        obj["metadata"]["annotations"] = {"note": value}
        obj["spec"]["template"]["metadata"]["annotations"] = {"note": value}
        return obj

    assert what("Deployment", noted(OLD), noted(NEW)) == []
    assert "hunter2" not in repr(facts("Deployment", noted(OLD), KEY))


def test_a_secret_only_says_that_it_changed():
    def secret(time: str, rv: str, **extra) -> dict:
        writes = [
            {"manager": "kubectl", "time": time, "fieldsV1": {"f:data": {"f:password": {}}}},
            {"manager": "labeller", "time": rv, "fieldsV1": {"f:metadata": {}}},
        ]
        return {"metadata": meta(resourceVersion=rv, managedFields=writes), **extra}

    assert what("Secret", secret("1", "1"), secret("2", "2")) == [entry("contents")]
    assert what("Secret", secret("1", "1"), secret("1", "2")) == []  # only a label was written
    # Even an answer that holds the data does not bring it further.
    assert "hunter2" not in repr(facts("Secret", secret("1", "1", data={"p": OLD}), KEY))
    bare = [{"metadata": meta(resourceVersion=rv)} for rv in "12"]
    assert what("Secret", *bare) == [entry("contents")]


def test_plain_settings_are_said_with_their_values():
    old = deployment(
        resources={"requests": {"cpu": "100m"}, "limits": {"memory": "1Gi"}},
        ports=[{"containerPort": 80, "protocol": "TCP"}],
        livenessProbe={"httpGet": {"path": "/a", "port": 80}, "periodSeconds": 5},
    )
    new = deployment(
        image="web:1.5",
        resources={"requests": {"cpu": "200m"}, "limits": {"memory": "2Gi"}},
        ports=[{"containerPort": 81, "protocol": "TCP"}],
        livenessProbe={"httpGet": {"path": "/b", "port": 80}, "periodSeconds": 9},
    )
    new["spec"]["replicas"] = 5
    found = what("Deployment", old, new)
    assert found == [
        entry("replicas", "3", "5"),
        entry("image of web", "web:1.4", "web:1.5"),
        entry("cpu request of web", "100m", "200m"),
        entry("memory limit of web", "1Gi", "2Gi"),
        entry("ports of web", "80 TCP", "81 TCP"),
        entry("liveness probe path of web", "/a", "/b"),
        entry("liveness probe timings of web", "periodSeconds 5", "periodSeconds 9"),
    ]
    assert action_of(found) == "changed"


OTHERS = [
    ("CronJob", {"schedule": "1 * * * *"}, {"schedule": "2 * * * *"}, "schedule", "1 * * * *", "2 * * * *"),
    ("CronJob", {"suspend": False}, {"suspend": True}, "suspend", "false", "true"),
    ("Service", {"type": "ClusterIP"}, {"type": "NodePort"}, "service type", "ClusterIP", "NodePort"),
    ("Service", {"selector": {"app": "a"}}, {"selector": {"app": "b"}}, "selector", "app=a", "app=b"),
    ("Service", {"ports": [{"port": 80, "targetPort": 1}]},
     {"ports": [{"port": 80, "targetPort": 2}]}, "ports", "80 to 1", "80 to 2"),
    ("HorizontalPodAutoscaler", {"minReplicas": 1}, {"minReplicas": 2}, "minimum replicas", "1", "2"),
    ("HorizontalPodAutoscaler", {"maxReplicas": 1}, {"maxReplicas": 2}, "maximum replicas", "1", "2"),
    ("Node", {}, {"unschedulable": True}, "unschedulable", "false", "true"),
]  # fmt: skip


@pytest.mark.parametrize("kind, old, new, field, before, after", OTHERS)
def test_the_other_kinds(kind, old, new, field, before, after):
    assert what(kind, with_spec(old), with_spec(new)) == [entry(field, before, after)]


def test_the_kubelet_version_of_a_node():
    pair = [{"metadata": meta(), "status": {"nodeInfo": {"kubeletVersion": v}}} for v in ("1", "2")]
    found = what("Node", *pair)
    assert (found, action_of(found)) == ([entry("kubelet version", "1", "2")], "changed")


def test_an_ingress_path_and_the_service_behind_it():
    def ingress(host: str, path: str, service: str) -> dict:
        paths = [{"path": path, "backend": {"service": {"name": service}}}]
        return with_spec({"rules": [{"host": host, "http": {"paths": paths}}]})

    first = ingress("a", "/x", "s")
    assert what("Ingress", first, ingress("a", "/y", "s")) == [entry("paths", "a/x", "a/y")]
    assert what("Ingress", first, ingress("b", "/x", "s")) == [
        entry("hosts", "a", "b"),
        entry("paths", "a/x", "b/x"),
    ]
    # The path is the same: that the rest of the rule changed is said without a value.
    assert what("Ingress", first, ingress("a", "/x", "t")) == [entry("paths")]


def test_a_login_in_an_image_and_a_token_after_a_path_are_not_shown():
    def image(name: str) -> dict:
        return deployment(image=name)

    digest = "reg.io/web@sha256:" + "a" * 64
    old, new = image(f"https://ada:{OLD}@reg.io/web:1"), image(f"ada:{NEW}@{digest}")
    assert what("Deployment", old, new) == [entry("image of web", "reg.io/web:1", digest)]
    assert what("Deployment", old, image(f"https://ada:{NEW}@reg.io/web:1")) == [
        entry("image of web")
    ]

    def ingress(path: str) -> dict:
        return with_spec({"rules": [{"host": "a", "http": {"paths": [{"path": path}]}}]})

    assert what("Ingress", ingress(f"/x?token={OLD}"), ingress(f"/x?token={NEW}")) == [
        entry("paths")
    ]
    assert what("Ingress", ingress(f"/x?token={OLD}"), ingress("/y")) == [
        entry("paths", "a/x", "a/y")
    ]


def test_a_very_long_image_name_takes_little_time():
    started = time.perf_counter()
    facts("Deployment", deployment(image="a" * 1_000_000), KEY)
    facts("Deployment", deployment(image="a@" * 500_000), KEY)
    assert time.perf_counter() - started < 2


def test_an_object_with_very_many_settings_is_kept_as_one():
    def config(count: int, value: str = "v") -> dict:
        return {"metadata": meta(), "data": {f"k{n}": value for n in range(count)}}

    many = facts("ConfigMap", config(501), KEY)
    assert list(many) == ["settings"]
    assert what("ConfigMap", config(501), config(501)) == []
    for other in (config(501, "w"), config(502), config(500)):
        assert what("ConfigMap", config(501), other) == [entry("settings")]
        assert what("ConfigMap", other, config(501)) == [entry("settings")]


def test_deeply_nested_values_are_compared_in_little_time():
    def release(value: str) -> dict:
        values: dict = {"list": [value, "z"]}
        for n in range(60):
            values = {"next": values, "text": str(n) * 5000}
        return with_spec({"values": values})

    started = time.process_time()
    assert what("HelmRelease", release("a"), release("a")) == []
    assert what("HelmRelease", release("a"), release("b")) == [entry("settings under spec.values")]
    assert time.process_time() - started < 2


def test_what_was_added_and_removed_has_a_name():
    old = {"metadata": meta(), "data": {"a": "1", "b": "1"}}
    new = {"metadata": meta(), "data": {"b": "2", "c": "1"}}
    fields = ["key a removed", "key b", "key c added"]
    assert what("ConfigMap", old, new) == [entry(field) for field in fields]


def test_deployed():
    found = what("Application", argo("aaa"), argo("bbb"))
    assert (found, action_of(found)) == ([entry("synced revision", "aaa", "bbb")], "deployed")
    found = what("Application", argo("aaa", "v1"), argo("aaa", "v2"))
    assert (found, action_of(found)) == ([entry("target revision", "v1", "v2")], "deployed")

    def flux(**status) -> dict:
        return {**with_spec({}), "status": status}

    found = what("Kustomization", flux(), flux(lastAppliedRevision="main@1"))
    assert found == [entry("applied revision added", None, "main@1")]
    assert action_of(found) == "deployed"
    found = what("HelmRelease", *[flux(history=[{"chartVersion": v}]) for v in ("1.0", "1.1")])
    assert (found, action_of(found)) == ([entry("chart version", "1.0", "1.1")], "deployed")


def test_a_comparison_alone_deploys_nothing():
    """Argo CD notes each new commit it compared with, also when it syncs nothing."""
    old, new = argo("aaa"), argo("aaa")
    new["status"]["sync"] = {"revision": "bbb"}
    assert what("Application", old, new) == []


def test_restarted():
    old, new = deployment(), deployment()
    new["spec"]["template"]["metadata"]["annotations"] = {
        "kubectl.kubernetes.io/restartedAt": "2026-12-26T10:00:00Z"
    }
    found = what("Deployment", old, new)
    assert (found, action_of(found)) == ([entry("restart")], "restarted")
    new["spec"]["template"]["spec"]["containers"][0]["image"] = "web:2"
    assert action_of(what("Deployment", old, new)) == "changed"


def test_order_status_and_labels_are_no_change():
    old = deployment(
        env=[{"name": "A", "value": "1"}, {"name": "B", "value": "2"}],
        volumeMounts=[{"name": "x"}, {"name": "y"}],
        ports=[{"containerPort": 1}, {"containerPort": 2}],
    )
    new = copy.deepcopy(old)
    pod = new["spec"]["template"]["spec"]["containers"][0]
    for name in ("env", "volumeMounts", "ports"):
        pod[name].reverse()
    new["metadata"].update(labels={"a": "b"}, resourceVersion="9", generation=4)
    new["status"] = {"readyReplicas": 1}
    assert what("Deployment", old, new) == []
    # The order of arguments does mean something.
    pair = [deployment(args=args) for args in (["a", "b"], ["b", "a"])]
    assert what("Deployment", *pair) == [entry("args of web")]


@pytest.mark.parametrize(
    "broken",
    [
        {},
        with_spec("text"),
        with_spec({"template": ["x"]}),
        with_spec({"template": {"spec": {"containers": ["web"]}}}),
        with_spec({"replicas": {"password": OLD}}),
    ],
)
def test_a_malformed_object_is_no_change(broken, caplog):
    caplog.set_level(logging.DEBUG)
    assert facts("Deployment", broken, KEY) is None
    assert what("Deployment", deployment(), broken) == []
    assert what("Deployment", broken, deployment()) == []
    assert "hunter2" not in caplog.text


def managed(manager: str, time: str, *, replicas: bool = False, **extra) -> dict:
    fields = {"f:spec": {"f:replicas": {}}} if replicas else {}
    return {"manager": manager, "time": time, "fieldsV1": fields, **extra}


def scaled(count: int, *entries: dict) -> dict:
    obj = deployment()
    obj["spec"]["replicas"] = count
    obj["metadata"]["managedFields"] = list(entries)
    return obj


def test_an_autoscaler_is_no_change_and_a_person_who_scales_is():
    autoscaler = managed("kube-controller-manager", "2", replicas=True, subresource="scale")
    by_hand = managed("kubectl", "3", replicas=True, subresource="scale")
    first, second, third = scaled(3), scaled(8, autoscaler), scaled(2, by_hand)
    assert what("Deployment", first, second) == []
    assert what("Deployment", second, third) == [entry("replicas", "8", "2")]


def test_who_made_it():
    obj = scaled(
        1,
        managed("helm", "2026-01-01T00:00:00Z"),
        managed("kubectl", "2026-01-02T00:00:00Z"),
        managed("kube-controller-manager", "2026-01-03T00:00:00Z", subresource="status"),
    )
    assert author(obj, [entry("replicas")]) == "kubectl"
    assert author(obj, []) == "kubectl"
    # A change in the status was made by who writes the status.
    assert author(obj, [entry("applied revision")]) == "kube-controller-manager"
    # Two writers in the same second, or none known: no guess.
    obj["metadata"]["managedFields"].append(managed("argocd", "2026-01-02T00:00:00Z"))
    assert author(obj, [entry("replicas")]) is None
    assert author(deployment(), []) is None


def test_a_long_list_says_how_much_is_left_out():
    old = {"metadata": meta(), "data": {}}
    new = {"metadata": meta(), "data": {f"k{n}": "v" for n in range(31)}}
    found = what("ConfigMap", old, new)
    assert len(found) == MAX_WHAT
    assert found[-1] == entry("12 more settings")
    long = what("ConfigMap", old, {"metadata": meta(), "data": {"x" * 253: "v"}})
    assert len(long[0]["field"]) <= 200
    # Two long values that start the same still differ.
    pair = [deployment(image="i" * 400 + end) for end in "ab"]
    assert what("Deployment", *pair) == [entry("image of web")]
