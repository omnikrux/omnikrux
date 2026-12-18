"""A hub that serves the internal routes the Assistant calls, on loopback, and records them."""

from dataclasses import dataclass, field

from fastapi import FastAPI, HTTPException, Request


@dataclass
class FakeHub:
    heartbeats: list[dict] = field(default_factory=list)
    audit: list[dict] = field(default_factory=list)
    finished: list[dict] = field(default_factory=list)
    audit_down: bool = False

    def app(self) -> FastAPI:
        api, hub = FastAPI(), self

        @api.post("/internal/apps/heartbeat")
        async def beat(request: Request) -> dict:
            hub.heartbeats.append(await request.json())
            return {"hub_version": "0.2.0", "state": "running"}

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

        return api
