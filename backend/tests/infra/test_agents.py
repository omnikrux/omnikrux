"""Wazuh agent installs on VMs: the machines read, plans and their checks, the runs on fake AWS
Systems Manager and Azure Run Command, compliance mode's second person, expiry and restarts."""

import asyncio
import json
from datetime import timedelta

import pytest

from omnikrux.audit.store import SYSTEM_ACTOR
from omnikrux.cloud.http import CloudError
from omnikrux.infra import agents
from omnikrux.infra.models import Account, AgentPlan, Resource
from tests.infra.conftest import NOW
from tests.infra.test_approvals import who

AWS_KEYS = {"access_key_id": "a", "secret_access_key": "b",
            "expires_at": "2099-01-01T00:00:00+00:00"}  # fmt: skip
AZURE = {"kind": "bearer", "token": "t", "expires_at": "2099-01-01T00:00:00+00:00",
         "tenant_id": "ten", "subscription_id": "sub"}  # fmt: skip
SECRET = "Enr0ll#Pass"
AZ_VM = "/subscriptions/sub/resourceGroups/rg/providers/Microsoft.Compute/virtualMachines/win1"


class Ssm:
    """Systems Manager: SSM agents online by instance id, one command and its result."""

    def __init__(self):
        self.online = {"i-1"}
        self.calls: list[tuple[str, dict]] = []
        self.result, self.code, self.pending = "Success", 0, 1
        self.fail: dict[str, Exception] = {}

    def __call__(self, service, op, action, region, endpoints, keys, **p):
        self.calls.append((op, p))
        if op in self.fail:
            raise self.fail.pop(op)
        match op:
            case "describe_instance_information":
                ids = p["Filters"][0]["Values"]
                return {"InstanceInformationList": [{"InstanceId": i, "PingStatus": "Online"}
                                                    for i in ids if i in self.online]}  # fmt: skip
            case "send_command":
                return {"Command": {"CommandId": "c1"}}
            case "get_command_invocation":
                if self.pending:
                    self.pending -= 1
                    raise CloudError("not there yet", status=400)  # InvocationDoesNotExist
                return {"Status": self.result, "ResponseCode": self.code}
        return {}


class Arm:
    """Azure Run Command: every run ends in `state` with `code`."""

    def __init__(self):
        self.calls: list[tuple[str, str, dict | None]] = []
        self.state, self.code = "Succeeded", 0

    async def json(self, method, url, *, cloud, action, headers=None, json_body=None, **_):
        self.calls.append((method, str(url), json_body))
        if method == "GET":
            return {"properties": {"instanceView": {"executionState": self.state,
                                                    "exitCode": self.code}}}  # fmt: skip
        return {}

    async def text(self, method, url, *, cloud, action, headers=None, **_):
        self.calls.append((method, str(url), None))
        return ""

    async def close(self):
        pass


def vm(rid, account, provider, native, *, state="running", os_="linux", kind="vm", ips=()):
    return Resource(id=rid, account_id=account, provider=provider, native_id=native, name=rid,
                    type="vm", kind=kind, scope="s", region="eu-west-1", state=state,
                    ips=list(ips), facts={"os": os_, "os_detail": f"{os_} image"},
                    first_seen=NOW, last_seen=NOW)  # fmt: skip


@pytest.fixture
async def cloud(infra):
    ssm, arm = Ssm(), Arm()
    state = infra.app.state
    state.aws_call, state.http = ssm, arm

    async def nap(_):
        pass

    state.sleep = nap
    infra.hub.accounts = [
        {"id": i, "provider": p, "name": i, "scope": s}
        for i, p, s in (("aws1", "aws", "111"), ("aws1w", "aws", "111"),
                        ("az1", "azure", "t"), ("az1w", "azure", "t"))
    ]  # fmt: skip
    infra.hub.lend |= {"aws1w": AWS_KEYS, "az1w": AZURE}
    async with state.sessionmaker() as session:
        session.add_all([
            Account(id="aws1", provider="aws", name="Shop AWS", write_login_id="aws1w"),
            Account(id="aws2", provider="aws", name="Read only"),
            Account(id="az1", provider="azure", name="Contoso", write_login_id="az1w"),
            Account(id="gcp1", provider="gcp", name="Shop GCP", write_login_id="g"),
            vm("web", "aws1", "aws", "arn:aws:ec2:eu-west-1:111:instance/i-1",
               ips=["10.0.0.5", "3.3.3.3"]),
            vm("quiet", "aws1", "aws", "arn:aws:ec2:eu-west-1:111:instance/i-2"),
            vm("stopped", "aws1", "aws", "arn:aws:ec2:eu-west-1:111:instance/i-3",
               state="stopped"),
            vm("other", "aws2", "aws", "arn:aws:ec2:eu-west-1:222:instance/i-4"),
            vm("win1", "az1", "azure", AZ_VM, os_="windows"),
            vm("g1", "gcp1", "gcp", "projects/p/zones/z/instances/g1"),
            vm("disk1", "aws1", "aws", "arn:aws:ec2:eu-west-1:111:volume/v-1", kind="disk"),
        ])  # fmt: skip
        await session.commit()
    infra.ssm, infra.arm = ssm, arm
    return infra


async def make(cloud, ids, headers=None, **body) -> dict:
    payload = {"machine_ids": ids, "manager_address": "wazuh.example.com",
               "agent_group": "web", "enrollment_password": SECRET} | body  # fmt: skip
    answer = await cloud.client.post("/internal/agents/plan", json=payload,
                                     headers=headers or who("ana"))  # fmt: skip
    assert answer.status_code == 200, answer.text
    assert SECRET not in answer.text
    return answer.json()


async def ended(cloud, plan_id) -> dict:
    await asyncio.gather(*list(cloud.app.state.agent_tasks))
    answer = await cloud.client.get(f"/api/infra/agents/{plan_id}")
    assert answer.status_code == 200, answer.text
    return answer.json()


def records(cloud, action: str) -> list[dict]:
    return [r for r in cloud.hub.audit if r["action"] == action]


async def test_machines_lists_vms_with_ips_os_and_why_not(cloud):
    answer = await cloud.client.get("/internal/machines")
    assert answer.status_code == 200, answer.text
    body = answer.json()
    found = {m["id"]: m for m in body["items"]}
    assert body["truncated"] is False and "disk1" not in found
    web = found["web"]
    assert web["private_ips"] == ["10.0.0.5"] and web["public_ips"] == ["3.3.3.3"]
    assert (web["os"], web["os_detail"], web["account_name"]) == (
        "linux",
        "linux image",
        "Shop AWS",
    )
    assert (web["one_click"], web["why_not"]) == ("aws-ssm", None)
    assert found["win1"]["one_click"] == "azure-run-command" and found["win1"]["os"] == "windows"
    assert found["g1"]["why_not"] == agents.OTHER_CLOUD and found["g1"]["one_click"] is None
    assert found["other"]["why_not"] == agents.NO_WRITER
    assert found["stopped"]["why_not"] == agents.NOT_RUNNING


async def test_a_plan_masks_the_password_and_gives_the_rest_a_command(cloud):
    plan = await make(cloud, ["web", "win1", "quiet", "g1", "nope"])
    assert plan["approval"] == "none"
    ready = {m["id"]: m for m in plan["machines"]}
    assert set(ready) == {"web", "win1"}
    assert ready["web"]["method"] == "aws-ssm" and "dpkg -i" in ready["web"]["command_masked"]
    assert "WAZUH_REGISTRATION_PASSWORD='********'" in ready["web"]["command_masked"]
    assert "msiexec.exe" in ready["win1"]["command_masked"]
    skipped = {s["id"]: s for s in plan["skipped"]}
    assert skipped["quiet"]["why_not"] == agents.SSM_OFFLINE
    assert skipped["g1"]["why_not"] == agents.OTHER_CLOUD
    assert skipped["nope"]["why_not"] == agents.GONE
    assert agents.PLACEHOLDER in skipped["g1"]["command"]
    assert "https://packages.wazuh.com/4.x/" in skipped["g1"]["command"]
    async with cloud.app.state.sessionmaker() as session:
        row = await session.get(AgentPlan, plan["plan_id"])
        assert SECRET.encode() not in row.secret
        assert SECRET not in json.dumps([row.machines, row.skipped])


async def test_an_ssm_check_the_login_may_not_make_says_what_to_grant(cloud):
    cloud.ssm.fail["describe_instance_information"] = CloudError("AWS refused.", status=403)
    plan = await make(cloud, ["web"])
    assert plan["machines"] == []
    assert plan["skipped"][0]["why_not"] == f"AWS refused. {agents.SSM_RIGHTS}"


@pytest.mark.parametrize(
    "body",
    [
        {"manager_address": "wazuh.example.com; rm -rf /"},
        {"manager_address": "$(id)"},
        {"agent_group": ".."},
        {"agent_group": "web group"},
        {"enrollment_password": "it's"},
        {"enrollment_password": "has space"},
        {"enrollment_password": "a$b"},
        {"enrollment_password": "{{ssm:/prod/db/password}}"},
        {"machine_ids": []},
        {"machine_ids": ["x"] * 1001},
    ],
)
async def test_a_value_that_could_leave_its_quotes_is_refused(cloud, body):
    payload = {"machine_ids": ["web"], "manager_address": "wazuh.example.com",
               "agent_group": "web"} | body  # fmt: skip
    answer = await cloud.client.post("/internal/agents/plan", json=payload, headers=who("ana"))
    assert answer.status_code == 422
    assert body.get("enrollment_password", "\0") not in answer.text


@pytest.mark.parametrize(("role", "environment"), [("viewer", None), ("operator", "e1")])
async def test_a_plan_needs_operator_in_cloud(cloud, role, environment):
    payload = {"machine_ids": ["web"], "manager_address": "w", "agent_group": "g"}
    headers = who("ana", role, environment)
    answer = await cloud.client.post("/internal/agents/plan", json=payload, headers=headers)
    assert answer.status_code == 403


async def test_install_runs_on_aws_and_azure_and_is_audited(cloud):
    plan = await make(cloud, ["web", "win1"])
    answer = await cloud.client.post(f"/api/infra/agents/{plan['plan_id']}/apply",
                                     headers=who("ana"))  # fmt: skip
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "running"
    status = await ended(cloud, plan["plan_id"])
    assert status["status"] == "done"
    assert {m["status"] for m in status["machines"]} == {"done"}
    sent = next(p for op, p in cloud.ssm.calls if op == "send_command")
    assert sent["InstanceIds"] == ["i-1"] and sent["DocumentName"] == "AWS-RunShellScript"
    assert f"WAZUH_REGISTRATION_PASSWORD='{SECRET}'" in "\n".join(sent["Parameters"]["commands"])
    methods = [method for method, url, _ in cloud.arm.calls if url.startswith(
        f"https://management.azure.com{AZ_VM}/runCommands/omnikrux-wazuh-")]  # fmt: skip
    assert methods == ["PUT", "GET", "DELETE"]
    script = cloud.arm.calls[0][2]["properties"]["source"]["script"]
    assert f"'WAZUH_REGISTRATION_PASSWORD={SECRET}'" in script
    (record,) = records(cloud, "infra_agent_install")
    assert record["outcome"] == "succeeded" and record["actor"] == "ana"
    assert record["name"] == "2 VMs" and record["kind"] == "vm" and SECRET not in json.dumps(record)
    async with cloud.app.state.sessionmaker() as session:
        assert (await session.get(AgentPlan, plan["plan_id"])).secret is None
    again = await cloud.client.post(f"/api/infra/agents/{plan['plan_id']}/apply",
                                    headers=who("ana"))  # fmt: skip
    assert again.status_code == 409


async def test_a_failed_vm_fails_the_install_with_a_plain_reason(cloud):
    cloud.ssm.result, cloud.ssm.code = "Failed", 2
    plan = await make(cloud, ["web", "win1"])
    await cloud.client.post(f"/api/infra/agents/{plan['plan_id']}/apply", headers=who("ana"))
    status = await ended(cloud, plan["plan_id"])
    assert status["status"] == "failed"
    by = {m["id"]: m for m in status["machines"]}
    assert by["web"] == {"id": "web", "status": "failed",
                         "message": "The install script ended with code 2."}  # fmt: skip
    assert by["win1"]["status"] == "done"
    (record,) = records(cloud, "infra_agent_install")
    assert (record["outcome"], record["message"]) == ("failed", "1 of 2 VMs failed")


async def test_an_install_that_breaks_still_ends_and_drops_the_password(cloud, monkeypatch):
    async def broken(*_):
        raise RuntimeError("the database went away")

    monkeypatch.setattr(agents, "_each", broken)
    plan = await make(cloud, ["web"])
    await cloud.client.post(f"/api/infra/agents/{plan['plan_id']}/apply", headers=who("ana"))
    status = await ended(cloud, plan["plan_id"])
    assert status["status"] == "failed"
    assert status["machines"] == [{"id": "web", "status": "failed", "message": agents.STOPPED}]
    async with cloud.app.state.sessionmaker() as session:
        assert (await session.get(AgentPlan, plan["plan_id"])).secret is None
    (record,) = records(cloud, "infra_agent_install")
    assert record["outcome"] == "failed"


async def test_a_plan_with_nothing_to_run_keeps_no_password(cloud):
    plan = await make(cloud, ["stopped"])
    assert plan["machines"] == []
    async with cloud.app.state.sessionmaker() as session:
        assert (await session.get(AgentPlan, plan["plan_id"])).secret is None


async def test_no_audit_no_install(cloud):
    plan = await make(cloud, ["web"])
    cloud.hub.audit_down = True
    answer = await cloud.client.post(f"/api/infra/agents/{plan['plan_id']}/apply",
                                     headers=who("ana"))  # fmt: skip
    assert answer.status_code == 503
    assert (await ended(cloud, plan["plan_id"]))["status"] == "ready"
    assert "send_command" not in [op for op, _ in cloud.ssm.calls]


async def test_with_compliance_on_a_second_person_decides(cloud):
    cloud.hub.compliance = True
    plan = await make(cloud, ["web"])
    assert plan["approval"] == "second_person"
    url = f"/api/infra/agents/{plan['plan_id']}"
    assert (await cloud.client.post(f"{url}/apply", headers=who("ana"))).status_code == 422
    answer = await cloud.client.post(f"{url}/apply", json={"reason": "SIEM rollout"},
                                     headers=who("ana"))  # fmt: skip
    assert answer.status_code == 200, answer.text
    assert answer.json()["status"] == "approval" and answer.json()["approval"]["mine"] is True
    assert records(cloud, "change_request")[0]["name"] == "web"
    assert "send_command" not in [op for op, _ in cloud.ssm.calls]
    assert (
        await cloud.client.post(f"{url}/approve", json={}, headers=who("ana"))
    ).status_code == 403
    viewer = who("bob", "viewer")
    assert (await cloud.client.post(f"{url}/approve", json={}, headers=viewer)).status_code == 403
    seen = (await cloud.client.get(url, headers=who("bob"))).json()
    assert seen["approval"]["can_decide"] is True and seen["approval"]["requested_by"] == "Ana"
    answer = await cloud.client.post(f"{url}/approve", json={"reason": "ok"}, headers=who("bob"))
    assert answer.status_code == 200, answer.text
    assert (await ended(cloud, plan["plan_id"]))["status"] == "done"
    (record,) = records(cloud, "infra_agent_install")
    assert record["actor"] == "ana" and record["details"]["approved_by"] == "bob"
    assert record["details"]["reason"] == "SIEM rollout"
    assert records(cloud, "change_review")[0]["details"]["decision"] == "approved"


async def test_a_rejection_needs_a_reason_and_ends_the_plan(cloud):
    cloud.hub.compliance = True
    plan = await make(cloud, ["web"])
    url = f"/api/infra/agents/{plan['plan_id']}"
    await cloud.client.post(f"{url}/apply", json={"reason": "rollout"}, headers=who("ana"))
    assert (
        await cloud.client.post(f"{url}/reject", json={}, headers=who("bob"))
    ).status_code == 422
    answer = await cloud.client.post(f"{url}/reject", json={"reason": "wrong group"},
                                     headers=who("bob"))  # fmt: skip
    assert answer.status_code == 200 and answer.json()["status"] == "rejected"
    async with cloud.app.state.sessionmaker() as session:
        assert (await session.get(AgentPlan, plan["plan_id"])).secret is None
    assert (
        await cloud.client.post(f"{url}/approve", json={}, headers=who("bob"))
    ).status_code == 409


async def test_requests_and_unused_plans_expire_after_a_day(cloud):
    cloud.hub.compliance = True
    asked, unused = await make(cloud, ["web"]), await make(cloud, ["win1"])
    url = f"/api/infra/agents/{asked['plan_id']}"
    await cloud.client.post(f"{url}/apply", json={"reason": "rollout"}, headers=who("ana"))
    state = cloud.app.state
    await agents.expire(state)
    assert (await cloud.client.get(url)).json()["status"] == "approval"
    state.clock = lambda: NOW + timedelta(hours=24, minutes=1)
    await agents.expire(state)
    assert (await cloud.client.get(url)).json()["status"] == "expired"
    assert (await ended(cloud, unused["plan_id"]))["status"] == "expired"
    (review,) = records(cloud, "change_review")
    assert review["actor"] == SYSTEM_ACTOR and review["details"]["decision"] == "expired"
    state.clock = lambda: NOW + timedelta(days=31)
    await agents.expire(state)
    assert (await cloud.client.get(url)).status_code == 404


async def test_an_install_cut_by_a_restart_ends_failed(cloud):
    plan = await make(cloud, ["web", "win1"])
    state = cloud.app.state
    record = await state.audit.begin_app(agents.AppAuditEntry(
        "ana", "infra", "infra_agent_install", "vm", "2 VMs", {}))  # fmt: skip
    async with state.sessionmaker() as session:
        row = await session.get(AgentPlan, plan["plan_id"])
        row.status, row.audit_id = "running", record
        row.machines = [row.machines[0] | {"status": "done"}, row.machines[1]]
        await session.commit()
    await agents.recover(state)
    status = (await cloud.client.get(f"/api/infra/agents/{plan['plan_id']}")).json()
    assert status["status"] == "failed"
    assert [m["message"] for m in status["machines"]] == [None, agents.RESTARTED]
    assert cloud.hub.audit[record - 1]["outcome"] == "failed"
