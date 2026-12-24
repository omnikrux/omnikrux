"""A stand-in for Microsoft Graph's mail API: folders, messages, delta, send, events."""

import asyncio
import base64
import itertools
from datetime import UTC, datetime
from email import message_from_bytes, policy

from aiohttp import web

from tests.email.serving import serve

WELL_KNOWN = {
    "inbox": "Inbox",
    "drafts": "Drafts",
    "sentitems": "Sent Items",
    "archive": "Archive",
    "deleteditems": "Deleted Items",
    "junkemail": "Junk Email",
}


def raw_mail(subject="Hello", sender="Ana <ana@example.com>", to="ops@northwind.example.com"):
    return (
        f"From: {sender}\r\nTo: {to}\r\nSubject: {subject}\r\n"
        "Message-ID: <m1@example.com>\r\nDate: Wed, 02 Dec 2026 09:00:00 +0000\r\n"
        "Content-Type: text/plain\r\n\r\nBody text\r\n"
    ).encode()


class FakeGraph:
    def __init__(self, token="tok-microsoft") -> None:
        self.token = token
        self.url = ""
        self.requests: list[tuple[str, str]] = []  # (method, path with query)
        self.bodies: list[tuple[str, bytes]] = []
        self.folders: dict[str, dict] = {}
        for alias, name in WELL_KNOWN.items():
            self.folders[f"f-{alias}"] = {"id": f"f-{alias}", "displayName": name, "alias": alias}
        self.messages: dict[str, dict] = {}
        self.log: list[tuple[str, str, str]] = []  # (folder, message id, "upsert"|"removed")
        self.ids = itertools.count(1)
        self.created_folders = 0
        self.sent: list[bytes] = []
        self.event_answers: list[tuple[str, str, dict]] = []
        self.fail_with: int | None = None
        self.delay: float = 0.0
        self.send_fails: int | None = None
        self.unpaged_folders = False
        self.fail_ids: set[str] = set()  # a $batch call on these answers 429
        self.batches: list[int] = []  # calls in each $batch
        self.gone_before: int | None = None  # delta answers 410 for a cursor older than this
        self.page_size: int | None = None  # delta items per page; None answers all at once

    def add(self, folder="inbox", **fields) -> str:
        mid = fields.pop("id", f"m{next(self.ids)}")
        message = {
            "id": mid,
            "conversationId": fields.pop("conversationId", f"c-{mid}"),
            "from": {"emailAddress": {"name": "Ana", "address": "ana@example.com"}},
            "toRecipients": [{"emailAddress": {"address": "ops@northwind.example.com"}}],
            "subject": f"Subject {mid}",
            "receivedDateTime": datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
            "isRead": False,
            "flag": {"flagStatus": "notFlagged"},
            "hasAttachments": False,
            "categories": [],
            "@odata.type": "#microsoft.graph.message",
            "_folder": f"f-{folder}",
            "_raw": raw_mail(),
            **fields,
        }
        self.messages[mid] = message
        self.log.append((message["_folder"], mid, "upsert"))
        return mid

    def update(self, mid: str, **fields) -> None:
        self.messages[mid].update(fields)
        self.log.append((self.messages[mid]["_folder"], mid, "upsert"))

    def delete(self, mid: str) -> None:
        folder = self.messages.pop(mid)["_folder"]
        self.log.append((folder, mid, "removed"))

    def _public(self, message: dict) -> dict:
        public = {k: v for k, v in message.items() if not k.startswith("_")}
        return {**public, "parentFolderId": message["_folder"]}

    def _app(self) -> web.Application:
        @web.middleware
        async def guard(request: web.Request, handler):
            self.requests.append((request.method, request.path_qs))
            self.bodies.append((request.path, await request.read()))
            if self.delay:
                await asyncio.sleep(self.delay)
            if request.headers.get("Authorization") != f"Bearer {self.token}":
                return web.json_response({"error": "nope"}, status=401)
            if self.fail_with:
                return web.json_response({"error": "boom"}, status=self.fail_with)
            return await handler(request)

        app = web.Application(middlewares=[guard])
        r = app.router
        r.add_get("/me/mailFolders", self.list_folders)
        r.add_post("/me/mailFolders", self.create_folder)
        r.add_get("/me/mailFolders/{fid}", self.get_folder)
        r.add_patch("/me/mailFolders/{fid}", self.rename_folder)
        r.add_delete("/me/mailFolders/{fid}", self.remove_folder)
        r.add_get("/me/mailFolders/{fid}/messages/delta", self.delta)
        r.add_get("/me/mailFolders/{fid}/messages", self.folder_messages)
        r.add_get("/me/messages", self.search)
        r.add_post("/me/messages", self.create_draft)
        r.add_get("/me/messages/{mid}/$value", self.value)
        r.add_get("/me/messages/{mid}", self.get_message)
        r.add_patch("/me/messages/{mid}", self.patch_message)
        r.add_delete("/me/messages/{mid}", self.delete_message)
        r.add_post("/me/messages/{mid}/move", self.move)
        r.add_post("/me/messages/{mid}/permanentDelete", self.permanent)
        r.add_post("/$batch", self.batch)
        r.add_post("/me/sendMail", self.send_mail)
        r.add_post("/me/events/{eid}/{answer}", self.answer_event)
        return app

    def serving(self):
        from contextlib import asynccontextmanager

        @asynccontextmanager
        async def run():
            async with serve(self._app()) as url:
                self.url = url
                yield self

        return run()

    def _folder_id(self, fid: str) -> str:
        return f"f-{fid}" if f"f-{fid}" in self.folders else fid

    async def list_folders(self, request):
        rows = [self._folder_json(f) for f in self.folders.values()]
        top = int(request.query.get("$top", "0"))
        if not top or self.unpaged_folders:
            return web.json_response({"value": rows})
        skip = int(request.query.get("skip", "0"))
        answer: dict = {"value": rows[skip : skip + top]}
        if skip + top < len(rows):
            answer["@odata.nextLink"] = f"{self.url}/me/mailFolders?$top={top}&skip={skip + top}"
        return web.json_response(answer)

    def _folder_json(self, folder: dict) -> dict:
        return {"id": folder["id"], "displayName": folder["displayName"], "parentFolderId": "root"}

    async def get_folder(self, request):
        folder = self.folders.get(self._folder_id(request.match_info["fid"]))
        if folder is None:
            return web.json_response({}, status=404)
        return web.json_response(self._folder_json(folder))

    async def rename_folder(self, request):
        folder = self.folders[request.match_info["fid"]]
        folder["displayName"] = (await request.json())["displayName"]
        return web.json_response(self._folder_json(folder))

    async def remove_folder(self, request):
        del self.folders[request.match_info["fid"]]
        return web.Response(status=204)

    async def create_folder(self, request):
        body = await request.json()
        self.created_folders += 1
        fid = f"f-new{self.created_folders}"
        self.folders[fid] = {"id": fid, "displayName": body["displayName"]}
        return web.json_response(self._folder_json(self.folders[fid]), status=201)

    async def delta(self, request):
        fid = self._folder_id(request.match_info["fid"])
        since = int(request.query.get("since", "-1"))
        entries: dict[str, dict] = {}
        if self.gone_before is not None and 0 <= since < self.gone_before:
            return web.json_response({"error": "gone"}, status=410)
        if since < 0:
            for message in self.messages.values():
                if message["_folder"] == fid:
                    entries[message["id"]] = self._public(message)
        else:
            for folder, mid, kind in self.log[since:]:
                if folder != fid:
                    continue
                if kind == "removed" or mid not in self.messages:
                    entries[mid] = {"id": mid, "@removed": {"reason": "deleted"}}
                else:
                    entries[mid] = self._public(self.messages[mid])
        values = list(entries.values())
        if self.page_size:
            skip = int(request.query.get("skip", "0"))
            if skip + self.page_size < len(values):
                more = f"{self.url}/me/mailFolders/{fid}/messages/delta?since={since}"
                more += f"&skip={skip + self.page_size}&stamp={request.query.get('stamp', len(self.log))}"
                return web.json_response(
                    {"value": values[skip : skip + self.page_size], "@odata.nextLink": more}
                )
            values = values[skip:]
        link = f"{self.url}/me/mailFolders/{fid}/messages/delta?since={len(self.log)}"
        return web.json_response({"value": values, "@odata.deltaLink": link})

    async def folder_messages(self, request):
        fid = self._folder_id(request.match_info["fid"])
        before = request.query.get("$filter", "")
        rows = [m for m in self.messages.values() if m["_folder"] == fid]
        rows.sort(key=lambda m: m["receivedDateTime"], reverse=True)
        top = int(request.query.get("$top", "100"))
        return web.json_response({"value": [self._public(m) for m in rows[:top]], "filter": before})

    async def search(self, request):
        query = request.query
        rows = list(self.messages.values())
        if "$filter" in query and "flagged" in query["$filter"]:
            rows = [m for m in rows if m["flag"]["flagStatus"] == "flagged"]
        return web.json_response({"value": [self._public(m) for m in rows]})

    async def value(self, request):
        message = self.messages.get(request.match_info["mid"])
        if message is None:
            return web.Response(status=404)
        return web.Response(body=message["_raw"], content_type="message/rfc822")

    async def get_message(self, request):
        message = self.messages.get(request.match_info["mid"])
        if message is None:
            return web.json_response({}, status=404)
        out = self._public(message)
        if "event" in message:
            out["event"] = message["event"]
        return web.json_response(out)

    async def batch(self, request):
        """Each call answers as its own route would: PATCH, move and permanentDelete."""
        sent = (await request.json())["requests"]
        self.batches.append(len(sent))
        answers = []
        for call in sent:
            parts = call["url"].split("/")  # /me/messages/{id}[/action]
            mid, action = parts[3], parts[4] if len(parts) > 4 else ""
            if mid in self.fail_ids:
                answers.append({"id": call["id"], "status": 429, "body": {}})
            elif mid not in self.messages:
                answers.append({"id": call["id"], "status": 404, "body": {}})
            elif call["method"] == "PATCH":
                self._patch(mid, call["body"])
                answers.append({"id": call["id"], "status": 200, "body": {}})
            elif action == "move":
                answers.append(
                    {"id": call["id"], "status": 201, "body": self._move(mid, call["body"])}
                )
            else:
                self.delete(mid)
                answers.append({"id": call["id"], "status": 204, "body": None})
        return web.json_response({"responses": answers})

    def _patch(self, mid, body):
        fields = {}
        if "isRead" in body:
            fields["isRead"] = body["isRead"]
        if "flag" in body:
            fields["flag"] = body["flag"]
        self.update(mid, **fields)

    async def patch_message(self, request):
        mid = request.match_info["mid"]
        self._patch(mid, await request.json())
        return web.json_response(self._public(self.messages[mid]))

    async def delete_message(self, request):
        self.delete(request.match_info["mid"])
        return web.Response(status=204)

    async def create_draft(self, request):
        raw = base64.b64decode(await request.read())
        parsed = message_from_bytes(raw, policy=policy.default)
        mid = self.add("drafts", subject=parsed["Subject"] or "", _raw=raw, isDraft=True)
        return web.json_response({"id": mid}, status=201)

    async def move(self, request):
        return web.json_response(
            self._move(request.match_info["mid"], await request.json()), status=201
        )

    def _move(self, mid, body):
        message = self.messages.pop(mid)
        self.log.append((message["_folder"], mid, "removed"))
        new = f"{mid}-moved"
        message["id"] = new
        message["_folder"] = body["destinationId"]
        self.messages[new] = message
        self.log.append((message["_folder"], new, "upsert"))
        return {"id": new}

    async def permanent(self, request):
        self.delete(request.match_info["mid"])
        return web.Response(status=204)

    async def send_mail(self, request):
        if self.send_fails:
            return web.json_response({"error": {"message": "no"}}, status=self.send_fails)
        self.sent.append(base64.b64decode(await request.read()))
        return web.Response(status=202)

    async def answer_event(self, request):
        self.event_answers.append(
            (request.match_info["eid"], request.match_info["answer"], await request.json())
        )
        return web.Response(status=202)
