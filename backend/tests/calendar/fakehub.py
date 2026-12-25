"""A hub that serves exactly the contract's internal routes (hub-accounts-contract.md) on
loopback, and records what the app sent it."""

from dataclasses import dataclass, field

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse

from omnikrux.hub import HUB_VERSION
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
    # everyone in OmniKrux, and the role each holds on Calendar (None: no grant)
    team: list[dict] = field(
        default_factory=lambda: [{"id": "u-ada", "name": "Ada", "email": "ada@example.test"}]
    )
    roles: dict[str, str | None] = field(default_factory=lambda: {"u-ada": "admin"})
    # account id -> people who see it as busy times only (the hub's second list)
    busy: dict[str, set[str]] = field(default_factory=dict)
    away: set[str] = field(default_factory=set)  # no sign-in lately: only `standing` counts them
    team_down: bool = False
    # Monitoring's answer to a quiet window form: may this person, and which names it knows
    quiet_allowed: bool = True
    quiet_known: list[str] | None = None  # None: it knows every name asked
    quiet_down: bool = False
    quiet_asked: list[list[str]] = field(default_factory=list)

    def join(self, name: str, role: str | None = "viewer") -> None:
        """One more account, `u-<name>`."""
        person = f"u-{name.lower()}"
        self.team.append({"id": person, "name": name, "email": f"{name.lower()}@example.test"})
        self.roles[person] = role

    def app(self) -> FastAPI:
        api = FastAPI()
        hub = self

        @api.post("/internal/apps/heartbeat")
        async def beat(request: Request) -> dict:
            hub.heartbeats.append(await request.json())
            return {"hub_version": HUB_VERSION, "state": "running"}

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

        @api.get("/internal/accounts/busy")
        async def busy(request: Request) -> dict:
            header = request.headers.get(HEADER)
            person = Identity.decode(header).id if header else None
            return {
                "accounts": [
                    {"id": a["id"], "name": a["name"], "owner_name": "Bo"}
                    for a in hub.accounts
                    if person in hub.busy.get(a["id"], set())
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

        @api.post("/internal/relay/monitoring/quiet")
        async def quiet(request: Request):
            if hub.quiet_down:
                return JSONResponse({"detail": "down"}, status_code=503)
            names = (await request.json())["names"]
            hub.quiet_asked.append(names)
            known = names if hub.quiet_known is None else hub.quiet_known
            return {"allowed": hub.quiet_allowed, "known": known}

        @api.get("/internal/team")
        async def team():
            if hub.team_down:
                return JSONResponse({"detail": "down"}, status_code=503)
            return {"people": hub.team}

        @api.post("/internal/people/check")
        async def check(request: Request) -> dict:
            body = await request.json()
            hidden = set() if body.get("standing") else hub.away
            held = {i: None if i in hidden else hub.roles.get(i) for i in body["ids"]}
            return {
                "grants": {},
                "by_id": {
                    i: [{"role": r, "app": "calendar"}] if r else [] for i, r in held.items()
                },
            }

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
