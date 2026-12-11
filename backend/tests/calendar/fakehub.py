"""A hub that serves exactly the contract's internal routes (hub-accounts-contract.md) on
loopback, and records what the app sent it."""

from dataclasses import dataclass, field

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from omnikrux.security.identity import HEADER, Identity


@dataclass
class FakeHub:
    audit_down: bool = False
    notify_down: bool = False
    accounts: list[dict] = field(default_factory=list)
    creds: dict[str, dict | tuple[int, dict]] = field(default_factory=dict)
    channels: list[dict] = field(
        default_factory=lambda: [
            {"id": "ch_omnikrux", "kind": "omnikrux", "name": "OmniKrux", "is_default": False},
            {"id": "ch_default", "kind": "slack", "name": "Ops alerts", "is_default": True},
        ]
    )
    notify_results: list[dict] | None = None  # None: every channel ok
    heartbeats: list[dict] = field(default_factory=list)
    audits: list[dict] = field(default_factory=list)
    finished: list[dict] = field(default_factory=list)
    notices: list[dict] = field(default_factory=list)
    credential_calls: list[dict] = field(default_factory=list)
    # per account id: the people who may use it; an account not here is everyone's
    reach: dict[str, set[str]] = field(default_factory=dict)

    def app(self) -> FastAPI:
        api = FastAPI()
        hub = self

        @api.post("/internal/apps/heartbeat")
        async def beat(request: Request) -> dict:
            hub.heartbeats.append(await request.json())
            return {"hub_version": "0.2.0", "state": "running"}

        @api.post("/internal/audit")
        async def audit(request: Request):
            if hub.audit_down:
                return JSONResponse(
                    {"detail": {"code": "audit_unavailable", "reason": "the audit log is full"}},
                    status_code=503,
                )
            hub.audits.append(await request.json())
            return {"id": len(hub.audits)}

        @api.post("/internal/audit/{record_id}/finish")
        async def finish(record_id: int, request: Request) -> dict:
            hub.finished.append({"id": record_id, **await request.json()})
            return {"finished": True}

        @api.get("/internal/accounts")
        async def accounts(app: str, request: Request) -> dict:
            header = request.headers.get(HEADER)
            person = Identity.decode(header).id if header else None
            return {
                "accounts": [
                    a
                    for a in hub.accounts
                    if person is None or person in hub.reach.get(a["id"], {person})
                ]
            }

        @api.post("/internal/accounts/{account_id}/credentials")
        async def credentials(account_id: str, request: Request):
            body = await request.json()
            hub.credential_calls.append({"id": account_id, **body})
            answer = hub.creds.get(account_id)
            if answer is None:
                raise HTTPException(404, {"code": "account_not_found", "message": "No account."})
            if isinstance(answer, tuple):
                return JSONResponse({"detail": answer[1]}, status_code=answer[0])
            return answer

        @api.post("/internal/notify")
        async def notify(request: Request):
            if hub.notify_down:
                return JSONResponse({"detail": "down"}, status_code=503)
            body = await request.json()
            hub.notices.append(body)
            results = hub.notify_results
            if results is None:
                results = [
                    {"channel_id": c, "kind": "slack", "ok": True, "message": None}
                    for c in body["channels"] or ["ch_default"]
                ]
            return {"notice_id": len(hub.notices), "results": results}

        @api.get("/internal/channels")
        async def channels() -> dict:
            return {"channels": hub.channels, "default_id": "ch_default"}

        @api.get("/internal/public-address")
        async def address() -> dict:
            return {"address": "http://127.0.0.1:8080"}

        return api
