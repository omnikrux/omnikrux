"""Microsoft 365 and Outlook.com mail through Microsoft Graph."""

import base64
import logging
import time
from dataclasses import replace
from datetime import UTC, datetime
from email.message import EmailMessage
from typing import Literal
from urllib.parse import quote

import aiohttp

from omnikrux.email.providers import (
    Changes,
    Endpoints,
    Folder,
    Header,
    Moved,
    ProviderError,
    Query,
    api,
    term,
)

SELECT = "id,parentFolderId,conversationId,from,toRecipients,subject,receivedDateTime,isRead,flag,hasAttachments,categories"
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
# shortcut: delta starts from the last 60 days; a pass follows at most 5 pages and keeps the next
# link as its cursor, so the next pass continues; older mail loads on scroll through `older`.
FIRST_WINDOW_DAYS = 60
MAX_PAGES = 5
BATCH = 20  # Graph's limit of calls in one $batch
FOLDERS_KEPT = 300.0  # seconds a folder list is reused
# (graph url, token) -> (time read, folders); providers are made per call, so this lives here
_folders: dict[tuple[str, str], tuple[float, list[Folder]]] = {}
log = logging.getLogger(__name__)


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
        folder_id=item.get("parentFolderId"),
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
        key = (self._base, self._token)
        kept = _folders.get(key)
        if kept is not None and time.monotonic() - kept[0] < FOLDERS_KEPT:
            return list(kept[1])
        found = await self._read_folders()
        for old in [k for k, (at, _) in _folders.items() if time.monotonic() - at >= FOLDERS_KEPT]:
            del _folders[old]
        _folders[key] = (time.monotonic(), found)
        return list(found)

    async def _read_folders(self) -> list[Folder]:
        found: dict[str, Folder] = {}
        for alias, role in WELL_KNOWN.items():
            try:
                item = await self._call("GET", f"/me/mailFolders/{alias}")
            except ProviderError as exc:
                if exc.code == "not_found":  # an account without an Archive folder
                    continue
                raise
            found[item["id"]] = Folder(item["id"], item["displayName"], role, None)
        page = await self._call("GET", "/me/mailFolders", params={"$top": "100"})
        while True:
            for item in page["value"]:
                if item["id"] not in found:
                    role = "snoozed" if item["displayName"] == SNOOZED else "other"
                    found[item["id"]] = Folder(item["id"], item["displayName"], role, None)
            if not page.get("@odata.nextLink"):
                return list(found.values())
            page = await self._call("GET", page["@odata.nextLink"])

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
            url = f"/me/mailFolders/{quote(folder.folder_id, safe='')}/messages/delta"
            params = {"$select": SELECT, "$filter": f"receivedDateTime ge {moment}"}
        delta, more = cursor or "", False
        for _ in range(MAX_PAGES if not cursor else 50):
            try:
                page = await self._call(
                    "GET", url, params=params, headers={"Prefer": "odata.maxpagesize=100"}
                )
            except ProviderError as exc:
                if exc.code == "not_found" and cursor:  # the delta link expired (410): start over
                    return replace(await self.changes(folder, None, known), reset=True)
                if exc.code == "not_found":  # the folder list kept may name a deleted folder
                    _folders.pop((self._base, self._token), None)
                raise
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
        else:  # keep what was read; the next link is where the next pass goes on
            delta, more = url, True
        return Changes(list(upserts.values()), sorted(removed), delta, more=more)

    async def older(self, folder: Folder, before: datetime, limit: int = 200) -> list[Header]:
        moment = before.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")
        page = await self._call(
            "GET",
            f"/me/mailFolders/{quote(folder.folder_id, safe='')}/messages",
            params={
                "$select": SELECT,
                "$top": str(limit),
                "$orderby": "receivedDateTime desc",
                "$filter": f"receivedDateTime lt {moment}",
            },
        )
        return [header_of(item) for item in page["value"]]

    async def raw(self, message_id: str) -> bytes:
        return await self._call(
            "GET", f"/me/messages/{quote(message_id, safe='')}/$value", raw=True
        )

    async def search(self, query: Query, limit: int = 100) -> list[Header]:
        params = {"$select": SELECT, "$top": str(limit)}
        if query.flagged:
            params["$filter"] = "flag/flagStatus eq 'flagged'"
        else:
            parts = []
            for key, value in (("from", query.from_), ("to", query.to), ("subject", query.subject)):
                if value:
                    parts.append(term(key, value))
            if query.has_attachment:
                parts.append("hasAttachments:true")
            if query.text:
                parts.append(query.text.replace('"', " "))
            params["$search"] = '"' + " ".join(parts).replace('"', '\\"') + '"'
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
        await self._batch([("PATCH", f"/me/messages/{quote(i, safe='')}", body) for i in ids])

    async def move(self, ids: list[str], to: Folder) -> list[str]:
        """The new ids of the mails that moved; raises only when none did (the calls run together,
        so the ones that worked must still be reported)."""
        answers = await self._batch(
            [
                ("POST", f"/me/messages/{quote(i, safe='')}/move", {"destinationId": to.folder_id})
                for i in ids
            ],
            partial=True,
        )
        moved = Moved(a["id"] for a in answers if isinstance(a, dict))
        if not moved and answers:
            raise next(a for a in answers if isinstance(a, ProviderError))
        # a mail that is already gone counts as done: a retry could never move it
        gone = lambda a: isinstance(a, ProviderError) and a.code == "not_found"
        moved.old = [i for i, a in zip(ids, answers, strict=True) if isinstance(a, dict) or gone(a)]
        moved.left = len(ids) - len(moved.old)
        return moved

    async def delete_forever(self, ids: list[str]) -> None:
        await self._batch(
            [("POST", f"/me/messages/{quote(i, safe='')}/permanentDelete", {}) for i in ids]
        )

    async def _batch(
        self, calls: list[tuple[str, str, dict]], partial: bool = False
    ) -> list[dict | ProviderError]:
        """The calls through `$batch`, 20 at a time; the first failed one raises as a single call
        would, or with `partial` it stands in its place. In the order of `calls`."""
        out: list[dict | ProviderError] = []
        for start in range(0, len(calls), BATCH):
            chunk = calls[start : start + BATCH]
            body = {
                "requests": [
                    {
                        "id": str(n),
                        "method": method,
                        "url": url,
                        "body": payload,
                        "headers": {"Content-Type": "application/json"},
                    }
                    for n, (method, url, payload) in enumerate(chunk)
                ]
            }
            answer = await self._call("POST", "/$batch", json=body)
            by_id = {r["id"]: r for r in answer.get("responses", [])}
            for n in range(len(chunk)):
                response = by_id.get(str(n)) or {"status": 500}
                status = response["status"]
                error = None
                if status == 401:
                    error = ProviderError("auth_failed")
                elif status in (404, 410):
                    error = ProviderError("not_found")
                    _folders.pop((self._base, self._token), None)
                elif status in (408, 429) or status >= 500:
                    error = ProviderError("unreachable")
                elif status >= 400:
                    error = ProviderError("rejected")
                if error and not partial:
                    raise error
                out.append(error or response.get("body") or {})
        return out

    async def create_folder(self, name: str) -> Folder:
        item = await self._call("POST", "/me/mailFolders", json={"displayName": name})
        _folders.pop((self._base, self._token), None)
        return Folder(item["id"], item["displayName"], "other", None)

    async def rename_folder(self, folder: Folder, name: str) -> Folder:
        item = await self._call(
            "PATCH",
            f"/me/mailFolders/{quote(folder.folder_id, safe='')}",
            json={"displayName": name},
        )
        _folders.pop((self._base, self._token), None)
        return Folder(item["id"], item["displayName"], folder.role, None)

    async def delete_folder(self, folder: Folder, trash: Folder | None) -> None:
        """Every message goes to `trash` first; the folder is removed only when that worked."""
        ids: list[str] = []
        page = await self._call(
            "GET",
            f"/me/mailFolders/{quote(folder.folder_id, safe='')}/messages",
            params={"$select": "id", "$top": "100"},
        )
        while True:
            ids += [m["id"] for m in page["value"]]
            if not page.get("@odata.nextLink"):
                break
            page = await self._call("GET", page["@odata.nextLink"])
        if ids:
            if trash is None:
                raise ProviderError("rejected", "This account has no Trash folder.")
            if (await self.move(ids, trash)).left:  # move() reports partial success
                raise ProviderError(
                    "rejected", "Some mail could not be moved to Trash, so the folder stays."
                )
        await self._call("DELETE", f"/me/mailFolders/{quote(folder.folder_id, safe='')}")
        _folders.pop((self._base, self._token), None)

    async def ensure_folder(self, role: Literal["snoozed"]) -> Folder:
        if self._snoozed is None:
            for folder in await self.folders():
                if folder.role == "snoozed":
                    self._snoozed = folder
                    break
            else:
                item = await self._call("POST", "/me/mailFolders", json={"displayName": SNOOZED})
                self._snoozed = Folder(item["id"], SNOOZED, "snoozed", None)
                _folders.pop((self._base, self._token), None)
        return self._snoozed

    async def _own_draft(self, message_id: str) -> None:
        # a draft id is only ever a draft, never received mail
        item = await self._call(
            "GET", f"/me/messages/{quote(message_id, safe='')}", params={"$select": "isDraft"}
        )
        if not item.get("isDraft"):
            raise ProviderError("not_found", "That draft does not exist.")

    async def save_draft(self, message: EmailMessage, replace_id: str | None) -> str:
        if replace_id:  # a draft of this account, or nothing is saved and nothing is deleted
            await self._own_draft(replace_id)
        item = await self._call(
            "POST",
            "/me/messages",
            data=base64.b64encode(message.as_bytes()),
            headers={"Content-Type": "text/plain"},
        )
        if replace_id:  # the old copy goes only once the new one exists
            try:
                await self.delete_draft(replace_id)
            except ProviderError:  # the new draft exists: a leftover copy is only a warning
                log.warning("The old copy of a saved draft could not be removed")
        return item["id"]

    async def draft(self, draft_id: str) -> bytes:
        await self._own_draft(draft_id)
        return await self.raw(draft_id)

    async def delete_draft(self, draft_id: str) -> None:
        try:
            await self._own_draft(draft_id)
            await self._call("DELETE", f"/me/messages/{quote(draft_id, safe='')}")
        except ProviderError as exc:
            if exc.code != "not_found":
                raise

    async def rsvp(
        self, message_id: str, uid: str, answer: Literal["accept", "tentative", "decline"]
    ) -> None:
        item = await self._call(
            "GET",
            f"/me/messages/{quote(message_id, safe='')}",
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
