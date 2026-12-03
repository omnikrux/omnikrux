"""Microsoft 365 and Outlook.com mail through Microsoft Graph."""

import base64
from datetime import UTC, datetime
from email.message import EmailMessage
from typing import Literal

import aiohttp

from omnikrux.email.providers import (
    Changes,
    Endpoints,
    Folder,
    Header,
    ProviderError,
    Query,
    api,
)

SELECT = "id,conversationId,from,toRecipients,subject,receivedDateTime,isRead,flag,hasAttachments,categories"
WELL_KNOWN = {
    "inbox": "inbox",
    "drafts": "drafts",
    "sentitems": "sent",
    "archive": "archive",
    "deleteditems": "trash",
    "junkemail": "junk",
}
ANSWERS = {"accept": "accept", "tentative": "tentativelyAccept", "decline": "decline"}
SNOOZED = "Snoozed"
# shortcut: delta starts from the last 60 days and follows at most 5 pages, older mail loads on
# scroll through `older`; upgrade when users need the full folder cached.
FIRST_WINDOW_DAYS = 60
MAX_PAGES = 5


def header_of(item: dict) -> Header:
    sender = (item.get("from") or {}).get("emailAddress") or {}
    sent = datetime.fromisoformat(item["receivedDateTime"])
    return Header(
        message_id=item["id"],
        thread_id=item.get("conversationId") or item["id"],
        from_name=sender.get("name") or sender.get("address") or "",
        from_addr=sender.get("address") or "",
        to_count=len(item.get("toRecipients") or []),
        to_name=next(
            (
                r["emailAddress"].get("name") or r["emailAddress"].get("address") or ""
                for r in item.get("toRecipients") or []
            ),
            "",
        ),
        subject=item.get("subject") or "",
        sent_at=sent.astimezone(UTC),
        unread=not item.get("isRead", False),
        flagged=(item.get("flag") or {}).get("flagStatus") == "flagged",
        has_attachment=bool(item.get("hasAttachments")),
        invite=item.get("@odata.type") == "#microsoft.graph.eventMessageRequest",
        labels=list(item.get("categories") or []),
    )


class GraphProvider:
    supports_idle = False
    supports_delete_forever = True

    def __init__(self, creds: dict, endpoints: Endpoints, session: aiohttp.ClientSession) -> None:
        self._token = creds["access_token"]
        self._base = endpoints.graph.rstrip("/")
        self._session = session
        self._snoozed: Folder | None = None

    async def _call(self, method: str, path: str, **kw):
        url = path if path.startswith("http") else self._base + path
        return await api(self._session, method, url, self._token, **kw)

    async def folders(self) -> list[Folder]:
        found: dict[str, Folder] = {}
        for alias, role in WELL_KNOWN.items():
            try:
                item = await self._call("GET", f"/me/mailFolders/{alias}")
            except ProviderError as exc:
                if exc.code == "not_found":  # an account without an Archive folder
                    continue
                raise
            found[item["id"]] = Folder(item["id"], item["displayName"], role, None)
        for item in (await self._call("GET", "/me/mailFolders", params={"$top": "100"}))["value"]:
            if item["id"] not in found:
                role = "snoozed" if item["displayName"] == SNOOZED else "other"
                found[item["id"]] = Folder(item["id"], item["displayName"], role, None)
        return list(found.values())

    async def changes(
        self, folder: Folder, cursor: str | None, known: dict | None = None
    ) -> Changes:
        upserts: dict[str, Header] = {}
        removed: set[str] = set()
        if cursor:
            url, params = cursor, None
        else:
            since = datetime.now(UTC).timestamp() - FIRST_WINDOW_DAYS * 86400
            moment = datetime.fromtimestamp(since, UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
            url = f"/me/mailFolders/{folder.folder_id}/messages/delta"
            params = {"$select": SELECT, "$filter": f"receivedDateTime ge {moment}"}
        delta = cursor or ""
        for _ in range(MAX_PAGES if not cursor else 50):
            page = await self._call(
                "GET", url, params=params, headers={"Prefer": "odata.maxpagesize=100"}
            )
            for item in page.get("value", []):
                if "@removed" in item:
                    removed.add(item["id"])
                    upserts.pop(item["id"], None)
                else:
                    upserts[item["id"]] = header_of(item)
                    removed.discard(item["id"])
            if "@odata.deltaLink" in page:
                delta = page["@odata.deltaLink"]
                break
            url, params = page["@odata.nextLink"], None
        else:
            raise ProviderError("unreachable", "The mailbox is too large to read at once.")
        return Changes(list(upserts.values()), sorted(removed), delta)

    async def older(self, folder: Folder, before: datetime, limit: int = 200) -> list[Header]:
        moment = before.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        page = await self._call(
            "GET",
            f"/me/mailFolders/{folder.folder_id}/messages",
            params={
                "$select": SELECT,
                "$top": str(limit),
                "$orderby": "receivedDateTime desc",
                "$filter": f"receivedDateTime lt {moment}",
            },
        )
        return [header_of(item) for item in page["value"]]

    async def raw(self, message_id: str) -> bytes:
        return await self._call("GET", f"/me/messages/{message_id}/$value", raw=True)

    async def search(self, query: Query, limit: int = 100) -> list[Header]:
        params = {"$select": SELECT, "$top": str(limit)}
        if query.flagged:
            params["$filter"] = "flag/flagStatus eq 'flagged'"
        else:
            parts = []
            if query.from_:
                parts.append(f"from:{query.from_}")
            if query.to:
                parts.append(f"to:{query.to}")
            if query.subject:
                parts.append(
                    f'subject:"{query.subject}"'
                    if " " in query.subject
                    else f"subject:{query.subject}"
                )
            if query.has_attachment:
                parts.append("hasAttachments:true")
            if query.text:
                parts.append(query.text)
            params["$search"] = '"' + " ".join(parts).replace('"', "") + '"'
        page = await self._call("GET", "/me/messages", params=params)
        return [header_of(item) for item in page["value"]]

    async def set_flags(
        self, ids: list[str], *, unread: bool | None = None, flagged: bool | None = None
    ) -> None:
        body: dict = {}
        if unread is not None:
            body["isRead"] = not unread
        if flagged is not None:
            body["flag"] = {"flagStatus": "flagged" if flagged else "notFlagged"}
        for message_id in ids:  # shortcut: one call per message, use $batch when lists get long
            await self._call("PATCH", f"/me/messages/{message_id}", json=body)

    async def move(self, ids: list[str], to: Folder) -> list[str]:
        moved = []
        for message_id in ids:
            answer = await self._call(
                "POST", f"/me/messages/{message_id}/move", json={"destinationId": to.folder_id}
            )
            moved.append(answer["id"])
        return moved

    async def delete_forever(self, ids: list[str]) -> None:
        for message_id in ids:
            await self._call("POST", f"/me/messages/{message_id}/permanentDelete", json={})

    async def ensure_folder(self, role: Literal["snoozed"]) -> Folder:
        if self._snoozed is None:
            for folder in await self.folders():
                if folder.role == "snoozed":
                    self._snoozed = folder
                    break
            else:
                item = await self._call("POST", "/me/mailFolders", json={"displayName": SNOOZED})
                self._snoozed = Folder(item["id"], SNOOZED, "snoozed", None)
        return self._snoozed

    async def _own_draft(self, message_id: str) -> None:
        # a draft id is only ever a draft, never received mail
        item = await self._call("GET", f"/me/messages/{message_id}", params={"$select": "isDraft"})
        if not item.get("isDraft"):
            raise ProviderError("not_found", "That draft does not exist.")

    async def save_draft(self, message: EmailMessage, replace_id: str | None) -> str:
        item = await self._call(
            "POST",
            "/me/messages",
            data=base64.b64encode(message.as_bytes()),
            headers={"Content-Type": "text/plain"},
        )
        if replace_id:  # the old copy goes only once the new one exists
            await self.delete_draft(replace_id)
        return item["id"]

    async def draft(self, draft_id: str) -> bytes:
        await self._own_draft(draft_id)
        return await self.raw(draft_id)

    async def delete_draft(self, draft_id: str) -> None:
        try:
            await self._own_draft(draft_id)
            await self._call("DELETE", f"/me/messages/{draft_id}")
        except ProviderError as exc:
            if exc.code != "not_found":
                raise

    async def rsvp(
        self, message_id: str, uid: str, answer: Literal["accept", "tentative", "decline"]
    ) -> None:
        item = await self._call(
            "GET",
            f"/me/messages/{message_id}",
            params={"$expand": "microsoft.graph.eventMessage/event($select=id)"},
        )
        event = (item.get("event") or {}).get("id")
        if not event:
            raise ProviderError("not_found", "This invitation has no event to answer.")
        await self._call(
            "POST", f"/me/events/{event}/{ANSWERS[answer]}", json={"sendResponse": True}
        )

    def idle(self, folder: Folder):
        raise NotImplementedError

    async def close(self) -> None:
        return None
