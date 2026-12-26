"""A stand-in for the Gmail API and the calendar events it needs for invitations."""

import base64
import itertools
from contextlib import asynccontextmanager

from aiohttp import web

from tests.email.serving import serve

P = "/gmail/v1/users/me"


def b64(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


class FakeGmail:
    def __init__(self, token="tok-google", calendar_token="cal-google") -> None:
        self.token = token
        self.calendar_token = calendar_token
        self.url = ""
        self.requests: list[tuple[str, str]] = []
        self.labels = {
            "INBOX": {"id": "INBOX", "name": "INBOX", "type": "system"},
            "SENT": {"id": "SENT", "name": "SENT", "type": "system"},
            "DRAFT": {"id": "DRAFT", "name": "DRAFT", "type": "system"},
            "TRASH": {"id": "TRASH", "name": "TRASH", "type": "system"},
            "SPAM": {"id": "SPAM", "name": "SPAM", "type": "system"},
            "UNREAD": {"id": "UNREAD", "name": "UNREAD", "type": "system"},
            "Label_1": {"id": "Label_1", "name": "Access requests", "type": "user"},
        }
        self.messages: dict[str, dict] = {}
        self.history: list[tuple[int, dict]] = []
        self.history_id = 100
        self.expired_before = 0  # history ids below this answer 404
        self.drafts: dict[str, bytes] = {}
        self.aliases: list[dict] = []  # the "send mail as" list
        self.events: dict[str, dict] = {
            "ev-1": {
                "id": "ev-1",
                "iCalUID": "uid-1",
                "attendees": [
                    {
                        "email": "ops@northwind.example.com",
                        "self": True,
                        "responseStatus": "needsAction",
                    }
                ],
            }
        }
        self.patches: list[dict] = []
        self.ids = itertools.count(1)
        self.fail_with: int | None = None
        self.history_page: int | None = None  # history records per page; None answers all

    def add(self, labels=("INBOX", "UNREAD"), **fields) -> str:
        mid = fields.pop("id", f"g{next(self.ids)}")
        self.history_id += 1
        self.messages[mid] = {
            "id": mid,
            "threadId": fields.pop("threadId", f"t-{mid}"),
            "labelIds": list(labels),
            "internalDate": str(1_764_000_000_000 + self.history_id * 1000),
            "subject": fields.pop("subject", f"Subject {mid}"),
            "content_type": fields.pop("content_type", "text/plain"),
            "from": fields.pop("sender", "Ana <ana@example.com>"),
            "to": fields.pop("to", "ops@northwind.example.com"),
            "raw": fields.pop("raw", b"From: ana@example.com\r\nSubject: x\r\n\r\nBody text\r\n"),
        }
        self.history.append((self.history_id, {"messagesAdded": [{"message": {"id": mid}}]}))
        return mid

    def remove_label(self, mid: str, label: str) -> None:
        self.messages[mid]["labelIds"].remove(label)
        self.history_id += 1
        self.history.append(
            (
                self.history_id,
                {"labelsRemoved": [{"message": {"id": mid}, "labelIds": [label]}]},
            )
        )

    def _app(self) -> web.Application:
        @web.middleware
        async def guard(request: web.Request, handler):
            self.requests.append((request.method, request.path_qs))
            token = self.calendar_token if request.path.startswith("/calendar") else self.token
            if request.headers.get("Authorization") != f"Bearer {token}":
                return web.json_response({"error": "nope"}, status=401)
            if self.fail_with:
                return web.json_response({"error": "boom"}, status=self.fail_with)
            return await handler(request)

        app = web.Application(middlewares=[guard])
        r = app.router
        r.add_get(P + "/labels", self.list_labels)
        r.add_post(P + "/labels", self.create_label)
        r.add_patch(P + "/labels/{lid}", self.rename_label)
        r.add_delete(P + "/labels/{lid}", self.drop_label)
        r.add_get(P + "/profile", self.profile)
        r.add_get(P + "/settings/sendAs", self.send_as)
        r.add_get(P + "/messages", self.list_messages)
        r.add_get(P + "/messages/{mid}", self.get_message)
        r.add_post(P + "/messages/{mid}/modify", self.modify)
        r.add_post(P + "/messages/batchModify", self.batch_modify)
        r.add_post(P + "/messages/{mid}/trash", self.trash)
        r.add_get(P + "/history", self.history_list)
        r.add_post(P + "/drafts", self.create_draft)
        r.add_get(P + "/drafts", self.list_drafts)
        r.add_get(P + "/drafts/{did}", self.get_draft)
        r.add_put(P + "/drafts/{did}", self.put_draft)
        r.add_delete(P + "/drafts/{did}", self.delete_draft)
        r.add_get("/calendar/v3/calendars/primary/events", self.find_event)
        r.add_patch("/calendar/v3/calendars/primary/events/{eid}", self.patch_event)
        return app

    def serving(self):
        @asynccontextmanager
        async def run():
            async with serve(self._app()) as url:
                self.url = url
                yield self

        return run()

    async def send_as(self, request):
        if getattr(self, "send_as_down", False):
            return web.Response(status=503)
        return web.json_response({"sendAs": self.aliases})

    async def list_labels(self, request):
        return web.json_response({"labels": list(self.labels.values())})

    async def rename_label(self, request):
        label = self.labels[request.match_info["lid"]]
        label["name"] = (await request.json())["name"]
        return web.json_response(label)

    async def drop_label(self, request):
        del self.labels[request.match_info["lid"]]
        return web.Response(status=204)

    async def create_label(self, request):
        body = await request.json()
        lid = f"Label_{len(self.labels) + 1}"
        self.labels[lid] = {"id": lid, "name": body["name"], "type": "user"}
        return web.json_response(self.labels[lid])

    async def profile(self, request):
        return web.json_response({"historyId": str(self.history_id)})

    async def list_messages(self, request):
        wanted = request.query.getall("labelIds", [])
        rows = [m for m in self.messages.values() if all(w in m["labelIds"] for w in wanted)]
        rows.sort(key=lambda m: m["internalDate"], reverse=True)
        limit = int(request.query.get("maxResults", "100"))
        return web.json_response(
            {"messages": [{"id": m["id"], "threadId": m["threadId"]} for m in rows[:limit]]}
        )

    async def get_message(self, request):
        message = self.messages.get(request.match_info["mid"])
        if message is None:
            return web.json_response({}, status=404)
        fmt = request.query.get("format")
        if fmt == "raw":
            return web.json_response({"id": message["id"], "raw": b64(message["raw"])})
        headers = [
            {"name": "From", "value": message["from"]},
            {"name": "To", "value": message["to"]},
            {"name": "Subject", "value": message["subject"]},
            {"name": "Content-Type", "value": message["content_type"]},
        ]
        return web.json_response(
            {
                "id": message["id"],
                "threadId": message["threadId"],
                "labelIds": message["labelIds"],
                "internalDate": message["internalDate"],
                "payload": {"headers": headers},
            }
        )

    async def batch_modify(self, request):
        body = await request.json()
        for mid in body["ids"]:
            self._modify(self.messages[mid], body)
        return web.Response(status=204)

    async def modify(self, request):
        message = self.messages[request.match_info["mid"]]
        self._modify(message, await request.json())
        return web.json_response({"id": message["id"]})

    def _modify(self, message, body):
        for label in body.get("addLabelIds", []):
            if label not in message["labelIds"]:
                message["labelIds"].append(label)
        for label in body.get("removeLabelIds", []):
            if label in message["labelIds"]:
                self.remove_label(message["id"], label)

    async def trash(self, request):
        message = self.messages[request.match_info["mid"]]
        for label in list(message["labelIds"]):
            if label == "INBOX":
                self.remove_label(message["id"], label)
        message["labelIds"].append("TRASH")
        return web.json_response({"id": message["id"]})

    async def history_list(self, request):
        start = int(request.query["startHistoryId"])
        if start < self.expired_before:
            return web.json_response({}, status=404)
        label = request.query.get("labelId")
        out = []
        for hid, record in self.history:
            if hid <= start:
                continue
            removed = record.get("labelsRemoved")
            if label and removed and label not in removed[0]["labelIds"]:
                continue
            out.append({"id": str(hid), **record})
        if self.history_page:
            skip = int(request.query.get("pageToken", "0"))
            answer = {"history": out[skip : skip + self.history_page]}
            answer["historyId"] = str(self.history_id)
            if skip + self.history_page < len(out):
                answer["nextPageToken"] = str(skip + self.history_page)
            return web.json_response(answer)
        return web.json_response({"history": out, "historyId": str(self.history_id)})

    async def create_draft(self, request):
        body = await request.json()
        did = f"d{next(self.ids)}"
        self.drafts[did] = base64.urlsafe_b64decode(body["message"]["raw"] + "==")
        return web.json_response({"id": did})

    async def put_draft(self, request):
        body = await request.json()
        self.drafts[request.match_info["did"]] = base64.urlsafe_b64decode(
            body["message"]["raw"] + "=="
        )
        return web.json_response({"id": request.match_info["did"]})

    async def list_drafts(self, request):
        """Like Gmail: each draft has its own id, apart from the id of the message inside it."""
        return web.json_response(
            {"drafts": [{"id": d, "message": {"id": f"m-{d}"}} for d in self.drafts]}
        )

    async def get_draft(self, request):
        raw = self.drafts.get(request.match_info["did"])
        if raw is None:
            return web.json_response({}, status=404)
        return web.json_response({"id": request.match_info["did"], "message": {"raw": b64(raw)}})

    async def delete_draft(self, request):
        if self.drafts.pop(request.match_info["did"], None) is None:
            return web.json_response({}, status=404)
        return web.Response(status=204)

    async def find_event(self, request):
        uid = request.query["iCalUID"]
        return web.json_response(
            {"items": [e for e in self.events.values() if e["iCalUID"] == uid]}
        )

    async def patch_event(self, request):
        body = await request.json()
        self.patches.append(
            {"query": dict(request.query), "body": body, "id": request.match_info["eid"]}
        )
        self.events[request.match_info["eid"]]["attendees"] = body["attendees"]
        return web.json_response({})
