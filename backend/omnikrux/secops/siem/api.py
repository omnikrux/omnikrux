"""The SIEM (S6c). Viewers and Operators read; Admins link, install, add sources and install
agents. Every change writes the audit record first.

GET    /siem                      mode, the Wazuh in use, coverage and source counts
GET    /siem/found                a Wazuh already running on a connected cluster
POST   /siem/link/found           link it: its logins are read from the cluster's Secrets (Admin)
GET    /siem/link                 the stored link without its logins (Admin)
PUT    /siem/link                 link an existing Wazuh (logins are write only)
POST   /siem/link/test            test the logins, given or stored
DELETE /siem/link                 forget the Wazuh (does not uninstall anything)
POST   /siem/read                 read now
POST   /siem/install/check        can the Kubernetes app install Wazuh in this cluster
POST   /siem/install/plan         the install plan, made by the Kubernetes app
GET    /siem/hosts                virtual machines, nodes and agents with coverage
GET    /siem/hosts/{key}/alerts   the last 20 alerts of one host
POST   /siem/agents/plan          agents on virtual machines, planned by Cloud
POST   /siem/agents/nodes/plan    an agent on every node, planned by Kubernetes
GET    /siem/agents/command       the copy command for one system
GET    /siem/sources              log sources and their state
POST   /siem/sources/{id}/plan    set a source up, planned by Kubernetes"""

import ssl
from typing import Annotated
from urllib.parse import urlsplit

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import delete

from omnikrux.audit.store import actor_of
from omnikrux.blocked_hosts import REFUSED, is_blocked
from omnikrux.secops.models import SiemLink, SiemState
from omnikrux.secops.router import DEPENDS, WRITE, audited, checked_url, fail
from omnikrux.secops.rules import siem as checks
from omnikrux.secops.siem import plans, scan, sources
from omnikrux.secops.siem.wazuh import (
    RelayReader,
    SiemError,
    link_dict,
    reader_for,
    test_link,
    tls_context,
)
from omnikrux.security.identity import refuse_assistant
from omnikrux.stamp import guard

router = APIRouter(prefix="/api/secops/siem", dependencies=DEPENDS)
Text = Annotated[str, Field(max_length=2000)]
Secret = Annotated[str, Field(max_length=500)]
COLUMNS = ("id", "timestamp", "level", "rule_id", "description", "agent", "location")


class LinkBody(BaseModel):
    manager_url: Text | None = None
    manager_user: Text | None = None
    manager_password: Secret | None = None
    indexer_url: Text | None = None
    indexer_user: Text | None = None
    indexer_password: Secret | None = None
    ca_pem: Annotated[str, Field(max_length=20000)] | None = None
    agent_address: Text | None = None
    enrollment_password: Secret | None = None


class FoundBody(BaseModel):
    """Which Wazuh to link, and only what the cluster's Secrets did not hold."""

    cluster_id: Annotated[str, Field(min_length=1, max_length=200)]
    namespace: Annotated[str, Field(min_length=1, max_length=63)]
    manager_user: Text | None = None
    manager_password: Secret | None = None
    indexer_user: Text | None = None
    indexer_password: Secret | None = None
    ca_pem: Annotated[str, Field(max_length=20000)] | None = None
    reason: Annotated[str, Field(max_length=500)] | None = None


class InstallBody(BaseModel):
    cluster_id: Annotated[str, Field(min_length=1, max_length=200)]
    namespace: Annotated[str, Field(max_length=63)] = "wazuh"
    service_type: Annotated[str, Field(pattern="^(ClusterIP|NodePort|LoadBalancer)$")] = "ClusterIP"
    agents_on_nodes: bool = False
    agent_group: Annotated[str, Field(max_length=64)] = "default"
    enrollment_password: Secret | None = None


class ClusterBody(BaseModel):
    cluster_id: Annotated[str, Field(min_length=1, max_length=200)]


class MachinesBody(BaseModel):
    machine_ids: Annotated[
        list[Annotated[str, Field(min_length=1, max_length=300)]],
        Field(min_length=1, max_length=200),
    ]
    agent_group: Annotated[str, Field(max_length=64)] = "default"


class SourceBody(BaseModel):
    secrets: dict[
        Annotated[str, Field(max_length=100)],
        Annotated[str, Field(max_length=10_000)],  # a Google JSON key is about 2,300 letters
    ] = {}


async def stored(request: Request) -> SiemLink | None:
    async with request.app.state.sessionmaker() as session:
        return await session.get(SiemLink, "wazuh")


def link_out(row: SiemLink) -> dict:
    """The stored link without its logins: each says only whether it is set."""
    shown = row.mode != "found"  # a found link's user names came from a Secret: never sent on
    return {"mode": row.mode, "cluster_id": row.cluster_id, "manager_url": row.manager_url,
            "manager_user": row.manager_user if shown else "", "manager_password_set": bool(row.manager_password),
            "indexer_url": row.indexer_url, "indexer_user": row.indexer_user if shown else "",
            "indexer_password_set": bool(row.indexer_password), "ca_pem_set": bool(row.ca_pem),
            "agent_address": row.agent_address, "place": row.place,
            "enrollment_password_set": bool(row.enrollment_password)}  # fmt: skip


async def snapshot(request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        return await scan.get_state(session, "read")


def need_mode(row: SiemLink | None, *modes: str) -> SiemLink:
    if row is None or row.mode not in modes:
        say = {"installed": "This needs the Wazuh that OmniKrux installed.",
               "linked": "This needs a linked Wazuh."}.get(modes[0], "Set up Wazuh first.")  # fmt: skip
        raise fail(409, "wrong_mode", say)
    return row


async def merged(request: Request, body: LinkBody, row: SiemLink | None) -> dict:
    """The full logins from a body, an empty password meaning the stored one; checked."""
    box = request.app.state.box
    old = (
        link_dict(row, box) if row is not None and row.mode == "linked" else {}
    )  # a found one is replaced
    # a field the form did not send keeps the stored one (only what was changed is sent, X150c)
    out = {
        k: (getattr(body, k) if getattr(body, k) is not None else old.get(k, "")).strip()
        for k in ("manager_url", "manager_user", "indexer_url", "indexer_user")
    }
    for k in ("manager_password", "indexer_password"):
        out[k] = getattr(body, k) or old.get(k, "")
    out["ca_pem"] = (body.ca_pem if body.ca_pem is not None else old.get("ca_pem")) or None
    for part in ("manager", "indexer"):
        moved = out[f"{part}_url"].rstrip("/") != str(old.get(f"{part}_url", "")).rstrip("/")
        if moved and old and not getattr(body, f"{part}_password"):
            raise fail(
                422, "password_needed", f"Enter the {part} password again when its address changes."
            )
        if not out[f"{part}_url"] or not out[f"{part}_user"] or not out[f"{part}_password"]:
            raise fail(
                422, "link_incomplete", f"The {part} address, user and password are all needed."
            )
        out[f"{part}_url"] = (checked_url("wazuh", out[f"{part}_url"]) or "").rstrip("/")
        if await is_blocked(urlsplit(out[f"{part}_url"]).hostname or ""):
            raise fail(422, "address_refused", REFUSED)
    if out["ca_pem"]:
        try:
            tls_context(out["ca_pem"])
        except (ssl.SSLError, ValueError, SiemError):
            raise fail(
                422, "bad_ca", "The certificate could not be read. Paste a PEM certificate."
            ) from None
    return out


@router.get("")
async def siem_out(request: Request) -> dict:
    row = await stored(request)
    if row is None:
        return {
            "mode": "none",
            "wazuh": None,
            "agent_address": None,
            "coverage": None,
            "sources": None,
        }
    snap = await snapshot(request)
    wazuh = snap.get("wazuh") or {
        "version": None,
        "place": None,
        "status": "ok",
        "error": None,
        "last_read": None,
    }
    if row.mode == "installing":
        wazuh = {**wazuh, "place": f"cluster {row.cluster_id}", "status": "installing"}
    items = snap.get("sources")
    count = lambda s: sum(1 for i in items or [] if i["state"] == s)
    return {"mode": row.mode, "wazuh": wazuh, "agent_address": row.agent_address or snap.get("agent_address"),
            "coverage": snap.get("coverage"), "read_at": snap.get("read_at"),
            "sources": None if items is None else {"total": len(items), "reporting": count("reporting"),
                                                   "silent": count("silent"), "not_set_up": count("not_set_up"),
                                                   "waiting": count("waiting")}}  # fmt: skip


@router.get("/link")
async def link_get(request: Request) -> dict:
    row = await stored(request)
    return {"link": None if row is None else link_out(row)}


@router.put("/link", dependencies=WRITE)
async def link_put(body: LinkBody, request: Request) -> dict:
    async with guard("siem-link"):  # the merge with what is stored and the write are one step
        return await _link_put(body, request)


async def _link_put(body: LinkBody, request: Request) -> dict:
    row = await stored(request)
    if row is not None and row.mode not in ("linked", "found"):
        raise fail(
            409,
            "already_installed",
            "OmniKrux installed this Wazuh. Remove it before linking another.",
        )
    link = await merged(request, body, row)
    state = request.app.state

    async def work() -> dict:
        async with state.sessionmaker() as session:
            cur = await session.get(SiemLink, "wazuh") or SiemLink(id="wazuh", created_at=state.clock(),
                                                                   created_by=actor_of(request))  # fmt: skip
            enc = state.box.encrypt
            cur.mode, cur.cluster_id, cur.place = "linked", None, None
            cur.manager_url, cur.manager_user = link["manager_url"], link["manager_user"]
            cur.indexer_url, cur.indexer_user = link["indexer_url"], link["indexer_user"]
            cur.manager_password, cur.indexer_password = (enc(link["manager_password"].encode()),
                                                          enc(link["indexer_password"].encode()))  # fmt: skip
            cur.ca_pem = link["ca_pem"]
            if body.agent_address is not None:
                cur.agent_address = body.agent_address.strip() or None
            if body.enrollment_password:
                cur.enrollment_password = enc(body.enrollment_password.encode())
            if not cur.agent_address:
                cur.agent_address = urlsplit(link["manager_url"]).hostname
            if cur.agent_address and not plans.ADDRESS.fullmatch(cur.agent_address):
                raise fail(
                    422,
                    "bad_agent_address",
                    "The agent address is not a host name or an IP address.",
                )
            session.add(cur)
            await session.commit()
            return link_out(cur)

    return await audited(request, "secops_siem_link", "siem", "wazuh",
                         {"manager": urlsplit(link["manager_url"]).hostname,
                          "indexer": urlsplit(link["indexer_url"]).hostname}, work)  # fmt: skip


@router.get("/found")
async def found(request: Request) -> dict:
    """A Wazuh already running on the clusters this person may read, found by its Services. Names
    only. A cluster that could not be looked at is named, so nothing reads as "no Wazuh"."""
    got = await plans.forward(request, plans.KUBE + "find", {})
    return {"items": got.get("items") or [], "not_checked": got.get("not_checked") or []}


@router.post("/link/found", dependencies=WRITE)
async def link_found(body: FoundBody, request: Request) -> dict:
    refuse_assistant(request)  # this reads Secrets and stores what it read
    async with guard("siem-link"):
        return await _link_found(body, request)


async def _link_found(body: FoundBody, request: Request) -> dict:
    state, row = request.app.state, await stored(request)
    if row is not None and row.mode in ("installing", "installed"):
        raise fail(409, "already_installed", "OmniKrux installed this Wazuh. Remove it before linking another.")  # fmt: skip
    seen = await plans.forward(request, plans.KUBE + "find", {})
    place = next((i for i in seen.get("items") or []
                  if i["cluster_id"] == body.cluster_id and i["namespace"] == body.namespace), None)  # fmt: skip
    if place is None:
        raise fail(404, "not_found", "That Wazuh is no longer found. Look again.")
    got = await plans.forward(request, plans.KUBE + "credentials",
                              {"cluster_id": body.cluster_id, "namespace": body.namespace,
                               "manager_service": place["manager_service"],
                               "indexer_service": place["indexer_service"], "reason": body.reason})  # fmt: skip
    read, logins = got.get("read") or [], got.get("logins") or {}
    given = {"api_user": body.manager_user, "api": body.manager_password,
             "indexer_user": body.indexer_user, "indexer": body.indexer_password}  # fmt: skip
    logins = {**logins, **{k: v.strip() for k, v in given.items() if v and v.strip()}}
    ca = (body.ca_pem or got.get("ca_pem") or "").strip()
    if ca:
        try:
            tls_context(ca)
        except (ssl.SSLError, ValueError, SiemError):
            raise fail(422, "bad_ca", "The certificate could not be read. Paste a PEM certificate.") from None  # fmt: skip
    known = {"cluster": got.get("cluster"), "cluster_id": body.cluster_id, "namespace": body.namespace}  # fmt: skip
    missing = [t for k, t in (("api", "the manager password"), ("indexer", "the indexer password"))
               if not logins.get(k)] + ([] if ca else ["the certificate"])  # fmt: skip
    if missing:
        return {"linked": False, "problem": "Wazuh is here, but " + " and ".join(missing) + " could not be read from its Secrets.",
                "missing": missing, "known": known}  # fmt: skip
    target = {k: place[k] for k in ("namespace", "manager_service", "indexer_service")} | {
        "ca_pem": ca, "logins": {k: logins[k] for k in given}}  # fmt: skip
    reader = RelayReader(state.hub, body.cluster_id, target)
    try:  # the link is tested before it is saved, each part on its own
        await reader.state()
        await reader.alerts(state.clock() - checks.FIRING, 0, 1)
    except SiemError as exc:
        return {"linked": False, "problem": str(exc), "missing": [], "known": known}

    async def work() -> dict:
        async with state.sessionmaker() as session:
            cur = await session.get(SiemLink, "wazuh") or SiemLink(
                id="wazuh", created_at=state.clock(), created_by=actor_of(request))  # fmt: skip
            enc = state.box.encrypt
            cur.mode, cur.cluster_id = "found", body.cluster_id
            cur.place = {k: place[k] for k in ("namespace", "manager_service", "indexer_service")}
            cur.manager_url = cur.indexer_url = None
            cur.manager_user, cur.indexer_user = logins["api_user"], logins["indexer_user"]
            cur.manager_password, cur.indexer_password = enc(logins["api"].encode()), enc(logins["indexer"].encode())  # fmt: skip
            cur.ca_pem = ca
            session.add(cur)
            await session.commit()
            return {"linked": True, "link": link_out(cur)}

    out = await audited(request, "secops_siem_link", "siem", "wazuh",
                        {"cluster": got.get("cluster"), "namespace": body.namespace,
                         "secrets_read": read}, work)  # fmt: skip
    await scan.read(state, None)
    return out


@router.post("/link/test", dependencies=WRITE)
async def link_test(request: Request, body: LinkBody | None = None) -> dict:
    row = await stored(request)
    if body is None or not (body.manager_url or body.indexer_url):
        if row is None or row.mode != "linked":
            raise fail(409, "wrong_mode", "There is no linked Wazuh to test.")
        link = link_dict(row, request.app.state.box)
    else:
        link = await merged(request, body, row)

    async def work() -> dict:
        return await test_link(link)

    return await audited(request, "secops_siem_test", "siem", "wazuh",
                         {"manager": urlsplit(link["manager_url"]).hostname}, work)  # fmt: skip


@router.delete("/link", dependencies=WRITE)
async def link_delete(request: Request) -> dict:
    state = request.app.state
    if await stored(request) is None:
        raise fail(404, "no_siem", "There is no Wazuh set up.")

    async def work() -> dict:
        async with state.sessionmaker() as session:
            await scan.close_findings(
                session, state.clock(), "The Wazuh was removed from OmniKrux."
            )
            # not all of SiemState: `sent` and `audit_cursor` say where sending stopped
            await session.execute(
                delete(SiemState).where(SiemState.key.in_(("read", "seen", "sources")))
            )
            await session.execute(delete(SiemLink))
            await session.commit()
        return {"mode": "none"}

    return await audited(request, "secops_siem_unlink", "siem", "wazuh", {"removed": True}, work)


@router.post("/read", dependencies=WRITE)
async def read_now(request: Request) -> dict:
    row = await stored(request)
    if row is None:
        raise fail(409, "no_siem", "Set up Wazuh first.")
    await scan.read(request.app.state, None)
    return await siem_out(request)


@router.post("/install/check")
async def install_check(body: ClusterBody, request: Request) -> dict:
    return await plans.forward(request, plans.KUBE + "check", {"cluster_id": body.cluster_id})


@router.post("/install/plan", dependencies=WRITE)
async def install_plan(body: InstallBody, request: Request) -> dict:
    refuse_assistant(request)  # this plan step stores the link and its password, not a dry run
    state = request.app.state
    row = await stored(request)
    if row is not None and row.mode in ("linked", "found", "installed"):
        raise fail(
            409, "already_set_up", "Wazuh is already set up. Remove it first to install another."
        )
    group = plans.checked_group(body.agent_group)
    secret = body.enrollment_password or (state.box.decrypt(row.enrollment_password).decode()
                                          if row is not None and row.enrollment_password else None)  # fmt: skip
    ask = {"cluster_id": body.cluster_id, "kind": "install", "namespace": body.namespace,
           "service_type": body.service_type, "agents_on_nodes": body.agents_on_nodes,
           "agent_group": group}  # fmt: skip
    if secret:
        ask["enrollment_password"] = secret

    async def work() -> dict:
        got = await plans.forward(request, plans.KUBE + "plan", ask)
        async with state.sessionmaker() as session:
            cur = await session.get(SiemLink, "wazuh") or SiemLink(
                id="wazuh", created_at=state.clock(), created_by=actor_of(request)
            )
            cur.mode, cur.cluster_id = (
                "installing",
                body.cluster_id,
            )  # shortcut: stays installing until the Kubernetes app reports it ready, remove it to start over
            if body.enrollment_password:
                cur.enrollment_password = state.box.encrypt(body.enrollment_password.encode())
            session.add(cur)
            await session.commit()
        return got

    return await audited(request, "secops_siem_install", "siem", body.cluster_id,
                         {"namespace": body.namespace, "service_type": body.service_type,
                          "agents_on_nodes": body.agents_on_nodes}, work)  # fmt: skip


@router.get("/hosts")
async def hosts_out(request: Request) -> dict:
    row = await stored(request)
    snap = await snapshot(request) if row is not None else {}
    return {"items": snap.get("hosts") or [], "not_checked": snap.get("not_checked") or [],
            "read_at": snap.get("read_at"), "stale": (snap.get("wazuh") or {}).get("status") == "error"}  # fmt: skip


@router.get("/hosts/{key}/alerts")
async def host_alerts(key: str, request: Request) -> dict:
    row = await stored(request)
    snap = await snapshot(request) if row is not None else {}
    host = next((h for h in snap.get("hosts") or [] if h["key"] == key), None)
    if host is None:
        raise fail(404, "no_host", "OmniKrux does not know this host.")
    if not host.get("agent"):
        return {"items": []}
    now = request.app.state.clock()
    try:
        got = await reader_for(request.app.state, row).alerts(
            now - checks.FIRING, 0, 20, host["agent"]["id"]
        )
    except SiemError as exc:
        raise fail(502, "siem_unreachable", str(exc)) from None
    return {
        "items": [{c: a.get(c) for c in COLUMNS} for a in got[:20]]
    }  # no log text or data fields


@router.post("/agents/plan", dependencies=WRITE)
async def agents_plan(body: MachinesBody, request: Request) -> dict:
    state = request.app.state
    row = need_mode(await stored(request), "linked", "found", "installed")
    snap = await snapshot(request)
    address = plans.checked_address(row.agent_address or snap.get("agent_address"))
    ask = {"machine_ids": body.machine_ids, "manager_address": address,
           "agent_group": plans.checked_group(body.agent_group)}  # fmt: skip
    if row.enrollment_password:
        ask["enrollment_password"] = state.box.decrypt(row.enrollment_password).decode()
    return await audited(request, "secops_siem_agents", "siem", "machines",
                         {"machines": len(body.machine_ids), "group": ask["agent_group"]},
                         lambda: plans.forward(request, plans.CLOUD + "agents/plan", ask))  # fmt: skip


@router.post("/agents/nodes/plan", dependencies=WRITE)
async def nodes_plan(body: ClusterBody, request: Request) -> dict:
    state = request.app.state
    row = need_mode(await stored(request), "linked", "found", "installed")
    snap = await snapshot(request)
    ask = {"cluster_id": body.cluster_id, "kind": "agents",
           "manager_address": plans.checked_address(row.agent_address or snap.get("agent_address")),
           "agent_group": "default"}  # fmt: skip
    if row.enrollment_password:
        ask["enrollment_password"] = state.box.decrypt(row.enrollment_password).decode()
    return await audited(request, "secops_siem_agents", "siem", body.cluster_id, {"nodes": True},
                         lambda: plans.forward(request, plans.KUBE + "plan", ask))  # fmt: skip


@router.get("/agents/command")
async def agents_command(request: Request, os: Annotated[str, Query()] = "linux-deb") -> dict:
    row = need_mode(await stored(request), "linked", "found", "installed")
    snap = await snapshot(request)
    address = plans.checked_address(row.agent_address or snap.get("agent_address"))
    return {"os": os, "command": plans.install_command(os, address, "default", bool(row.enrollment_password)),
            "enrollment_password_masked": bool(row.enrollment_password)}  # fmt: skip


@router.get("/sources")
async def sources_out(request: Request) -> dict:
    row = await stored(request)
    snap = await snapshot(request) if row is not None else {}
    installed = row is not None and row.mode == "installed"
    return {"items": [{**s, "can_add": installed and "REPLACE_" not in s["block"]} for s in snap.get("sources") or []],
            "read_at": snap.get("read_at"), "stale": (snap.get("wazuh") or {}).get("status") == "error"}  # fmt: skip


@router.post("/sources/{source_id}/plan", dependencies=WRITE)
async def source_plan(source_id: str, body: SourceBody, request: Request) -> dict:
    row = need_mode(await stored(request), "installed")
    snap = await snapshot(request)
    source = next((d for d in sources.catalog(snap.get("accounts") or [], snap.get("github") or [])
                   if d["id"] == source_id), None)  # fmt: skip
    if source is None:
        raise fail(404, "no_source", "OmniKrux does not know this log source.")
    try:
        files = sources.secret_files(source, body.secrets)
    except ValueError as exc:
        raise fail(422, "secrets_needed", f"These are needed: {exc}.") from None
    ask = {"cluster_id": row.cluster_id, "kind": "config", "source_id": source_id,
           "block": source["block"], "secret_files": files}  # fmt: skip
    return await audited(request, "secops_siem_source", "siem", source_id, {"secrets": sorted(files)},
                         lambda: plans.forward(request, plans.KUBE + "plan", ask))  # fmt: skip
