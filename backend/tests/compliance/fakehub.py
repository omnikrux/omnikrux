"""A hub that serves the internal routes Compliance calls, on loopback, and records them."""

from dataclasses import dataclass, field

from fastapi import FastAPI, Request


@dataclass
class FakeHub:
    heartbeats: list[dict] = field(default_factory=list)

    def app(self) -> FastAPI:
        api = FastAPI()
        hub = self

        @api.post("/internal/apps/heartbeat")
        async def beat(request: Request) -> dict:
            hub.heartbeats.append(await request.json())
            return {"hub_version": "0.2.0", "state": "running"}

        return api
