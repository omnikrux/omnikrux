"""A stand-in for the hub's internal port: contract sections 2 and 3, on a loopback port."""

import asyncio
import socket
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta

import uvicorn
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import JSONResponse, Response

from omnikrux.security.identity import HEADER, Identity

KEY = "k" * 40


def expires_in(minutes: int = 30) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).strftime("%Y-%m-%dT%H:%M:%SZ")


class FakeHub:
    def __init__(self) -> None:
        self.accounts: list[dict] = []
        # per account id: the people who may use it; an account not here is everyone's
        self.reach: dict[str, set[str]] = {}
        self.list_persons: list[str | None] = []  # who each account list was asked for
        # per account id: an answer, or (status, detail) for an error; or a dict by need
        self.credentials: dict[str, dict | tuple[int, dict]] = {}
        self.credential_calls: list[tuple[str, str]] = []
        self.notices: list[dict] = []
        self.audits: list[dict] = []
        self.audit_finishes: list[tuple[int, dict]] = []
        self.heartbeats: list[dict] = []
        self.down = False
        # the relay to Calendar: per "METHOD path" a (status, body); none means not installed
        self.relay_answers: dict[str, tuple[int, dict | None]] = {}
        self.relay_calls: list[tuple[str, str, dict | None]] = []
        self.audit_refuses = False
        self.url = ""
        self.app = self._build()

    def _build(self) -> FastAPI:
        app = FastAPI()
        fake = self

        @app.middleware("http")
        async def refuse_when_down(request: Request, call_next):
            if fake.down:
                return JSONResponse({"detail": "down"}, status_code=503)
            return await call_next(request)

        @app.get("/internal/accounts")
        async def accounts(request: Request, app: str = "email") -> dict:
            header = request.headers.get(HEADER)
            person = Identity.decode(header).id if header else None
            fake.list_persons.append(person)
            return {
                "accounts": [
                    a
                    for a in fake.accounts
                    if person is None or person in fake.reach.get(a["id"], {person})
                ]
            }

        @app.post("/internal/accounts/{account_id}/credentials")
        async def credentials(account_id: str, body: dict) -> dict:
            fake.credential_calls.append((account_id, body["need"]))
            answer = fake.credentials.get(account_id)
            if answer is None:
                raise HTTPException(404, {"code": "account_not_found", "message": "Gone."})
            if isinstance(answer, tuple):
                raise HTTPException(answer[0], answer[1])
            if body["need"] in answer and isinstance(answer[body["need"]], dict):
                return answer[body["need"]]
            return answer

        @app.post("/internal/notify")
        async def notify(body: dict) -> dict:
            fake.notices.append(body)
            return {"notice_id": len(fake.notices), "results": []}

        @app.post("/internal/audit")
        async def audit(body: dict) -> dict:
            if fake.audit_refuses:
                raise HTTPException(500, {"reason": "disk full"})
            fake.audits.append(body)
            return {"id": len(fake.audits)}

        @app.post("/internal/audit/{record_id}/finish")
        async def finish(record_id: int, body: dict) -> dict:
            fake.audit_finishes.append((record_id, body))
            return {"finished": True}

        @app.api_route("/internal/relay/calendar/{path:path}", methods=["GET", "POST"])
        async def relay(path: str, request: Request):
            body = await request.json() if await request.body() else None
            fake.relay_calls.append((request.method, path, body))
            status, answer = fake.relay_answers.get(
                f"{request.method} {path}",
                (404, {"detail": {"code": "app_not_installed", "message": "Not installed."}}),
            )
            return (
                JSONResponse(answer, status_code=status) if answer else Response(status_code=status)
            )

        @app.post("/internal/apps/heartbeat")
        async def heartbeat(body: dict) -> dict:
            fake.heartbeats.append(body)
            return {"state": "running"}

        return app

    @asynccontextmanager
    async def serving(self):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{sock.getsockname()[1]}"
        server = uvicorn.Server(uvicorn.Config(self.app, log_level="warning", log_config=None))
        task = asyncio.create_task(server.serve(sockets=[sock]))
        while not server.started:
            if task.done():
                task.result()
            await asyncio.sleep(0.02)
        try:
            yield self
        finally:
            server.should_exit = True
            await task


def password_creds(address: str = "ops@northwind.example.com", **extra) -> dict:
    return {
        "kind": "password",
        "provider": "imap",
        "address": address,
        "username": address,
        "password": "app-password",
        "imap": {"host": "127.0.0.1", "port": 1, "security": "none"},
        "smtp": {"host": "127.0.0.1", "port": 1, "security": "none"},
        **extra,
    }


def oauth_creds(provider: str, address: str, minutes: int = 30) -> dict:
    return {
        "kind": "oauth",
        "provider": provider,
        "access_token": "tok-" + provider,
        "expires_at": expires_in(minutes),
        "address": address,
    }


def account(account_id: str, provider: str, address: str, **extra) -> dict:
    return {
        "id": account_id,
        "provider": provider,
        "address": address,
        "name": address.split("@")[0],
        "state": "connected",
        "needs": ["mail.read", "mail.send"],
        "missing": [],
        **extra,
    }
