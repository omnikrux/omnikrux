"""A hub that serves the internal routes Security calls, on loopback, and records them."""

from dataclasses import dataclass, field

from fastapi import FastAPI, HTTPException, Request

from omnikrux.appkit import IDENTITY_HEADER


@dataclass
class FakeHub:
    heartbeats: list[dict] = field(default_factory=list)
    audit: list[dict] = field(default_factory=list)
    finished: list[dict] = field(default_factory=list)
    notices: list[dict] = field(default_factory=list)
    audit_down: bool = False
    events: list[str] = field(default_factory=list)  # audit and platform calls, in order
    clusters: list[dict] = field(default_factory=list)
    relay: dict[str, dict] = field(default_factory=dict)  # cluster id to its images answer
    kube: dict[str, dict] = field(default_factory=dict)  # "posture/c1/0" to the Kubernetes answer
    people: dict | None = None  # the hub's people read; None: the hub has no answer
    identity: dict | None = None  # the Cloud app's identity read through the relay
    infra: dict | None = None  # Cloud's security answer; None means the app is not installed
    wazuh: dict[str, dict] | None = field(default_factory=dict)  # by route; None: no Kubernetes app
    machines: dict | None = None  # Cloud's machines read; None means the app is not installed
    kube_error: tuple[int, str] | None = None  # the hub's or Kubernetes' error on cluster reads
    agents_plan: dict = field(default_factory=dict)  # Cloud's answer to an agent plan
    team: list[dict] = field(default_factory=lambda: [
        {"id": "u-bob", "name": "Bob Builder", "email": "bob@example.com"},
        {"id": "u-ada", "name": "Ada Admin", "email": "ada@example.com"},
    ])  # GET /internal/team  # fmt: skip
    calls: list[dict] = field(default_factory=list)  # relayed POSTs: path, body, identity header

    def app(self) -> FastAPI:
        api = FastAPI()
        hub = self

        @api.post("/internal/apps/heartbeat")
        async def beat(request: Request) -> dict:
            hub.heartbeats.append(await request.json())
            return {"hub_version": "0.2.0", "state": "running"}

        @api.post("/internal/audit")
        async def begin(request: Request) -> dict:
            if hub.audit_down:
                raise HTTPException(503, {"reason": "the audit log is full"})
            entry = await request.json()
            hub.audit.append(entry)
            hub.events.append(f"audit:{entry['action']}")
            return {"id": len(hub.audit)}

        @api.post("/internal/audit/{record_id}/finish")
        async def finish(record_id: int, request: Request) -> dict:
            hub.finished.append({"id": record_id, **await request.json()})
            return {"finished": True}

        @api.post("/internal/notify")
        async def notify(request: Request) -> dict:
            hub.notices.append(await request.json())
            return {"sent": True}

        @api.get("/internal/clusters")
        async def clusters() -> list[dict]:
            return hub.clusters

        @api.get("/internal/team")
        async def team() -> dict:
            return {"people": hub.team}

        @api.get("/internal/secops/people")
        async def people() -> dict:
            if hub.people is None:
                raise HTTPException(503, "no people")
            return hub.people

        @api.get("/internal/relay/infra/identity")
        async def identity() -> dict:
            return hub.identity if hub.identity is not None else {"error": "not served"}

        @api.get("/internal/relay/infra/security")
        async def infra() -> dict:
            if hub.infra is None:
                raise HTTPException(404, {"code": "app_not_installed"})
            return hub.infra

        @api.get("/internal/relay/infra/machines")
        async def machines() -> dict:
            if hub.machines is None:
                raise HTTPException(404, {"code": "app_not_installed"})
            return hub.machines

        @api.post("/internal/relay/infra/agents/plan")
        async def agents_plan(request: Request) -> dict:
            hub.calls.append({"path": "infra/agents/plan", "body": await request.json(),
                              "person": request.headers.get(IDENTITY_HEADER)})  # fmt: skip
            return hub.agents_plan

        @api.post("/internal/relay/kubernetes/wazuh/{path}")
        async def wazuh(path: str, request: Request) -> dict:
            hub.calls.append({"path": f"wazuh/{path}", "body": await request.json(),
                              "person": request.headers.get(IDENTITY_HEADER)})  # fmt: skip
            if hub.wazuh is None:
                raise HTTPException(404, {"code": "app_not_installed"})
            return hub.wazuh.get(path, {"error": "not served"})

        @api.get("/internal/relay/kubernetes/images/{cluster}/{page}")
        async def images(cluster: str, page: int) -> dict:
            if hub.kube_error:
                raise HTTPException(hub.kube_error[0], {"code": hub.kube_error[1]})
            return hub.relay.get(cluster, {"error": "unknown cluster"})

        @api.get("/internal/relay/kubernetes/{path:path}")
        async def kubernetes(path: str) -> dict:
            if hub.kube_error:
                raise HTTPException(hub.kube_error[0], {"code": hub.kube_error[1]})
            return hub.kube.get(path, {"error": "not served"})

        return api
