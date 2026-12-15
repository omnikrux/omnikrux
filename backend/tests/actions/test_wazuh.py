"""The Wazuh plans Security asks for (S6): `/internal/wazuh/plan` builds them, the ordinary apply
runs them; Secrets stay masked in the review and the audit."""

import base64
import json

import pytest

from omnikrux.kubernetes.wazuh import manifests as m
from omnikrux.kubernetes.wazuh.routes import router as wazuh_router
from omnikrux.security.identity import Grant
from tests.actions.clusters import records
from tests.actions.test_approvals import as_caller, decide, operator, person, switch  # noqa: F401


@pytest.fixture
def wazuh(env):
    env.app.include_router(wazuh_router)
    return env


async def plan(env, who, **body):
    body = {"cluster_id": env.ids["dev-a"], **body}
    async with as_caller(env, who) as client:
        return await client.post("/internal/wazuh/plan", json=body)


async def apply(env, who, planned: dict, reason: str | None = None):
    body = {"confirm_text": planned["confirm_text"]}
    if reason:
        body["reason"] = reason
    async with as_caller(env, who) as client:
        return await client.post(f"/api/actions/{planned['plan_id']}/apply", json=body)


def decoded(env, name: str, key: str, ns: str = "wazuh") -> str:
    secret = env.fakes["dev-a"].objects["secrets"][(ns, name)]
    return base64.b64decode(secret["data"][key]).decode()


async def installed(env, who, **extra) -> dict:
    r = await plan(env, who, kind="install", **extra)
    assert r.status_code == 200, r.text
    done = await apply(env, who, r.json())
    assert done.status_code == 200 and done.json()["outcome"] == "succeeded", done.text
    return r.json()


async def test_install_makes_the_objects_and_never_shows_a_secret(wazuh):
    pat = operator(wazuh, "pat", "dev-a")
    planned = await installed(wazuh, pat, enrollment_password="Security-kept-1")
    objects = wazuh.fakes["dev-a"].objects
    assert ("", "wazuh") in objects["namespaces"]
    assert ("wazuh", m.MANAGER) in objects["statefulsets.apps"]
    assert ("wazuh", m.INDEXER) in objects["statefulsets.apps"]
    assert ("wazuh", m.AGENT) in objects["daemonsets.apps"]
    assert objects["services"][("wazuh", m.AGENTS_SERVICE)]["spec"]["type"] == "ClusterIP"
    assert decoded(wazuh, m.LOGINS, "enrollment-password") == "Security-kept-1"
    hidden = [
        decoded(wazuh, m.LOGINS, "indexer-password"),
        decoded(wazuh, m.LOGINS, "api-password"),
        "Security-kept-1",
        decoded(wazuh, m.CERTS, "manager-key.pem").splitlines()[1],
    ]
    shown = json.dumps(planned) + json.dumps(
        [r.model_dump(mode="json") for r in await records(wazuh)]
    )
    assert not [h for h in hidden if h in shown]
    assert planned["warnings"] == ["Agents outside this cluster can't reach a ClusterIP Service."]
    assert [r.action for r in await records(wazuh)] == ["wazuh_install"]


async def test_a_second_install_is_refused(wazuh):
    pat = operator(wazuh, "pat", "dev-a")
    await installed(wazuh, pat)
    r = await plan(wazuh, pat, kind="install")
    assert r.status_code == 409
    assert r.json()["detail"]["code"] == "plan_refused"
    assert "already installed" in r.json()["detail"]["message"]
    r = await plan(wazuh, pat, kind="install", namespace="a-wazuh")  # one Wazuh per cluster
    assert r.status_code == 409 and "namespace wazuh" in r.json()["detail"]["message"]


async def test_an_install_that_stopped_halfway_keeps_what_it_made(wazuh):
    pat = operator(wazuh, "pat", "dev-a")
    await installed(wazuh, pat)
    objects = wazuh.fakes["dev-a"].objects
    password = decoded(wazuh, m.LOGINS, "enrollment-password")
    for kind, name in (("statefulsets.apps", m.MANAGER), ("daemonsets.apps", m.AGENT)):
        del objects[kind][("wazuh", name)]
    r = await plan(wazuh, pat, kind="install")
    assert r.status_code == 200, r.text
    assert any("Keep " in line for line in r.json()["summary"])
    assert (await apply(wazuh, pat, r.json())).json()["outcome"] == "succeeded"
    assert ("wazuh", m.MANAGER) in objects["statefulsets.apps"]
    assert decoded(wazuh, m.LOGINS, "enrollment-password") == password
    assert decoded(wazuh, m.AGENT, "enrollment-password") == password
    del objects["statefulsets.apps"][("wazuh", m.MANAGER)]
    objects["configmaps"][("wazuh", m.MANAGER_CONFIG)]["metadata"]["labels"] = {}
    r = await plan(wazuh, pat, kind="install")
    assert r.status_code == 409 and "isn't OmniKrux's" in r.json()["detail"]["message"]


async def test_agents_and_config_need_operator_on_the_whole_cluster(wazuh):
    pat = operator(wazuh, "pat", "dev-a")
    await installed(wazuh, pat)
    sam = person("sam", Grant("operator", "kubernetes", wazuh.ids["dev-a"], "wazuh"))
    for body in (
        {"kind": "agents", "manager_address": "10.0.0.5"},
        {"kind": "config", "source_id": "github", "block": "<a/>"},
    ):
        r = await plan(wazuh, sam, **body)
        assert r.status_code == 403, (body, r.text)


async def test_agents_use_the_install_password(wazuh):
    pat = operator(wazuh, "pat", "dev-a")
    await installed(wazuh, pat, agents_on_nodes=False)
    assert ("wazuh", m.AGENT) not in wazuh.fakes["dev-a"].objects["daemonsets.apps"]
    r = await plan(wazuh, pat, kind="agents", manager_address="10.0.0.5", agent_group="nodes")
    assert r.status_code == 200, r.text
    assert (await apply(wazuh, pat, r.json())).json()["outcome"] == "succeeded"
    ds = wazuh.fakes["dev-a"].objects["daemonsets.apps"][("wazuh", m.AGENT)]
    env = {
        e["name"]: e.get("value") for e in ds["spec"]["template"]["spec"]["containers"][0]["env"]
    }
    assert env["WAZUH_MANAGER_SERVER"] == "10.0.0.5" and env["WAZUH_AGENT_GROUP"] == "nodes"
    script = wazuh.fakes["dev-a"].objects["configmaps"][("wazuh", m.AGENT)]["data"]
    assert "/host/var/log/syslog" in script["host-logs.sh"]
    assert decoded(wazuh, m.AGENT, "enrollment-password") == decoded(
        wazuh, m.LOGINS, "enrollment-password"
    )


async def test_agents_for_a_wazuh_elsewhere_need_its_password(wazuh):
    pat = operator(wazuh, "pat", "dev-a")
    r = await plan(wazuh, pat, kind="agents", manager_address="wazuh.example.test")
    assert r.status_code == 422
    assert (
        r.json()["detail"]["message"]
        == "Give the enrollment password of the Wazuh the agents join."
    )
    r = await plan(
        wazuh, pat, kind="agents", manager_address="wazuh.example.test", enrollment_password="pw-1"
    )
    assert r.status_code == 200, r.text
    assert (await apply(wazuh, pat, r.json())).json()["outcome"] == "succeeded"
    assert ("", "wazuh") in wazuh.fakes["dev-a"].objects["namespaces"]
    assert decoded(wazuh, m.AGENT, "enrollment-password") == "pw-1"


async def test_config_adds_the_block_the_files_and_restarts(wazuh):
    pat = operator(wazuh, "pat", "dev-a")
    await installed(wazuh, pat)
    block = "<wodle name='aws-s3'><disabled>no</disabled></wodle>"
    files = {"aws-cloudtrail-credentials": "[default]\naws_secret_access_key = s3cr3t-value\n"}
    r = await plan(
        wazuh, pat, kind="config", source_id="aws-cloudtrail", block=block, secret_files=files
    )
    assert r.status_code == 200, r.text
    assert "s3cr3t-value" not in r.text
    done = await apply(wazuh, pat, r.json())
    assert done.json()["outcome"] == "succeeded", done.text
    objects = wazuh.fakes["dev-a"].objects
    conf = objects["configmaps"][("wazuh", m.MANAGER_CONFIG)]["data"]["ossec.conf"]
    assert m.sources_in(conf) == ["aws-cloudtrail"] and block in conf
    assert (
        decoded(wazuh, m.SOURCES, "aws-cloudtrail-credentials")
        == files["aws-cloudtrail-credentials"]
    )
    template = objects["statefulsets.apps"][("wazuh", m.MANAGER)]["spec"]["template"]
    assert template["metadata"]["annotations"]
    audit = json.dumps([r.model_dump(mode="json") for r in await records(wazuh)])
    assert "s3cr3t-value" not in audit

    again = await plan(wazuh, pat, kind="config", source_id="aws-cloudtrail", block="<a/>")
    assert (await apply(wazuh, pat, again.json())).json()["outcome"] == "succeeded"
    conf = objects["configmaps"][("wazuh", m.MANAGER_CONFIG)]["data"]["ossec.conf"]
    assert m.sources_in(conf) == ["aws-cloudtrail"] and block not in conf


async def test_config_without_an_install(wazuh):
    pat = operator(wazuh, "pat", "dev-a")
    r = await plan(wazuh, pat, kind="config", source_id="github", block="<a/>")
    assert r.status_code == 404 and r.json()["detail"]["code"] == "not_installed"


@pytest.mark.parametrize(
    "body",
    [
        {"kind": "install", "namespace": "Bad_Name"},
        {"kind": "install", "agent_group": "a b"},
        {"kind": "agents", "manager_address": "-x"},
        {"kind": "config", "source_id": "a b", "block": "<a/>"},
        {"kind": "config", "source_id": "github", "block": "<a>"},
        {"kind": "config", "source_id": "github", "block": "<!DOCTYPE x><a/>"},
        {"kind": "config", "source_id": "github", "block": "<ossec_config/>"},
        {"kind": "config", "source_id": "github", "block": "<a/>", "secret_files": {"../x": "1"}},
        {"kind": "config", "source_id": "github", "block": "<a/>", "secret_files": {"..": "1"}},
        {
            "kind": "config",
            "source_id": "github",
            "block": "<a/>",
            "secret_files": {f"f{i}": "x" * 60_000 for i in range(7)},
        },
    ],
)
async def test_bad_asks_are_refused_in_words(wazuh, body):
    r = await plan(wazuh, operator(wazuh, "pat", "dev-a"), **body)
    assert r.status_code == 422
    assert r.json()["detail"]["code"] == "invalid" and r.json()["detail"]["message"]


async def test_a_plan_needs_a_person(wazuh):
    r = await wazuh.client.post(
        "/internal/wazuh/plan", json={"cluster_id": wazuh.ids["dev-a"], "kind": "install"}
    )
    assert r.status_code == 403 and r.json()["detail"]["code"] == "needs_person"


async def test_compliance_waits_for_a_second_person_on_a_dev_cluster(wazuh, switch):  # noqa: F811
    pat = operator(wazuh, "pat", "dev-a")
    r = await plan(wazuh, pat, kind="install")
    assert r.json()["apply_label"] == "Ask for approval"
    done = await apply(wazuh, pat, r.json(), reason="Security install")
    assert done.json()["outcome"] == "pending", done.text
    assert ("wazuh", m.MANAGER) not in wazuh.fakes["dev-a"].objects["statefulsets.apps"]


async def test_a_namespace_operator_never_approves_a_config_change(wazuh, switch):  # noqa: F811
    pat, kim = operator(wazuh, "pat", "dev-a"), operator(wazuh, "kim", "dev-a")
    r = await plan(wazuh, pat, kind="install")
    request_id = (await apply(wazuh, pat, r.json(), reason="Security install")).json()["request_id"]
    assert (await decide(wazuh, kim, request_id, "approve")).status_code == 200
    r = await plan(wazuh, pat, kind="config", source_id="github", block="<a/>")
    assert r.status_code == 200, r.text
    request_id = (await apply(wazuh, pat, r.json(), reason="Add GitHub")).json()["request_id"]
    sam = person("sam", Grant("operator", "kubernetes", wazuh.ids["dev-a"], "wazuh"))
    assert (await decide(wazuh, sam, request_id, "approve")).status_code == 403


async def test_only_a_namespace_labelled_ours_holds_the_install(wazuh):
    pat = operator(wazuh, "pat", "dev-a")
    objects = wazuh.fakes["dev-a"].objects
    fake = {"apiVersion": "apps/v1", "kind": "StatefulSet", "spec": {},
            "metadata": {"name": m.MANAGER, "namespace": "aaa", "labels": dict(m.LABELS)}}  # fmt: skip
    objects["namespaces"][("", "aaa")] = {"metadata": {"name": "aaa"}}
    objects["statefulsets.apps"][("aaa", m.MANAGER)] = fake  # a namespace Operator's own
    await installed(wazuh, pat)  # not taken for an install
    assert objects["namespaces"][("", "wazuh")]["metadata"]["labels"] == m.LABELS
    r = await plan(wazuh, pat, kind="config", source_id="github", block="<a/>")
    assert r.status_code == 200 and r.json()["target"]["namespace"] == "wazuh"
    objects["namespaces"][("", "aaa")]["metadata"]["labels"] = dict(m.LABELS)
    r = await plan(wazuh, pat, kind="config", source_id="github", block="<a/>")
    assert r.status_code == 502 and "Two Wazuh installs" in r.json()["detail"]["message"]


async def test_two_installs_planned_at_once_apply_one(wazuh):
    pat = operator(wazuh, "pat", "dev-a")
    first = (await plan(wazuh, pat, kind="install")).json()
    second = (await plan(wazuh, pat, kind="install", namespace="wazuh2")).json()
    assert (await apply(wazuh, pat, first)).json()["outcome"] == "succeeded"
    done = await apply(wazuh, pat, second)
    assert done.status_code == 409 and "namespace wazuh" in done.text, done.text
    assert ("wazuh2", m.MANAGER) not in wazuh.fakes["dev-a"].objects["statefulsets.apps"]


async def test_agents_that_stopped_halfway_can_be_planned_again(wazuh):
    pat = operator(wazuh, "pat", "dev-a")
    await installed(wazuh, pat)
    del wazuh.fakes["dev-a"].objects["daemonsets.apps"][("wazuh", m.AGENT)]
    r = await plan(wazuh, pat, kind="agents", manager_address="10.0.0.5", enrollment_password="x")
    assert r.status_code == 409 and "another enrollment password" in r.json()["detail"]["message"]
    r = await plan(wazuh, pat, kind="agents", manager_address="10.0.0.5")
    assert r.status_code == 200, r.text
    assert (await apply(wazuh, pat, r.json())).json()["outcome"] == "succeeded"
    assert ("wazuh", m.AGENT) in wazuh.fakes["dev-a"].objects["daemonsets.apps"]
