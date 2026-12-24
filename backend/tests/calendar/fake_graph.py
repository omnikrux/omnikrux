"""A loopback Microsoft Graph: calendars, calendarView with nextLink paging, events, series."""

import asyncio
from dataclasses import dataclass, field

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response

TOKEN = "tok-ok"


@dataclass
class FakeGraph:
    page_size: int = 2
    delay: float = 0
    down: bool = False
    foreign_link: str | None = None  # a nextLink pointing elsewhere
    calendars: list[dict] = field(default_factory=list)
    events: dict[str, dict] = field(default_factory=dict)  # masters have "_master"
    calls: list[tuple[str, str, dict, dict | None, dict]] = field(default_factory=list)
    foreign_hits: int = 0
    port: int = 0

    def app(self) -> FastAPI:
        fake = self
        api = FastAPI()

        async def enter(request: Request, body: dict | None = None) -> Response | None:
            fake.calls.append(
                (
                    request.method,
                    request.url.path,
                    dict(request.query_params),
                    body,
                    dict(request.headers),
                )
            )
            if fake.delay:
                await asyncio.sleep(fake.delay)
            if fake.down:
                return JSONResponse({"error": "secret provider body"}, status_code=503)
            if request.headers.get("authorization") != f"Bearer {TOKEN}":
                return JSONResponse({"error": "no"}, status_code=401)
            return None

        def page(items: list[dict], request: Request) -> dict:
            start = int(request.query_params.get("skip", "0"))
            chunk = items[start : start + fake.page_size]
            answer: dict = {"value": chunk}
            if fake.foreign_link:
                answer["@odata.nextLink"] = fake.foreign_link
            elif start + fake.page_size < len(items):
                base = str(request.url).split("?")[0]
                answer["@odata.nextLink"] = f"{base}?skip={start + fake.page_size}"
            return answer

        @api.get("/foreign/{rest:path}")
        async def foreign(rest: str):
            fake.foreign_hits += 1
            return {"value": []}

        def shown(raw: dict, request: Request) -> dict:
            """ "_html": the stored body is HTML; asked for text, Outlook answers the whole text."""
            if "_html" in raw and "body-content-type" in request.headers.get("prefer", ""):
                return {**raw, "body": {"contentType": "text", "content": raw["_html"]}}
            return raw

        @api.get("/me/calendars")
        async def calendars(request: Request):
            if (refused := await enter(request)) is not None:
                return refused
            return page(fake.calendars, request)

        @api.get("/me/calendars/{cid}/calendarView")
        async def view(cid: str, request: Request):
            if (refused := await enter(request)) is not None:
                return refused
            return page(
                [shown(e, request) for e in fake.events.values() if not e.get("_master")], request
            )

        @api.get("/me/events/{eid}")
        async def get_event(eid: str, request: Request):
            if (refused := await enter(request)) is not None:
                return refused
            if eid not in fake.events:
                return JSONResponse({"error": "gone"}, status_code=404)
            raw = shown(fake.events[eid], request)
            # "_views": the start and end as the event's own zone shows them (the Prefer header)
            for zone, view in (raw.get("_views") or {}).items():
                if f'"{zone}"' in request.headers.get("prefer", ""):
                    return {**raw, **view}
            return raw

        @api.get("/me/events/{eid}/instances")
        async def instances(eid: str, request: Request):
            if (refused := await enter(request)) is not None:
                return refused
            return page(fake.events[eid].get("_instances", []), request)

        @api.post("/me/calendars/{cid}/events")
        async def create(cid: str, request: Request):
            body = await request.json()
            if (refused := await enter(request, body)) is not None:
                return refused
            made = {**body, "id": f"ev{len(fake.events) + 1}", "@odata.etag": 'W/"1"'}
            fake.events[made["id"]] = made
            return made

        @api.post("/me/events/{eid}/{verb}")
        async def answer(eid: str, verb: str, request: Request):
            body = await request.json()
            if (refused := await enter(request, body)) is not None:
                return refused
            word = {"accept": "accepted", "tentativelyAccept": "tentativelyAccepted"}
            fake.events[eid]["responseStatus"] = {"response": word.get(verb, "declined")}
            return Response(status_code=202)

        @api.patch("/me/events/{eid}")
        async def patch(eid: str, request: Request):
            body = await request.json()
            if (refused := await enter(request, body)) is not None:
                return refused
            if eid not in fake.events:
                return JSONResponse({"error": "gone"}, status_code=404)
            fake.events[eid].update(body)
            return fake.events[eid]

        @api.delete("/me/events/{eid}")
        async def delete(eid: str, request: Request):
            if (refused := await enter(request)) is not None:
                return refused
            if fake.events.pop(eid, None) is None:
                return JSONResponse({"error": "gone"}, status_code=404)
            return Response(status_code=204)

        return api
