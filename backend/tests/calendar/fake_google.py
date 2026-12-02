"""A loopback Google Calendar: just the routes the adapter uses, with paging and series."""

import asyncio
from dataclasses import dataclass, field

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

TOKEN = "tok-ok"


@dataclass
class FakeGoogle:
    page_size: int = 2
    delay: float = 0
    down: bool = False
    reject_first: int = 0  # answer 401 this many times, whatever the token
    calendars: list[dict] = field(default_factory=list)
    events: dict[str, dict] = field(default_factory=dict)  # id -> raw; masters have "_master"
    calls: list[tuple[str, str, dict, dict | None]] = field(default_factory=list)

    def app(self) -> FastAPI:
        fake = self
        api = FastAPI()

        def guard(request: Request) -> Response | None:
            if fake.down:
                return JSONResponse({"error": "secret provider body"}, status_code=503)
            if fake.reject_first > 0:
                fake.reject_first -= 1
                return JSONResponse({"error": "no"}, status_code=401)
            if request.headers.get("authorization") != f"Bearer {TOKEN}":
                return JSONResponse({"error": "no"}, status_code=401)
            return None

        def page(items: list[dict], request: Request) -> dict:
            start = int(request.query_params.get("pageToken", "0"))
            chunk = items[start : start + fake.page_size]
            answer: dict = {"items": chunk}
            if start + fake.page_size < len(items):
                answer["nextPageToken"] = str(start + fake.page_size)
            return answer

        async def enter(request: Request, body: dict | None = None) -> Response | None:
            fake.calls.append((request.method, request.url.path, dict(request.query_params), body))
            if fake.delay:
                await asyncio.sleep(fake.delay)
            return guard(request)

        @api.get("/users/me/calendarList")
        async def calendar_list(request: Request):
            if (refused := await enter(request)) is not None:
                return refused
            return page(fake.calendars, request)

        @api.get("/calendars/{cid}/events")
        async def list_events(cid: str, request: Request):
            if (refused := await enter(request)) is not None:
                return refused
            listed = [e for e in fake.events.values() if not e.get("_master")]
            listed.sort(key=lambda e: e["start"].get("dateTime") or e["start"]["date"])
            return page(listed, request)

        @api.get("/calendars/{cid}/events/{eid}")
        async def get_event(cid: str, eid: str, request: Request):
            if (refused := await enter(request)) is not None:
                return refused
            if eid not in fake.events:
                return JSONResponse({"error": "gone"}, status_code=404)
            return fake.events[eid]

        @api.post("/calendars/{cid}/events")
        async def create(cid: str, request: Request):
            body = await request.json()
            if (refused := await enter(request, body)) is not None:
                return refused
            made = {**body, "id": f"ev{len(fake.events) + 1}", "etag": '"1"'}
            fake.events[made["id"]] = made
            return made

        @api.patch("/calendars/{cid}/events/{eid}")
        async def patch(cid: str, eid: str, request: Request):
            body = await request.json()
            if (refused := await enter(request, body)) is not None:
                return refused
            if eid not in fake.events:
                return JSONResponse({"error": "gone"}, status_code=404)
            fake.events[eid].update(body)
            return fake.events[eid]

        @api.delete("/calendars/{cid}/events/{eid}")
        async def delete(cid: str, eid: str, request: Request):
            if (refused := await enter(request)) is not None:
                return refused
            if fake.events.pop(eid, None) is None:
                return JSONResponse({"error": "gone"}, status_code=404)
            return Response(status_code=204)

        return api
