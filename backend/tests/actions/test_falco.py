"""The Falco install Security asks for (S7): `/internal/falco/{id}/plan` builds it, the ordinary
apply runs it, with Operator on the whole cluster and a second person when compliance is on."""

import dataclasses

import pytest
import yaml

from omnikrux.clusters.models import Provider
from omnikrux.kubernetes.falco import manifests as m
from omnikrux.kubernetes.falco.routes import router as falco_router
from omnikrux.security.identity import Grant
from tests.actions.clusters import records
from tests.actions.test_approvals import as_caller, operator, person, switch  # noqa: F401
from tests.fakekube import FakeResource


@pytest.fixture
def falco(env):
    env.app.include_router(falco_router)
    env.fakes["dev-a"].resources.append(
        FakeResource("", "v1", "serviceaccounts", "ServiceAccount", True)
    )
    return env


async def plan(env, who, **body):
    async with as_caller(env, who) as client:
        return await client.post(f"/internal/falco/{env.ids['dev-a']}/plan", json=body)


async def apply(env, who, planned: dict, reason: str | None = None):
    body = {"confirm_text": planned["confirm_text"]} | ({"reason": reason} if reason else {})
    async with as_caller(env, who) as client:
        return await client.post(f"/api/actions/{planned['plan_id']}/apply", json=body)


async def installed(env, who, **body) -> dict:
    r = await plan(env, who, **body)
    assert r.status_code == 200, r.text
    done = await apply(env, who, r.json())
    assert done.status_code == 200 and done.json()["outcome"] == "succeeded", done.text
    return r.json()


async def test_install_makes_every_object_on_every_node(falco):
    pat = operator(falco, "pat", "dev-a")
    planned = await installed(falco, pat)
    objects = falco.fakes["dev-a"].objects
    labels = objects["namespaces"][("", "falco")]["metadata"]["labels"]
    assert labels["pod-security.kubernetes.io/enforce"] == "privileged"
    ds = objects["daemonsets.apps"][("falco", "falco")]
    assert ds["spec"]["template"]["spec"]["containers"][0]["image"] == m.IMAGE
    assert ("falco", "falco") in objects["serviceaccounts"]
    config = yaml.safe_load(objects["configmaps"][("falco", "falco")]["data"]["falco.yaml"])
    assert config["load_plugins"] == ["container"] and config["json_output"] is True
    assert ("falco", m.WEBHOOK) not in objects["services"]
    assert planned["warnings"] == []
    assert [r.action for r in await records(falco)] == ["falco_install"]


async def test_the_audit_log_option_adds_the_plugin_and_the_port(falco):
    pat = operator(falco, "pat", "dev-a")
    planned = await installed(falco, pat, k8saudit=True)
    objects = falco.fakes["dev-a"].objects
    service = objects["services"][("falco", m.WEBHOOK)]
    assert service["spec"]["type"] == "NodePort"
    assert service["spec"]["ports"][0]["port"] == m.WEBHOOK_PORT
    config = yaml.safe_load(objects["configmaps"][("falco", "falco")]["data"]["falco.yaml"])
    assert config["load_plugins"] == ["k8saudit", "json", "container"]
    assert "/etc/falco/k8s_audit_rules.yaml" in config["rules_files"]
    falcoctl = objects["configmaps"][("falco", m.FALCOCTL_CONFIG)]["data"]["falcoctl.yaml"]
    assert "k8saudit:0.16" in yaml.safe_load(falcoctl)["artifact"]["install"]["refs"]
    assert any("audit log" in w for w in planned["warnings"])


async def test_the_audit_log_needs_a_cluster_you_run(falco, monkeypatch):
    registry = falco.app.state.registry
    get = registry.get

    async def managed(cluster_id):
        return dataclasses.replace(await get(cluster_id), provider=Provider.AKS)

    monkeypatch.setattr(registry, "get", managed)
    pat = operator(falco, "pat", "dev-a")
    r = await plan(falco, pat, k8saudit=True)
    assert r.status_code == 422 and r.json()["detail"]["code"] == "invalid"
    assert (await plan(falco, pat)).status_code == 200


async def test_one_falco_per_cluster_ours_or_not(falco):
    pat = operator(falco, "pat", "dev-a")
    await installed(falco, pat)
    r = await plan(falco, pat)
    assert r.status_code == 409 and r.json()["detail"]["code"] == "plan_refused"
    assert "namespace falco" in r.json()["detail"]["message"]
    objects = falco.fakes["dev-a"].objects
    del objects["daemonsets.apps"][("falco", "falco")]
    objects["daemonsets.apps"][("security", "falco")] = {
        "metadata": {"name": "falco", "namespace": "security",
                     "labels": {"app.kubernetes.io/name": "falco"}},
    }  # fmt: skip
    r = await plan(falco, pat)
    assert r.status_code == 409 and "namespace security" in r.json()["detail"]["message"]


async def test_an_install_that_stopped_halfway(falco):
    pat = operator(falco, "pat", "dev-a")
    await installed(falco, pat)
    objects = falco.fakes["dev-a"].objects
    del objects["daemonsets.apps"][("falco", "falco")]
    r = await plan(falco, pat)
    assert r.status_code == 200, r.text
    assert "Keep 4 objects an install that stopped made." in r.json()["summary"]
    assert (await apply(falco, pat, r.json())).json()["outcome"] == "succeeded"
    assert ("falco", "falco") in objects["daemonsets.apps"]
    del objects["daemonsets.apps"][("falco", "falco")]
    r = await plan(falco, pat, k8saudit=True)  # its config was made without the audit log
    assert r.status_code == 409 and "other settings" in r.json()["detail"]["message"]
    objects["configmaps"][("falco", "falco")]["metadata"]["labels"] = {}
    r = await plan(falco, pat)
    assert r.status_code == 409 and "isn't OmniKrux's" in r.json()["detail"]["message"]


async def test_a_falco_namespace_someone_else_made_stays_as_it_is(falco):
    pat = operator(falco, "pat", "dev-a")
    team = {"metadata": {"name": "falco", "labels": {"team": "blue"}}}
    falco.fakes["dev-a"].objects["namespaces"][("", "falco")] = team
    r = await plan(falco, pat)
    assert r.status_code == 409 and "Namespace falco already" in r.json()["detail"]["message"]
    del falco.fakes["dev-a"].objects["namespaces"][("", "falco")]
    planned = (await plan(falco, pat)).json()
    falco.fakes["dev-a"].objects["namespaces"][("", "falco")] = team  # made after the plan
    done = await apply(falco, pat, planned)
    assert done.status_code == 409 and "Namespace falco already" in done.text
    assert team["metadata"]["labels"] == {"team": "blue"}
    assert ("falco", "falco") not in falco.fakes["dev-a"].objects["daemonsets.apps"]


async def test_install_needs_operator_on_the_whole_cluster_and_a_person(falco):
    sam = person("sam", Grant("operator", "kubernetes", falco.ids["dev-a"], "falco"))
    r = await plan(falco, sam)
    assert r.status_code == 403
    r = await falco.client.post(f"/internal/falco/{falco.ids['dev-a']}/plan", json={})
    assert r.status_code == 403 and r.json()["detail"]["code"] == "needs_person"


async def test_compliance_waits_for_a_second_person(falco, switch):  # noqa: F811
    pat = operator(falco, "pat", "dev-a")
    r = await plan(falco, pat)
    assert r.json()["apply_label"] == "Ask for approval"
    done = await apply(falco, pat, r.json(), reason="Security install")
    assert done.json()["outcome"] == "pending", done.text
    assert ("falco", "falco") not in falco.fakes["dev-a"].objects["daemonsets.apps"]
