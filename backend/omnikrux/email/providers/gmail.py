"""Gmail through the Gmail API. Folders are labels; "All mail" is a folder with no label."""

import asyncio
import base64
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
    ProviderError,
    Query,
    address_of,
    addresses_of,
    api,
    recipient_count,
    term,
)

SYSTEM_ROLES = {
    "INBOX": "inbox",
    "SENT": "sent",
    "DRAFT": "drafts",
    "TRASH": "trash",
    "SPAM": "junk",
}
ALL_MAIL = "ALL"
SNOOZED = "Snoozed"
HEADERS = ["From", "To", "Cc", "Subject", "Date", "Content-Type"]
FIRST_PAGE = 100
CONCURRENCY = 10
BATCH_MODIFY = 1000  # Gmail's limit of messages in one batchModify
HISTORY_PAGES = 20  # pages of history one pass reads before it saves its place
ANSWERS = {"accept": "accepted", "tentative": "tentative", "decline": "declined"}


class GmailProvider:
    supports_idle = False
    supports_delete_forever = False  # the gmail.modify scope cannot delete for good

    def __init__(
        self,
        creds: dict,
        endpoints: Endpoints,
        session: aiohttp.ClientSession,
        *,
        calendar_token: str | None = None,
    ) -> None:
        self._token = creds["access_token"]
        self._address = creds.get("address", "")
        self._base = endpoints.gmail.rstrip("/") + "/gmail/v1/users/me"
        self._gcal = endpoints.gcal.rstrip("/")
        self._session = session
        self._calendar_token = calendar_token
        self._names: dict[str, str] = {}
        self._snoozed: Folder | None = None
        self._gate = asyncio.Semaphore(CONCURRENCY)

    async def _call(self, method: str, path: str, **kw):
        return await api(self._session, method, self._base + path, self._token, **kw)

    async def folders(self) -> list[Folder]:
        out = [Folder(ALL_MAIL, "All mail", "archive", None)]
        for item in (await self._call("GET", "/labels"))["labels"]:
            if item["id"] in SYSTEM_ROLES:
                out.append(Folder(item["id"], item["name"].title(), SYSTEM_ROLES[item["id"]]))
            elif item.get("type") == "user":
                self._names[item["id"]] = item["name"]
                role = "snoozed" if item["name"] == SNOOZED else "label"
                out.append(Folder(item["id"], item["name"], role))
        return out

    async def _header(self, message_id: str) -> Header | None:
        async with self._gate:
            try:
                item = await self._call(
                    "GET",
                    f"/messages/{quote(message_id, safe='')}",
                    params=[("format", "metadata"), *(("metadataHeaders", h) for h in HEADERS)],
                )
            except ProviderError as exc:
                if exc.code == "not_found":
                    return None
                raise
        headers = {h["name"].lower(): h["value"] for h in item["payload"]["headers"]}
        name, address = address_of(headers.get("from", ""))
        # not strict: a cut header ends mid entry, which must not drop the whole list
        recipients = addresses_of([headers.get("to", ""), headers.get("cc", "")], strict=False)
        label_ids = item.get("labelIds", [])
        return Header(
            message_id=item["id"],
            thread_id=item["threadId"],
            from_name=name or address,
            from_addr=address,
            to_count=recipient_count(headers.get("to", ""), headers.get("cc", "")),
            to_name=next((n or a for n, a in recipients if a), ""),
            subject=headers.get("subject", ""),
            sent_at=datetime.fromtimestamp(int(item["internalDate"]) / 1000, UTC),
            unread="UNREAD" in label_ids,
            flagged="STARRED" in label_ids,
            # shortcut: multipart/mixed stands for "has an attachment"; fetch the MIME
            # structure per row when users miss exceptions
            has_attachment="multipart/mixed" in headers.get("content-type", "").lower(),
            invite=False,  # shortcut: no invite badge on Gmail rows, fetch the MIME structure for rows when users miss it
            labels=[self._names[i] for i in label_ids if i in self._names],
            folder_id=ALL_MAIL,  # a message is in every folder its labels name: All mail has it
        )

    async def _headers(self, ids: list[str]) -> list[Header]:
        found = await asyncio.gather(*(self._header(i) for i in ids))
        return [h for h in found if h is not None]

    async def _list(self, folder: Folder | None, limit: int, q: str = "") -> list[str]:
        params: list[tuple[str, str]] = [("maxResults", str(limit))]
        if folder is not None and folder.folder_id != ALL_MAIL:
            params.append(("labelIds", folder.folder_id))
        if q:
            params.append(("q", q))
        page = await self._call("GET", "/messages", params=params)
        return [m["id"] for m in page.get("messages", [])]

    async def changes(
        self, folder: Folder, cursor: str | None, known: dict | None = None
    ) -> Changes:
        if cursor:
            try:
                return await self._history(folder, cursor)
            except ProviderError as exc:
                if exc.code != "not_found":  # 404: the history id is too old, start over
                    raise
        start = (await self._call("GET", "/profile"))["historyId"]  # before listing: no gap
        headers = await self._headers(await self._list(folder, FIRST_PAGE))
        return Changes(headers, [], str(start), reset=bool(cursor))

    async def _history(self, folder: Folder, cursor: str) -> Changes:
        params = [("startHistoryId", cursor)]
        if folder.folder_id != ALL_MAIL:
            params.append(("labelId", folder.folder_id))
        changed: set[str] = set()
        gone: set[str] = set()
        deleted: set[str] = set()

        def arrive(mail_id: str) -> None:
            if mail_id not in deleted:
                gone.discard(mail_id)
                changed.add(mail_id)

        def leave(mail_id: str) -> None:
            changed.discard(mail_id)
            gone.add(mail_id)

        newest = cursor
        more = False
        for _ in range(HISTORY_PAGES):
            page = await self._call("GET", "/history", params=params)
            records = page.get("history", [])
            for record in records:  # the last event of a mail wins: archived, then back, is back
                for entry in record.get("messagesAdded", []):
                    arrive(entry["message"]["id"])
                for entry in record.get("labelsAdded", []):
                    if folder.folder_id in entry.get("labelIds", []):
                        arrive(entry["message"]["id"])
                    elif entry["message"]["id"] not in gone:
                        changed.add(entry["message"]["id"])
                for entry in record.get("labelsRemoved", []):
                    if folder.folder_id in entry.get("labelIds", []):
                        leave(entry["message"]["id"])
                    elif entry["message"]["id"] not in gone:
                        changed.add(entry["message"]["id"])
                for entry in record.get("messagesDeleted", []):
                    leave(entry["message"]["id"])
                    deleted.add(entry["message"]["id"])
            if records:
                newest = str(records[-1]["id"])  # if the pages run out here, go on from this record
            token = page.get("nextPageToken")
            if not token:  # only the last page's id is the mailbox's current one
                newest = str(page.get("historyId", newest))
                break
            params = [p for p in params if p[0] != "pageToken"] + [("pageToken", token)]
        else:
            more = True
        upserts = await self._headers(sorted(changed - gone))
        missing = {i for i in changed - gone} - {h.message_id for h in upserts}
        return Changes(upserts, sorted(gone | missing), newest, more=more)

    async def older(self, folder: Folder, before: datetime, limit: int = 200) -> list[Header]:
        q = f"before:{int(before.timestamp())}"
        return await self._headers(await self._list(folder, limit, q))

    async def raw(self, message_id: str) -> bytes:
        try:
            item = await self._call(
                "GET", f"/messages/{quote(message_id, safe='')}", params={"format": "raw"}
            )
        except ProviderError as error:
            if error.code != "not_found":
                raise
            return await self.draft(message_id)  # a scheduled mail is known by its draft id
        return base64.urlsafe_b64decode(item["raw"] + "=" * (-len(item["raw"]) % 4))

    async def search(self, query: Query, limit: int = 100) -> list[Header]:
        parts = []
        for key, value in (("from", query.from_), ("to", query.to), ("subject", query.subject)):
            if value:
                parts.append(term(key, value))
        if query.has_attachment:
            parts.append("has:attachment")
        if query.flagged:
            parts.append("is:starred")
        if query.text:
            parts.append(query.text)
        return await self._headers(await self._list(None, limit, " ".join(parts)))

    async def _modify(self, ids: list[str], add: list[str], remove: list[str]) -> None:
        for start in range(0, len(ids), BATCH_MODIFY):
            await self._call(
                "POST",
                "/messages/batchModify",
                json={
                    "ids": ids[start : start + BATCH_MODIFY],
                    "addLabelIds": add,
                    "removeLabelIds": remove,
                },
            )

    async def set_flags(
        self, ids: list[str], *, unread: bool | None = None, flagged: bool | None = None
    ) -> None:
        add, remove = [], []
        for label, on in (("UNREAD", unread), ("STARRED", flagged)):
            if on is not None:
                (add if on else remove).append(label)
        await self._modify(ids, add, remove)

    async def move(self, ids: list[str], to: Folder) -> list[str]:
        if to.role == "trash":
            for message_id in ids:
                await self._call("POST", f"/messages/{quote(message_id, safe='')}/trash")
        elif to.role == "inbox":  # back from Snoozed: this provider may be new, so look it up
            if self._snoozed is None:
                self._snoozed = next((f for f in await self.folders() if f.role == "snoozed"), None)
            gone = [self._snoozed.folder_id] if self._snoozed else []
            await self._modify(ids, ["INBOX"], [*gone, "TRASH"])
        elif to.folder_id == ALL_MAIL:  # archive
            await self._modify(ids, [], ["INBOX"])
        else:
            await self._modify(ids, [to.folder_id], ["INBOX"])
        return list(ids)

    async def delete_forever(self, ids: list[str]) -> None:
        raise ProviderError("rejected", "Gmail mail can only be moved to Trash from here.")

    async def create_folder(self, name: str) -> Folder:
        item = await self._call("POST", "/labels", json={"name": name})
        return Folder(item["id"], item["name"], "label")

    async def rename_folder(self, folder: Folder, name: str) -> Folder:
        item = await self._call(
            "PATCH", f"/labels/{quote(folder.folder_id, safe='')}", json={"name": name}
        )
        return Folder(item["id"], item["name"], folder.role)

    async def delete_folder(self, folder: Folder, trash: Folder | None) -> None:
        """A label is a tag: removing it leaves every mail where it is (as Gmail itself does)."""
        await self._call("DELETE", f"/labels/{quote(folder.folder_id, safe='')}")

    async def ensure_folder(self, role: Literal["snoozed"]) -> Folder:
        if self._snoozed is None:
            for folder in await self.folders():
                if folder.role == "snoozed":
                    self._snoozed = folder
                    break
            else:
                item = await self._call("POST", "/labels", json={"name": SNOOZED})
                self._snoozed = Folder(item["id"], SNOOZED, "snoozed")
        return self._snoozed

    async def send_as(self) -> list[dict]:
        """The "send mail as" addresses Google has accepted, besides the account's own."""
        found = (await self._call("GET", "/settings/sendAs")).get("sendAs", [])
        return [
            {"address": i["sendAsEmail"], "name": i.get("displayName", "")}
            for i in found
            if i.get("sendAsEmail")
            and not i.get("isPrimary")
            and i.get("verificationStatus", "accepted") == "accepted"
        ]

    async def save_draft(self, message: EmailMessage, replace_id: str | None) -> str:
        raw = base64.urlsafe_b64encode(message.as_bytes()).decode()
        body = {"message": {"raw": raw}}
        if replace_id:  # replaced in place: never two copies
            try:
                item = await self._call(
                    "PUT", f"/drafts/{quote(await self._draft_id(replace_id), safe='')}", json=body
                )
            except ProviderError as exc:
                if exc.code == "not_found":
                    raise ProviderError("not_found", "That draft does not exist.") from None
                raise
        else:
            item = await self._call("POST", "/drafts", json=body)
        return item["id"]

    async def _draft_id(self, any_id: str) -> str:
        """The Drafts view lists messages, but Gmail's draft routes want the draft id: map one to the other."""
        token = None
        while True:
            page = await self._call(
                "GET",
                "/drafts",
                params={"maxResults": "100", **({"pageToken": token} if token else {})},
            )
            for item in page.get("drafts", []):
                if item.get("message", {}).get("id") == any_id:
                    return item["id"]
            token = page.get("nextPageToken")
            if not token:
                return any_id  # already a draft id

    async def draft(self, draft_id: str) -> bytes:
        item = await self._call(
            "GET",
            f"/drafts/{quote(await self._draft_id(draft_id), safe='')}",
            params={"format": "raw"},
        )
        raw = item["message"]["raw"]
        return base64.urlsafe_b64decode(raw + "=" * (-len(raw) % 4))

    async def delete_draft(self, draft_id: str) -> None:
        try:
            await self._call("DELETE", f"/drafts/{quote(await self._draft_id(draft_id), safe='')}")
        except ProviderError as exc:
            if exc.code != "not_found":
                raise

    async def rsvp(
        self, message_id: str, uid: str, answer: Literal["accept", "tentative", "decline"]
    ) -> None:
        if not self._calendar_token:
            raise ProviderError("auth_failed", "This account has not let Email use its calendar.")
        found = await api(
            self._session,
            "GET",
            f"{self._gcal}/calendars/primary/events",
            self._calendar_token,
            params={"iCalUID": uid},
        )
        if not found.get("items"):
            raise ProviderError("not_found", "This invitation is not in your calendar yet.")
        event = found["items"][0]
        attendees = event.get("attendees", [])
        for guest in attendees:
            if guest.get("self") or guest.get("email", "").lower() == self._address.lower():
                guest["responseStatus"] = ANSWERS[answer]
        await api(
            self._session,
            "PATCH",
            f"{self._gcal}/calendars/primary/events/{event['id']}",
            self._calendar_token,
            params={"sendUpdates": "all"},
            json={"attendees": attendees},
        )

    def idle(self, folder: Folder):
        raise NotImplementedError

    async def close(self) -> None:
        return None
