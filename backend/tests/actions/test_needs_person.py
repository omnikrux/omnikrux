"""SA-31: creates and edits that can hand over the cluster always need the person."""

from types import SimpleNamespace

import pytest

from omnikrux.actions.needs_person import needs_person

T = SimpleNamespace(namespace="demo", name="web")
KUBE = SimpleNamespace(namespace="kube-system", name="a")


def deployment(pod=None, **spec):
    pod = pod or {"containers": [{"name": "a", "image": "x"}]}
    return {"spec": {"template": {"spec": pod}, **spec}}


def asks(kind, after, *, group="apps", before=None, target=T, action="create"):
    return needs_person(action, group, kind, target, before, after)


PLAIN = [
    ("apps", "Deployment", deployment()),
    ("", "ConfigMap", {"data": {"a": "b"}}),
    ("", "Service", {"spec": {"type": "ClusterIP"}}),
    ("", "Namespace", {}),
    ("batch", "CronJob", {"spec": {"jobTemplate": {"spec": deployment()["spec"]}}}),
    ("apps", "Deployment", deployment({"serviceAccountName": "default", "containers": []})),
    (
        "apps",
        "Deployment",
        deployment({"volumes": [{"name": "v", "emptyDir": {}}, {"name": "c", "configMap": {}}]}),
    ),
]


@pytest.mark.parametrize(("group", "kind", "after"), PLAIN)
def test_plain_objects_may_go_by_themselves(group, kind, after):
    assert not asks(kind, after, group=group)


RISKY = [
    ("rbac.authorization.k8s.io", "ClusterRoleBinding", {}),
    ("admissionregistration.k8s.io", "MutatingWebhookConfiguration", {}),
    ("argoproj.io", "Application", {}),  # a custom kind asks
    ("networking.k8s.io", "Ingress", {}),
    ("", "Secret", {}),
    ("apps", "Deployment", deployment({"hostNetwork": True, "containers": []})),
    ("apps", "Deployment", deployment({"containers": [{"securityContext": {"privileged": True}}]})),
    ("apps", "Deployment", deployment({"volumes": [{"name": "v", "hostPath": {"path": "/"}}]})),
    ("apps", "Deployment", deployment({"serviceAccountName": "admin", "containers": []})),
    ("apps", "Deployment", deployment({"volumes": [{"name": "s", "secret": {"secretName": "k"}}]})),
    (
        "apps",
        "Deployment",
        deployment({"containers": [{"env": [{"valueFrom": {"secretKeyRef": {"name": "k"}}}]}]}),
    ),
    ("", "Service", {"spec": {"type": "LoadBalancer"}}),
    ("", "PersistentVolumeClaim", {"spec": {"volumeName": "pv-host"}}),
    (
        "",
        "Namespace",
        {"metadata": {"labels": {"pod-security.kubernetes.io/enforce": "privileged"}}},
    ),
]


@pytest.mark.parametrize(("group", "kind", "after"), RISKY)
def test_what_gives_rights_or_opens_something_asks(group, kind, after):
    assert asks(kind, after, group=group)


def test_the_kube_namespaces_and_a_namespaces_labels_ask():
    assert asks("Deployment", deployment(), target=KUBE)
    assert asks("Namespace", {}, group="", before={"metadata": {}}, action="edit")


def test_an_edit_asks_only_for_what_it_adds():
    risky = deployment({"serviceAccountName": "admin", "containers": []})
    host = deployment({"hostNetwork": True, "containers": []})
    assert not asks("Deployment", risky, before=risky, action="edit")  # an image change
    assert asks("Deployment", risky, before=deployment(), action="edit")
    assert asks("Deployment", host, before=deployment(), action="edit")


def test_other_actions_and_unreadable_objects():
    host = deployment({"hostNetwork": True})
    assert not needs_person("restart", "apps", "Deployment", T, None, host)
    assert asks("Deployment", {"spec": {"template": {"spec": {"volumes": "oops"}}}})


def test_a_rollback_is_judged_by_the_template_it_puts_back():
    plain = deployment()["spec"]["template"]
    host = deployment({"hostNetwork": True, "containers": []})["spec"]["template"]
    assert asks("Deployment", host, before=plain, action="rollback")
    assert not asks("Deployment", plain, before=plain, action="rollback")
