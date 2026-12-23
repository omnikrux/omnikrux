# ruff: noqa: F811
"""A Wazuh that was already running (X159): found by its Services, its logins read from the Secrets
its pod names, only for a person who may act in that namespace, and never shown in an answer or log."""

import base64
import logging

from omnikrux.kubernetes.wazuh import manifests as m
from omnikrux.security.identity import Grant
from tests.actions.clusters import env  # noqa: F401  (shared fixture)
from tests.actions.test_authorize import as_caller, person
from tests.kubernetes.test_wazuh import wazuh  # noqa: F401  (shared fixture)

API_PASSWORD, INDEXER_PASSWORD, CA = "api-pw-7f3a", "indexer-pw-9c1d", "CA-PEM-TEXT"


def b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode()


def service(name: str, port: int, pods: str, **labels) -> dict:
    return {
        "metadata": {"name": name, "namespace": "found", "labels": labels},
        "spec": {"ports": [{"port": port}], "selector": {"app": pods}},
    }


def secret(name: str, **data: str) -> dict:
    return {
        "metadata": {"name": name, "namespace": "found"},
        "data": {k: b64(v) for k, v in data.items()},
    }


def ref(name: str, secret_name: str, key: str) -> dict:
    return {"name": name, "valueFrom": {"secretKeyRef": {"name": secret_name, "key": key}}}


def seed_found(fake, *, with_password: bool = True) -> None:
    objects = fake.objects
    objects["namespaces"][("", "found")] = {"metadata": {"name": "found", "uid": "u-found"}}
    objects["services"][("found", "wazuh")] = service("wazuh", 55000, "wazuh-manager")
    objects["services"][("found", "indexer-api-svc")] = service(
        "indexer-api-svc", 9200, "wazuh-indexer", app="wazuh-indexer"
    )
    # what OmniKrux itself installed is read as installed, not found
    objects["services"][("wazuh", "wazuh-manager")] = service(
        "wazuh-manager", 55000, "x", **{"app.kubernetes.io/managed-by": "omnikrux"}
    )
    env = [
        ref("API_USERNAME", "wazuh-api-cred", "username"),
        ref("API_PASSWORD", "wazuh-api-cred", "password"),
        ref("INDEXER_PASSWORD", "indexer-cred", "password"),
    ]
    meta = {"namespace": "found"}
    fake.pods[("found", "wazuh-manager-master-0")] = {
        "metadata": {**meta, "name": "wazuh-manager-master-0", "labels": {"app": "wazuh-manager"}},
        "spec": {"containers": [{"name": "c", "env": env}], "volumes": []},
        "status": {"phase": "Running"},
    }
    fake.pods[("found", "indexer-0")] = {
        "metadata": {**meta, "name": "indexer-0", "labels": {"app": "wazuh-indexer"}},
        "spec": {"containers": [{"name": "c"}]},
        "status": {"phase": "Running"},
    }
    api = {"username": "wazuh-wui", **({"password": API_PASSWORD} if with_password else {})}
    objects["secrets"][("found", "wazuh-api-cred")] = secret("wazuh-api-cred", **api)
    objects["secrets"][("found", "indexer-cred")] = secret(
        "indexer-cred", password=INDEXER_PASSWORD
    )
    objects["secrets"][("found", "indexer-certs")] = secret("indexer-certs", **{"root-ca.pem": CA})


def body(at, **extra) -> dict:
    return {
        "cluster_id": at.ids["dev-a"],
        "namespace": "found",
        "manager_service": "wazuh",
        "indexer_service": "indexer-api-svc",
        **extra,
    }


async def as_in(at, role: str, path: str, namespace: str | None = "found", **extra):
    grant = Grant(role, "kubernetes", at.ids["dev-a"], namespace)
    async with as_caller(at, person(grant)) as client:
        return await client.post(f"/internal/wazuh/{path}", json=body(at, **extra))


async def audit_actions(at) -> list:
    return [r for r in (await at.app.state.audit.list()).records if r.action == "wazuh_credentials"]


async def test_find_names_only_and_skips_what_omnikrux_installed(wazuh):
    seed_found(wazuh.fakes["dev-a"])
    r = await wazuh.client.post("/internal/wazuh/find", json={})
    out = r.json()
    assert r.status_code == 200, out
    mine = [i for i in out["items"] if i["cluster_id"] == wazuh.ids["dev-a"]]
    assert mine == [
        {
            "namespace": "found",
            "manager_service": "wazuh",
            "indexer_service": "indexer-api-svc",
            "cluster_id": wazuh.ids["dev-a"],
            "cluster": "dev-a",
        }
    ]
    assert out["not_checked"] == [] and API_PASSWORD not in str(out)


async def test_find_only_looks_where_the_person_may_read(wazuh):
    seed_found(wazuh.fakes["dev-a"])
    seed_found(wazuh.fakes["dev-b"])
    async with as_caller(wazuh, person(Grant("viewer", "kubernetes", wazuh.ids["dev-b"]))) as c:
        out = (await c.post("/internal/wazuh/find", json={})).json()
    assert {i["cluster"] for i in out["items"]} == {"dev-b"}


async def test_an_operator_of_that_namespace_gets_the_logins_and_the_audit_has_names_only(
    wazuh, caplog
):
    seed_found(wazuh.fakes["dev-a"])
    caplog.set_level(logging.DEBUG)
    r = await as_in(wazuh, "operator", "credentials")
    assert r.status_code == 200, r.text
    got = r.json()
    assert got["logins"]["api"] == API_PASSWORD and got["logins"]["api_user"] == "wazuh-wui"
    assert got["logins"]["indexer"] == INDEXER_PASSWORD and got["ca_pem"] == CA
    assert got["missing"] == []
    assert got["read"] == ["indexer-certs", "indexer-cred", "wazuh-api-cred"]
    [record] = await audit_actions(wazuh)
    assert record.outcome == "succeeded"
    shown = str(record) + caplog.text
    for value in (API_PASSWORD, INDEXER_PASSWORD, CA):
        assert value not in shown
    assert "wazuh-api-cred" in shown


async def test_a_viewer_is_refused_and_no_secret_is_read(wazuh):
    seed_found(wazuh.fakes["dev-a"])
    r = await as_in(wazuh, "viewer", "credentials")
    assert r.status_code == 403 and API_PASSWORD not in r.text
    assert await audit_actions(wazuh) == []


async def test_an_operator_of_another_namespace_is_refused(wazuh):
    seed_found(wazuh.fakes["dev-a"])
    r = await as_in(wazuh, "operator", "credentials", namespace="demo")
    assert r.status_code == 403 and API_PASSWORD not in r.text


async def test_no_person_is_refused(wazuh):
    seed_found(wazuh.fakes["dev-a"])
    r = await wazuh.client.post("/internal/wazuh/credentials", json=body(wazuh))
    assert r.status_code == 403 and r.json()["detail"]["code"] == "needs_person"
    assert await audit_actions(wazuh) == []


async def test_a_missing_secret_part_is_named_in_words_not_guessed(wazuh):
    seed_found(wazuh.fakes["dev-a"], with_password=False)
    r = await as_in(wazuh, "operator", "credentials")
    got = r.json()
    assert "api" not in got["logins"] and got["missing"] == ["the manager password"]
    assert got["logins"]["indexer"] == INDEXER_PASSWORD


async def test_a_pod_that_is_not_running_falls_back_to_the_omnikrux_layout(wazuh):
    fake = wazuh.fakes["dev-a"]
    seed_found(fake)
    fake.pods[("found", "wazuh-manager-master-0")]["status"] = {"phase": "Pending"}
    r = await as_in(wazuh, "operator", "credentials")
    assert r.status_code == 200 and "the manager password" in r.json()["missing"]
    assert m.LOGINS not in r.json()["read"]


async def test_a_secret_name_that_climbs_out_of_the_namespace_is_never_requested(wazuh):
    fake = wazuh.fakes["dev-a"]
    seed_found(fake)
    pod = fake.pods[("found", "wazuh-manager-master-0")]["spec"]
    pod["containers"][0]["env"].append(
        ref("INDEXER_USERNAME", "../../kube-system/secrets/admin", "u")
    )
    pod["volumes"] = [{"name": "v", "secret": {"secretName": "../../demo/secrets/x"}}]
    r = await as_in(wazuh, "operator", "credentials")
    assert r.status_code == 200, r.text
    asked = [path for _, path, _ in fake.requests if "/secrets/" in path]
    assert asked and all("/namespaces/found/secrets/" in p and ".." not in p for p in asked)


async def test_service_names_that_are_not_names_are_refused_before_any_read(wazuh):
    fake = wazuh.fakes["dev-a"]
    seed_found(fake)
    r = await as_in(wazuh, "operator", "credentials", manager_service="../x")
    assert r.status_code == 422
    assert not [p for _, p, _ in fake.requests if "/secrets/" in p]
    assert await audit_actions(wazuh) == []


async def test_the_hub_audit_accepts_the_credentials_action(wazuh):
    from omnikrux.audit.store import Action

    assert "wazuh_credentials" in Action.__args__
