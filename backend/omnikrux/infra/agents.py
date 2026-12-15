"""Wazuh agents on VMs: the `machines` read and install plans for Security. An AWS VM installs
through Systems Manager Run Command, an Azure VM through Run Command, both with the account's
write login and nothing else changed on the VM; any other VM gets the command to copy. A plan is
made through `/internal` (Security relays it with the person), then applied, approved or rejected
from the browser under `/api/infra/agents`. With compliance mode on, an install waits for a
second person with Operator in Cloud for a day, as a Cloud change does (`approvals`)."""

import asyncio
import ipaddress
import logging
import re
import uuid
from collections import defaultdict
from datetime import datetime, timedelta
from urllib.parse import quote

from fastapi import APIRouter, Request
from pydantic import BaseModel, ConfigDict
from sqlalchemy import delete, select

from omnikrux.audit.store import (
    SYSTEM_ACTOR,
    AppAuditEntry,
    AuditUnavailable,
    actor_of,
    no_audit_message,
)
from omnikrux.cloud.http import CloudError
from omnikrux.infra import approvals
from omnikrux.infra.approvals import fail
from omnikrux.infra.models import Account, AgentPlan, Resource, utc
from omnikrux.infra.providers.aws import _call, _keys
from omnikrux.infra.providers.base import backoff, pick
from omnikrux.infra.routes import Session
from omnikrux.infra.snapshots import ctx_for
from omnikrux.security import compliance
from omnikrux.security.identity import Identity, can, identity_of

log = logging.getLogger(__name__)

internal = APIRouter(prefix="/internal")
browser = APIRouter(prefix="/agents")  # in `routes.router`, behind its guards

VERSION = "4.14.11-1"
PACKAGES = "https://packages.wazuh.com/4.x"
METHOD = {"aws": "aws-ssm", "azure": "azure-run-command"}
CAP = 5000  # shortcut: the machines read stops at 5,000 VMs, page it when an install has more
MOST = 1000  # VMs in one plan
TIMEOUT = 900  # seconds a VM's install may take
POLL = 10.0
POLLS = TIMEOUT // int(POLL) + 6  # a minute past the cloud's own timeout
PARALLEL = 10
READY_FOR = timedelta(hours=24)  # an unused plan expires, its password with it
KEEP = timedelta(days=30)  # an ended plan is removed after this
MASK = "********"
PLACEHOLDER = "REPLACE_WITH_SECRET"
OTHER_CLOUD = "Install from OmniKrux works on AWS and Azure; copy the command"
NO_WRITER = "Needs a write login for this account"
NOT_RUNNING = "The VM is not running."
GONE = "This VM is no longer in the inventory."
SSM_OFFLINE = "The SSM agent on this VM is not online. Start it, or copy the command."
SSM_RIGHTS = "The write login needs ssm:DescribeInstanceInformation and ssm:SendCommand."
RESTARTED = "OmniKrux restarted while this ran. Check the VM; the install may have finished."
NEEDS_OPERATOR = "Installing an agent needs Operator in Cloud."
NOT_READY = "This install can't start now. Plan it again."
EXPIRED = "This plan expired. Plan it again."
STOPPED = "The install stopped before it ended. Check the VM; it may have finished."
OPEN = ("ready", "approval", "running")

MANAGER = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9.:-]{0,251}[A-Za-z0-9])?")
GROUP = re.compile(r"[A-Za-z0-9_.-]{1,255}")
SECRET = re.compile(r"[\x21-\x7e]{1,128}")
UNSAFE = set("'\"`$\\{}")  # shell and PowerShell quotes; {{ssm:...}} would read a parameter


class PlanBody(BaseModel):
    model_config = ConfigDict(extra="forbid")
    machine_ids: list[str]
    manager_address: str
    agent_group: str
    enrollment_password: str | None = None


# the machines read


def _ips(r: Resource) -> tuple[list[str], list[str]]:
    private, public = [], []
    for ip in r.ips or []:
        try:
            (private if ipaddress.ip_address(ip).is_private else public).append(ip)
        except ValueError:
            continue
    return private, public


def _os(r: Resource) -> str | None:
    found = (r.facts or {}).get("os")
    return found if found in ("linux", "windows") else None


def _why_not(r: Resource, account: Account | None) -> str | None:
    if r.provider not in METHOD:
        return OTHER_CLOUD
    if account is None or account.write_login_id is None:
        return NO_WRITER
    if r.state != "running":
        return NOT_RUNNING
    return None


def machine_out(r: Resource, account: Account | None) -> dict:
    private, public = _ips(r)
    why = _why_not(r, account)
    return {
        "id": r.id,
        "account_id": r.account_id,
        "account_name": account.name if account else r.account_id,
        "provider": r.provider,
        "name": r.name,
        "region": r.region,
        "state": r.state,
        "private_ips": private,
        "public_ips": public,
        "os": _os(r),
        "os_detail": (r.facts or {}).get("os_detail"),
        "one_click": None if why else METHOD[r.provider],
        "why_not": why,
    }


def _vms():
    return select(Resource, Account).outerjoin(Account, Account.id == Resource.account_id)


@internal.get("/machines")
async def machines(session: Session) -> dict:
    query = _vms().where(Resource.kind == "vm").order_by(Resource.name, Resource.id)
    rows = (await session.execute(query.limit(CAP + 1))).all()
    return {"items": [machine_out(r, a) for r, a in rows[:CAP]], "truncated": len(rows) > CAP}


# the install command


def command(os_: str | None, manager: str, group: str, secret: str | None) -> str:
    """The script for the VM's OS (Linux when unknown); the values were checked by `_check`."""
    if os_ == "windows":
        msi = f"{PACKAGES}/windows/wazuh-agent-{VERSION}.msi"
        args = f"'/i',$f,'/q','WAZUH_MANAGER={manager}','WAZUH_AGENT_GROUP={group}'"
        if secret:
            args += f",'WAZUH_REGISTRATION_PASSWORD={secret}'"
        lines = [
            "$ErrorActionPreference = 'Stop'",
            "$ProgressPreference = 'SilentlyContinue'",
            "[Net.ServicePointManager]::SecurityProtocol = [Net.SecurityProtocolType]::Tls12",
            "$d = Join-Path $env:SystemRoot ('Temp\\omnikrux-' + [guid]::NewGuid())",
            "New-Item -ItemType Directory -Path $d | Out-Null",
            f"$f = Join-Path $d 'wazuh-agent-{VERSION}.msi'",
            f"Invoke-WebRequest -UseBasicParsing -Uri '{msi}' -OutFile $f",
            f"$p = Start-Process msiexec.exe -Wait -PassThru -ArgumentList {args}",
            'if ($p.ExitCode -ne 0) { throw "msiexec ended with code $($p.ExitCode)" }',
            "Remove-Item -Recurse -Force $d",
            "Start-Service -Name WazuhSvc",
        ]
    else:
        env = f"WAZUH_MANAGER='{manager}' WAZUH_AGENT_GROUP='{group}'"
        if secret:
            env += f" WAZUH_REGISTRATION_PASSWORD='{secret}'"
        deb = f"{PACKAGES}/apt/pool/main/w/wazuh-agent/wazuh-agent_{VERSION}_$D.deb"
        lines = [
            "set -e",
            'S=; [ "$(id -u)" = 0 ] || S=sudo',
            'case "$(uname -m)" in aarch64|arm64) D=arm64 R=aarch64;; *) D=amd64 R=x86_64;; esac',
            'T="$(mktemp -d)"',
            "if command -v dpkg >/dev/null 2>&1; then",
            f'  curl -fsSL -o "$T/wazuh-agent.deb" "{deb}"',
            f'  $S env {env} dpkg -i "$T/wazuh-agent.deb"',
            "else",
            f'  curl -fsSL -o "$T/wazuh-agent.rpm" "{PACKAGES}/yum/wazuh-agent-{VERSION}.$R.rpm"',
            f'  $S env {env} rpm -Uvh --replacepkgs "$T/wazuh-agent.rpm"',
            "fi",
            'rm -rf "$T"',
            "$S systemctl daemon-reload",
            "$S systemctl enable wazuh-agent",
            "$S systemctl start wazuh-agent",
        ]
    return "\n".join(lines)


def _check(body: PlanBody) -> str | None:
    """422 for a value that could break out of the script's quotes; the password, or None."""
    ids = body.machine_ids
    if not ids or len(ids) > MOST or any(not i or len(i) > 400 for i in ids):
        raise fail(422, "machines", "Choose between 1 and 1,000 VMs.")
    if not MANAGER.fullmatch(body.manager_address):
        raise fail(422, "manager_address", "Enter the Wazuh manager as a host name or IP address.")
    if not GROUP.fullmatch(body.agent_group) or body.agent_group in (".", ".."):
        raise fail(422, "agent_group",
                   "Enter an agent group of letters, digits, dots, dashes or underscores.")  # fmt: skip
    secret = body.enrollment_password or None
    if secret is not None and (not SECRET.fullmatch(secret) or UNSAFE & set(secret)):
        raise fail(422, "enrollment_password",
                   "The enrollment password can't hold spaces, quotes, $, `, \\, { or }. "
                   "Use up to 128 other characters.")  # fmt: skip
    return secret


def _instance(native_id: str) -> str:
    return native_id.rsplit("/", 1)[-1]  # the instance ARN ends with its id


async def _ssm_offline(state, rows: list[Resource]) -> dict[str, str]:
    """Resource id -> why not, for the AWS VMs whose SSM agent is not online."""
    by = defaultdict(list)
    for r in rows:
        by[(r.account_id, r.region)].append(r)

    async def one(account_id: str, region: str, group: list[Resource]) -> dict[str, str]:
        online: set[str] = set()
        try:
            ctx = await ctx_for(state, None, account_id, "aws")
            _, keys = await _keys(ctx)
            for start in range(0, len(group), 50):
                ids = [_instance(r.native_id) for r in group[start : start + 50]]
                found = await _call(ctx, keys, "ssm", "describe_instance_information", region,
                                    "check the SSM agent", MaxResults=50,
                                    Filters=[{"Key": "InstanceIds", "Values": ids}])  # fmt: skip
                online |= {
                    i.get("InstanceId")
                    for i in found.get("InstanceInformationList") or []
                    if i.get("PingStatus") == "Online"
                }
        except CloudError as exc:
            return {r.id: f"{exc.message} {SSM_RIGHTS}" for r in group}
        return {r.id: SSM_OFFLINE for r in group if _instance(r.native_id) not in online}

    why: dict[str, str] = {}  # the pairs at once, to answer within the relay's time
    for part in await asyncio.gather(*(one(a, g, rows) for (a, g), rows in by.items())):
        why |= part
    return why


@internal.post("/agents/plan")
async def plan(body: PlanBody, request: Request, session: Session) -> dict:
    identity = identity_of(request)
    if identity is None or not can(identity, "infra", "operator"):
        raise fail(403, "forbidden", NEEDS_OPERATOR)
    secret = _check(body)
    state = request.app.state
    on = await compliance.is_on(state)  # before anything: the hub may not answer
    ids = list(dict.fromkeys(body.machine_ids))
    found = {r.id: (r, a) for r, a in (await session.execute(_vms().where(Resource.id.in_(ids))))}
    manager, group = body.manager_address, body.agent_group

    def skip(i: str, name: str, os_: str | None, why: str) -> dict:
        copy = command(os_, manager, group, PLACEHOLDER if secret else None)
        return {"id": i, "name": name, "why_not": why, "command": copy}

    skipped, ready = [], []
    for i in ids:
        if i not in found or found[i][0].kind != "vm":
            skipped.append(skip(i, i, None, GONE))
        elif why := _why_not(*found[i]):
            skipped.append(skip(i, found[i][0].name, _os(found[i][0]), why))
        else:
            ready.append(found[i][0])
    offline = await _ssm_offline(state, [r for r in ready if r.provider == "aws"])
    machines = []
    for r in ready:
        if r.id in offline:
            skipped.append(skip(r.id, r.name, _os(r), offline[r.id]))
            continue
        machines.append({
            "id": r.id, "name": r.name, "method": METHOD[r.provider],
            "command_masked": command(_os(r), manager, group, MASK if secret else None),
            "provider": r.provider, "account_id": r.account_id, "native_id": r.native_id,
            "region": r.region, "os": _os(r), "status": "waiting", "message": None,
        })  # fmt: skip
    row = AgentPlan(
        id=uuid.uuid4().hex,
        status="ready",
        actor=actor_of(request),
        manager_address=manager,
        agent_group=group,
        secret=state.box.encrypt(secret.encode()) if secret and machines else None,
        machines=machines,
        skipped=skipped,
        created_at=state.clock(),
    )
    session.add(row)
    await session.commit()
    waits = on and identity.method != "break_glass"
    return {
        "plan_id": row.id,
        "approval": "second_person" if waits else "none",
        "machines": [
            {k: m[k] for k in ("id", "name", "method", "command_masked")} for m in machines
        ],
        "skipped": skipped,
    }


# apply, approve, reject


def _target(plan: AgentPlan) -> str:
    return plan.machines[0]["name"] if len(plan.machines) == 1 else f"{len(plan.machines)} VMs"


def _details(plan: AgentPlan) -> dict:
    return {
        "plan": plan.id,
        "vms": [m["name"] for m in plan.machines],
        "manager": plan.manager_address,
        "group": plan.agent_group,
    }


def _decide(plan: AgentPlan, decision: str, by: str, reason: str | None, glass=False) -> None:
    plan.approval = plan.approval | {
        "decision": decision, "decided_by": by, "reason": reason, "break_glass": glass,
    }  # fmt: skip
    if decision != "approved":
        plan.status, plan.secret = ("expired" if decision == "expired" else "rejected"), None


def status_out(plan: AgentPlan, identity: Identity | None) -> dict:
    return {
        "status": plan.status,
        "machines": [{k: m[k] for k in ("id", "status", "message")} for m in plan.machines],
        "approval": approvals.approval_out(plan, None, identity),
    }


async def _plan_or_404(session, plan_id: str) -> AgentPlan:
    plan = await session.get(AgentPlan, plan_id)
    if plan is None:
        raise fail(404, "not_found", "This plan no longer exists.")
    await session.refresh(plan)  # another request may have changed it while we waited
    return plan


async def _begin(state, plan: AgentPlan, details: dict) -> None:
    """The install's open record, then its status; 503 (nothing runs) without the record."""
    try:
        plan.audit_id = await state.audit.begin_app(AppAuditEntry(
            plan.actor, "infra", "infra_agent_install", "vm", _target(plan), details,
        ))  # fmt: skip
    except AuditUnavailable as exc:
        raise fail(503, "audit_unavailable", no_audit_message(exc)) from None
    plan.status = "running"


@browser.get("/{agent_plan_id}")
async def plan_status(agent_plan_id: str, request: Request, session: Session) -> dict:
    return status_out(await _plan_or_404(session, agent_plan_id), identity_of(request))


@browser.post("/{agent_plan_id}/apply")
async def apply(
    agent_plan_id: str, request: Request, session: Session, body: approvals.Decision | None = None
) -> dict:
    state, identity = request.app.state, identity_of(request)
    on = await compliance.is_on(state)  # before anything: the hub may not answer
    why = compliance.reason_details(on, approvals.reason_of(body) if body else None)
    async with state.agents_lock:
        plan = await _plan_or_404(session, agent_plan_id)
        if plan.status != "ready" or not plan.machines:
            raise fail(409, "plan_not_ready", NOT_READY)
        if state.clock() >= utc(plan.created_at) + READY_FOR:
            raise fail(409, "expired", EXPIRED)
        plan.actor = actor_of(request)
        details = _details(plan) | why
        if on and identity.method != "break_glass":
            await approvals.record(state, plan.actor, "change_request", _target(plan), details,
                                   approvals.WAITING, kind="vm")  # fmt: skip
            approvals.ask(state, plan, identity, why.get("reason"))
            await session.commit()
            return status_out(plan, identity)
        if on:
            details["approval"] = approvals.BREAK_GLASS
        await _begin(state, plan, details)
        await session.commit()
    start(state, plan.id)
    return status_out(plan, identity)


@browser.post("/{agent_plan_id}/approve")
async def approve(
    agent_plan_id: str, body: approvals.Decision, request: Request, session: Session
) -> dict:
    """Runs the requester's plan, as reviewed, as their install."""
    state, reason = request.app.state, approvals.reason_of(body)
    async with state.agents_lock:
        plan = await _plan_or_404(session, agent_plan_id)
        who = approvals.decider(request, plan, None, request.app.state.clock())
        glass = who.method == "break_glass"
        asked = approvals.requester(plan)
        now = asked and await state.person_now(asked)
        if not can(now, "infra", "operator"):  # nothing runs
            await approvals.record(state, who.actor, "change_review", _target(plan),
                                   approvals.review(plan, "no_access", reason, who),
                                   approvals.NO_ACCESS, kind="vm")  # fmt: skip
            _decide(plan, "no_access", who.name, reason, glass)
            await session.commit()
            raise fail(409, "no_access", approvals.NO_ACCESS)
        details = _details(plan) | {"approved_by": who.actor, "request": plan.id,
                                    "approver_reason": reason, **approvals.sign_in(who)}  # fmt: skip
        if requested := plan.approval.get("requester_reason"):
            details["reason"] = requested
        await _begin(state, plan, details)
        _decide(plan, "approved", who.name, reason, glass)
        await session.commit()
    start(state, plan.id)
    try:  # the install's own record already names the approver
        await approvals.record(state, who.actor, "change_review", _target(plan),
                               approvals.review(plan, "approved", reason, who), kind="vm")  # fmt: skip
    except Exception:
        log.exception("The approval of %s could not be recorded on its own", plan.id)
    return status_out(plan, who)


@browser.post("/{agent_plan_id}/reject")
async def reject(
    agent_plan_id: str, body: approvals.Decision, request: Request, session: Session
) -> dict:
    reason = approvals.reason_of(body)
    if reason is None:
        raise fail(422, "reason", "Say why you reject this change.")
    state = request.app.state
    async with state.agents_lock:
        plan = await _plan_or_404(session, agent_plan_id)
        who = approvals.decider(request, plan, None, request.app.state.clock())
        await approvals.record(state, who.actor, "change_review", _target(plan),
                               approvals.review(plan, "rejected", reason, who), kind="vm")  # fmt: skip
        _decide(plan, "rejected", who.name, reason, who.method == "break_glass")
        await session.commit()
    return status_out(plan, who)


# running


class Failed(Exception):
    """A VM's install ended badly; the message is safe to show."""


async def _aws(state, ctx, plan: AgentPlan, m: dict, script: str) -> None:
    # shortcut: the enrollment password shows in the SSM command history of the account,
    # pass it through a SecureString parameter if people ask to hide it there too
    _, keys = await _keys(ctx)
    iid, region = _instance(m["native_id"]), m["region"]
    document = "AWS-RunPowerShellScript" if m["os"] == "windows" else "AWS-RunShellScript"
    sent = await _call(ctx, keys, "ssm", "send_command", region, "start the Wazuh agent install",
                       InstanceIds=[iid], DocumentName=document, Comment="OmniKrux Wazuh agent",
                       Parameters={"commands": script.split("\n"),
                                   "executionTimeout": [str(TIMEOUT)]})  # fmt: skip
    command_id = sent["Command"]["CommandId"]
    for _ in range(POLLS):
        await state.sleep(POLL)
        try:
            got = await _call(ctx, keys, "ssm", "get_command_invocation", region,
                              "read the Wazuh agent install", CommandId=command_id,
                              InstanceId=iid)  # fmt: skip
        except CloudError as exc:
            if exc.status == 400 and exc.code is None:  # InvocationDoesNotExist: not there yet
                continue
            raise
        status = got.get("Status")
        if status == "Success":
            return
        if status in ("Failed", "Cancelled", "TimedOut", "Cancelling"):
            raise Failed(_ended(status, got.get("ResponseCode")))
    try:  # SSM would still deliver it for an hour
        await _call(ctx, keys, "ssm", "cancel_command", region, "stop the Wazuh agent install",
                    CommandId=command_id, InstanceIds=[iid])  # fmt: skip
    except CloudError:
        log.warning("The SSM command of plan %s on %s was not cancelled", plan.id, m["id"])
    raise Failed("The install did not finish in 15 minutes. Check the VM.")


AZURE_API = "api-version=2024-07-01"
AZURE_DONE = {"Succeeded", "Failed", "TimedOut", "Canceled"}


async def _azure(state, ctx, plan: AgentPlan, m: dict, script: str) -> None:
    token = (await ctx.creds())["token"]
    url = (f"{ctx.endpoints.url('azure_arm')}{quote(m['native_id'], safe='/')}"
           f"/runCommands/omnikrux-wazuh-{plan.id[:8]}")  # fmt: skip

    def send(method: str, query: str, action: str, **kw):
        call = ctx.http.text if method == "DELETE" else ctx.http.json  # a delete answers no body
        return backoff(ctx, lambda: call(method, f"{url}?{query}", cloud="Azure", action=action,
                                         headers={"Authorization": f"Bearer {token}"}, **kw))  # fmt: skip

    body = {"location": m["region"], "properties": {
        "source": {"script": script}, "asyncExecution": True, "timeoutInSeconds": TIMEOUT,
        "treatFailureAsDeploymentFailure": False,
    }}  # fmt: skip
    try:  # the delete runs even when the PUT's answer is lost
        await send("PUT", AZURE_API, "start the Wazuh agent install", json_body=body)
        for _ in range(POLLS):
            await state.sleep(POLL)
            got = await send("GET", f"$expand=instanceView&{AZURE_API}",
                             "read the Wazuh agent install")  # fmt: skip
            view = pick(got, "properties.instanceView") or {}
            status, code = view.get("executionState"), view.get("exitCode")
            if status == "Succeeded" and code in (0, None):
                return
            if status in AZURE_DONE:
                raise Failed(_ended(status, code))
        raise Failed("The install did not finish in 15 minutes. Check the VM.")
    finally:
        try:  # the run command holds the script, password included
            await send("DELETE", AZURE_API, "remove the Wazuh agent install command")
        except CloudError:
            log.warning("The run command of plan %s on %s was not removed", plan.id, m["id"])


def _ended(status: str, code) -> str:
    if isinstance(code, int) and code != 0:
        return f"The install script ended with code {code}."
    return "The install timed out on the VM." if status == "TimedOut" else "The install failed."


RUN = {"aws": _aws, "azure": _azure}


def start(state, plan_id: str) -> None:
    task = asyncio.create_task(_run(state, plan_id))
    state.agent_tasks.add(task)
    task.add_done_callback(state.agent_tasks.discard)


async def _run(state, plan_id: str) -> None:
    async with state.sessionmaker() as session:
        plan = await session.get(AgentPlan, plan_id)
        machines = [dict(m) for m in plan.machines]
        try:
            await _each(state, session, plan, machines)
        except Exception:
            log.exception("The install plan %s stopped", plan_id)
        finally:  # an error or a stop ends the plan too: never left running with its password
            for m in machines:
                if m["status"] not in ("done", "failed"):
                    m["status"], m["message"] = "failed", STOPPED
            failed = sum(m["status"] == "failed" for m in machines)
            plan.machines, plan.secret = [dict(m) for m in machines], None
            plan.status = "failed" if failed else "done"
            try:
                await session.commit()
            except Exception:  # recover() ends it at the next start
                log.exception("The install plan %s could not be saved", plan_id)
            message = f"{failed} of {len(machines)} VMs failed" if failed else None
            try:
                await state.audit.finish(
                    plan.audit_id, "failed" if failed else "succeeded", message
                )
            except Exception:
                log.exception("The install record of %s could not be finished", plan_id)


async def _each(state, session, plan: AgentPlan, machines: list[dict]) -> None:
    secret = state.box.decrypt(plan.secret).decode() if plan.secret else None
    gate, saving = asyncio.Semaphore(PARALLEL), asyncio.Lock()

    async def save(m: dict, status: str, message: str | None) -> None:
        m["status"], m["message"] = status, message
        async with saving:
            plan.machines = [dict(x) for x in machines]
            await session.commit()

    async def one(m: dict) -> None:
        async with gate:
            script = command(m["os"], plan.manager_address, plan.agent_group, secret)
            try:
                await save(m, "running", None)
                ctx = await ctx_for(state, None, m["account_id"], m["provider"])
                await RUN[m["provider"]](state, ctx, plan, m, script)
            except (Failed, CloudError) as exc:
                return await save(m, "failed", str(exc))
            except Exception:
                log.exception("The Wazuh agent install on %s failed", m["id"])
                return await save(m, "failed", "The install could not run. Try again.")
            await save(m, "done", "Installed. The agent shows in Wazuh once it connects.")

    # every VM ends before the plan does, even when one save fails
    await asyncio.gather(*(one(m) for m in machines), return_exceptions=True)


async def recover(state) -> None:
    """At start: an install that was running when OmniKrux stopped ended there."""
    async with state.sessionmaker() as session:
        query = select(AgentPlan).where(AgentPlan.status == "running")
        for plan in (await session.scalars(query)).all():
            plan.machines = [
                m | {"status": "failed", "message": RESTARTED}
                if m["status"] in ("waiting", "running") else m
                for m in plan.machines
            ]  # fmt: skip
            plan.status, plan.secret = "failed", None
            await session.commit()
            try:
                await state.audit.finish(plan.audit_id, "failed", RESTARTED)
            except Exception:
                log.exception("The install record of %s could not be finished", plan.id)


async def expire(state) -> None:
    """Ends the plans past their day (a request with its record first, so a hub that can't
    write it leaves the request for the next sweep) and removes the ended ones past `KEEP`."""
    now = state.clock()
    async with state.agents_lock, state.sessionmaker() as session:
        query = select(AgentPlan).where(AgentPlan.status.in_(("ready", "approval")))
        for plan in (await session.scalars(query)).all():
            try:
                if plan.status == "ready" and now >= utc(plan.created_at) + READY_FOR:
                    plan.status, plan.secret = "expired", None
                elif plan.status == "approval" and now >= datetime.fromisoformat(
                    plan.approval["expires_at"]
                ):
                    await approvals.record(state, SYSTEM_ACTOR, "change_review", _target(plan),
                                           approvals.review(plan, "expired", None), kind="vm")  # fmt: skip
                    _decide(plan, "expired", "OmniKrux", None)
                await session.commit()
            except Exception:
                log.exception("An agent install plan could not expire; trying again later")
                await session.rollback()
        await session.execute(
            delete(AgentPlan)
            .where(AgentPlan.status.not_in(OPEN), AgentPlan.created_at < now - KEEP)
            .execution_options(synchronize_session=False)  # the rows read above are done with
        )
        await session.commit()


async def loop(state) -> None:
    while True:
        try:
            await expire(state)
        except Exception:
            log.exception("The agent plan sweep failed; trying again later")
        await asyncio.sleep(approvals.SWEEP_SECONDS)
