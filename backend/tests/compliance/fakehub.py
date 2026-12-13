"""A hub that serves the internal routes Compliance calls, on loopback, and records them."""

from dataclasses import dataclass, field

from fastapi import FastAPI, HTTPException, Request

from omnikrux.security.identity import HEADER as PERSON


@dataclass
class FakeHub:
    heartbeats: list[dict] = field(default_factory=list)
    audit: list[dict] = field(default_factory=list)
    finished: list[dict] = field(default_factory=list)
    notices: list[dict] = field(default_factory=list)
    clusters: list[dict] = field(default_factory=list)
    audit_down: bool = False
    facts: dict | None = None  # GET /internal/compliance; None: a hub that does not share them
    facts_refused: tuple[int, dict] | None = None
    fact_reads: list[bool] = field(default_factory=list)  # each read: was a person named
    turned_on: list[dict] = field(default_factory=list)
    on_refused: tuple[int, dict] | None = None
    holds: list[dict] = field(default_factory=list)  # audit-period starts told to the hub
    hold_down: bool = False
    audit_refused: bool = False  # the person may not read the audit records

    def app(self) -> FastAPI:
        api = FastAPI()
        hub = self

        @api.post("/internal/apps/heartbeat")
        async def beat(request: Request) -> dict:
            hub.heartbeats.append(await request.json())
            return {"hub_version": "0.2.0", "state": "running"}

        @api.get("/internal/clusters")
        async def clusters() -> list[dict]:
            return hub.clusters

        @api.get("/internal/compliance")
        async def compliance(request: Request) -> dict:
            hub.fact_reads.append(PERSON in request.headers)
            if hub.facts_refused:
                raise HTTPException(*hub.facts_refused)
            if hub.facts is None:
                raise HTTPException(404)
            return hub.facts

        @api.post("/internal/compliance/on")
        async def turn_on(request: Request) -> dict:
            hub.turned_on.append(
                {"body": await request.json(), "person": PERSON in request.headers}
            )
            if hub.on_refused:
                raise HTTPException(*hub.on_refused)
            assert hub.facts is not None
            hub.facts["on"] = True
            return {"on": True}

        @api.post("/internal/compliance/audit-hold")
        async def hold(request: Request) -> dict:
            if hub.hold_down:
                raise HTTPException(503)
            hub.holds.append(await request.json())
            return {"ok": True}

        @api.get("/internal/compliance/audit")
        async def period_audit() -> dict:
            if hub.audit_refused:
                raise HTTPException(403)
            return {"records": [{"id": 1}], "chain": {"intact": True}, "next": None}

        @api.post("/internal/audit")
        async def begin(request: Request) -> dict:
            if hub.audit_down:
                raise HTTPException(503, {"reason": "the audit log is full"})
            hub.audit.append(await request.json())
            return {"id": len(hub.audit)}

        @api.post("/internal/audit/{record_id}/finish")
        async def finish(record_id: int, request: Request) -> dict:
            hub.finished.append({"id": record_id, **await request.json()})
            return {"finished": True}

        @api.post("/internal/notify")
        async def notify(request: Request) -> dict:
            hub.notices.append(await request.json())
            return {"sent": True}

        return api
