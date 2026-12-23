"""A hub that serves the internal routes the Assistant calls, on loopback, and records them."""

from dataclasses import dataclass, field

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse


@dataclass
class FakeHub:
    heartbeats: list[dict] = field(default_factory=list)
    audit: list[dict] = field(default_factory=list)
    finished: list[dict] = field(default_factory=list)
    audit_down: bool = False
    # The assistant route: (app, method, "/api/..." path) to (status, answer); anything else is
    # an app that is not installed (404), as the hub answers.
    answers: dict[tuple[str, str, str], tuple[int, object]] = field(default_factory=dict)
    relayed: list[dict] = field(default_factory=list)  # method, app, path, query, headers, body
    # The agent apply route (X172): what the hub answers for a draft id, and the ids it was sent.
    apply_answer: tuple[int, object] = (200, {"outcome": "waits", "message": "It asks first."})
    applies: list[dict] = field(default_factory=list)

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

        @api.api_route("/internal/assistant/{app}/{rest:path}", methods=["GET", "POST"])
        async def relay(app: str, rest: str, request: Request):
            body = await request.json() if request.method == "POST" else None
            path = f"/api/{rest}"
            hub.relayed.append({"method": request.method, "app": app, "path": path,
                                "query": dict(request.query_params),
                                "headers": dict(request.headers), "body": body})  # fmt: skip
            status, answer = hub.answers.get(
                (app, request.method, path), (404, {"detail": {"code": "app_not_installed"}})
            )
            return JSONResponse(answer, status_code=status)

        @api.post("/internal/assistant-apply/{draft_id}")
        async def apply(draft_id: str, request: Request):
            hub.applies.append({"id": draft_id, "body": await request.body(),
                                "headers": dict(request.headers)})  # fmt: skip
            status, answer = hub.apply_answer
            return JSONResponse(answer, status_code=status)

        return api
