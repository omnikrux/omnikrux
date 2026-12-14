"""G4: the Kubernetes app's read-only list of who reaches what in one cluster, for the Compliance
Access area: every binding, its subjects and the risky flags of the role it binds."""

from datetime import UTC, datetime

from omnikrux.kube.client import make_api_client
from omnikrux.kubernetes.access import summary
from tests.fakekube import FakeResource, kubeconfig_for

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
RBAC = "rbac.authorization.k8s.io"


def rbac(server) -> None:
    R = FakeResource
    server.resources += [
        R(RBAC, "v1", "roles", "Role", True),
        R(RBAC, "v1", "clusterroles", "ClusterRole", False),
        R(RBAC, "v1", "rolebindings", "RoleBinding", True),
        R(RBAC, "v1", "clusterrolebindings", "ClusterRoleBinding", False),
    ]
    o = server.objects

    def meta(name, ns=None, **labels):
        return (
            {"name": name, "uid": f"u-{name}"}
            | ({"namespace": ns} if ns else {})
            | ({"labels": labels} if labels else {})
        )

    def rule(groups, kinds, verbs):
        return {"apiGroups": groups, "resources": kinds, "verbs": verbs}

    o[f"clusterroles.{RBAC}"] = {
        ("", "cluster-admin"): {
            "metadata": meta("cluster-admin"),
            "rules": [rule(["*"], ["*"], ["*"])],
        },
        ("", "reader"): {"metadata": meta("reader"), "rules": [rule([""], ["secrets"], ["list"])]},
        ("", "view"): {
            "metadata": meta("view"),
            "rules": [rule(["apps"], ["deployments"], ["get"])],
        },
    }
    o[f"roles.{RBAC}"] = {
        ("shop", "debug"): {
            "metadata": meta("debug", "shop"),
            "rules": [rule([""], ["pods/exec"], ["create"])],
        },
    }
    o[f"clusterrolebindings.{RBAC}"] = {
        ("", "ops-admin"): {
            "metadata": meta("ops-admin"),
            "roleRef": {"kind": "ClusterRole", "name": "cluster-admin"},
            "subjects": [
                {"kind": "Group", "name": "oidc:ops"},
                {"kind": "User", "name": "oidc:ana@example.com"},
            ],
        },
        ("", "system:basic-user"): {
            "metadata": meta(
                "system:basic-user", **{"kubernetes.io/bootstrapping": "rbac-defaults"}
            ),
            "roleRef": {"kind": "ClusterRole", "name": "view"},
            "subjects": [{"kind": "Group", "name": "system:authenticated"}],
        },
    }
    o[f"rolebindings.{RBAC}"] = {
        ("shop", "debuggers"): {
            "metadata": meta("debuggers", "shop"),
            "roleRef": {"kind": "Role", "name": "debug"},
            "subjects": [{"kind": "ServiceAccount", "name": "ci", "namespace": "shop"}],
        },
        ("shop", "secret-readers"): {
            "metadata": meta("secret-readers", "shop"),
            "roleRef": {"kind": "ClusterRole", "name": "reader"},
            "subjects": [{"kind": "User", "name": "bo@example.com"}],
        },
        ("shop", "dangling"): {
            "metadata": meta("dangling", "shop"),
            "roleRef": {"kind": "Role", "name": "gone"},
        },
    }


async def read(server) -> dict:
    api = await make_api_client(kubeconfig_for(server))
    try:
        return await summary(api, NOW)
    finally:
        await api.close()


async def test_every_binding_with_subjects_and_flags(fake_api):
    rbac(fake_api)
    got = await read(fake_api)
    assert got["read_at"] == NOW.isoformat() and got["truncated"] is False
    by = {(b["namespace"], b["name"]): b for b in got["items"]}
    admin = by[(None, "ops-admin")]
    assert admin["kind"] == "ClusterRoleBinding" and admin["flags"] == [
        "cluster_admin",
        "exec",
        "secrets",
    ]
    assert [s["name"] for s in admin["subjects"]] == ["oidc:ops", "oidc:ana@example.com"]
    assert by[(None, "system:basic-user")]["built_in"] is True and admin["built_in"] is False
    assert by[("shop", "debuggers")]["flags"] == ["exec"]
    assert by[("shop", "debuggers")]["subjects"] == [
        {"kind": "ServiceAccount", "name": "ci", "namespace": "shop"}
    ]
    assert by[("shop", "secret-readers")]["flags"] == [
        "secrets"
    ]  # a ClusterRole bound in one namespace
    assert by[("shop", "dangling")]["flags"] == [] and by[("shop", "dangling")]["subjects"] == []


async def test_flags_are_unknown_when_roles_cannot_be_read(fake_api):
    rbac(fake_api)
    fake_api.forbidden_kinds.add(f"clusterroles.{RBAC}")
    got = await read(fake_api)
    assert {b["flags"] for b in got["items"] if b["role"]["kind"] == "ClusterRole"} == {None}


async def test_bindings_not_read_are_an_error_in_words(fake_api):
    rbac(fake_api)
    fake_api.forbidden_kinds.add(f"rolebindings.{RBAC}")
    got = await read(fake_api)
    assert "items" not in got and got["error"].startswith("Not allowed to list")
