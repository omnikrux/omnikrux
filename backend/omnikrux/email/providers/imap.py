"""IMAP accounts: headers by UID, flags, move, search and IDLE over `imapclient.ImapConnection`."""

import asyncio
import email
import email.policy
import logging
import math
import re
import time
from collections import defaultdict
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from email.message import EmailMessage
from email.utils import make_msgid, parsedate_to_datetime
from functools import partial
from typing import Literal as Lit

from omnikrux import blocked_hosts, tlspin
from omnikrux.email.providers import (
    HEADER_CHARS,
    MESSAGES,
    Changes,
    Endpoints,
    Folder,
    Found,
    Header,
    ProviderError,
    Query,
    address_of,
    addresses_of,
    recipient_count,
)
from omnikrux.email.providers.imapclient import (
    AuthError,
    ImapConnection,
    ImapError,
    Literal,
    quote,
    uid_set,
    uid_sets,
)

FIRST_SYNC = 500
BACKLOG = (
    500  # new mail read in one step; the rest follows in the next steps, the cursor saved each time
)
CHUNK = 100
ATTACHMENT_SCAN = 1000  # has:attachment looks at this many newest matches per folder
FIELDS = "FROM TO CC SUBJECT DATE MESSAGE-ID REFERENCES IN-REPLY-TO"
FETCH = f"(UID FLAGS INTERNALDATE BODYSTRUCTURE BODY.PEEK[HEADER.FIELDS ({FIELDS})])"
SPECIAL = {
    "\\sent": "sent",
    "\\drafts": "drafts",
    "\\trash": "trash",
    "\\archive": "archive",
    "\\all": "archive",
    "\\junk": "junk",
}
NAMES = {
    "sent": "sent",
    "sent items": "sent",
    "sent mail": "sent",
    "drafts": "drafts",
    "trash": "trash",
    "deleted": "trash",
    "deleted items": "trash",
    "archive": "archive",
    "archives": "archive",
    "junk": "junk",
    "spam": "junk",
    "snoozed": "snoozed",
}
WAITS = (30.0, 60.0, 120.0, 300.0)
TRUSTED_STRIKES = 3
CHECK_AFTER = 60.0  # a connection quiet this long gets a NOOP before it is used again
CHECK_TIMEOUT = 5.0  # a dead connection must not hold a click for the full command timeout
# Yahoo pushes nothing during IDLE (its EXISTS stops at 10000) and shows an open session new
# mail only on a new SELECT, so the watch idles in short cycles and SELECTs after each one
WATCH = 5.0
PUSH_WAIT = 300.0  # a server that pushed may still skip some news: look every 5 minutes
FLAG_WINDOW = 5000  # newest mails whose flags are compared on every pass
FLAG_FULL_EVERY = 20  # a pass in which all of a big folder is compared
SEARCH_BUDGET = 15.0  # seconds; the router waits 20, so the folder under way has 5 more
SEARCHED = ("inbox", "sent", "archive", "other")  # "other" is every folder the user made
BUSY_NAMES = {"yahoo": "Yahoo", "aol": "AOL"}
MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]

log = logging.getLogger(__name__)


def split_id(message_id: str) -> tuple[str, int]:
    folder, _, uid = message_id.rpartition("|")
    return folder, int(uid)


def pieces(uids: list[int], size: int = 200) -> list[list[int]]:
    """Short UID lists: one command line with every UID of a big folder is refused by servers."""
    return [uids[i : i + size] for i in range(0, len(uids), size)]


def by_folder(ids: list[str]) -> dict[str, list[int]]:
    out: dict[str, list[int]] = defaultdict(list)
    for message_id in ids:
        folder, uid = split_id(message_id)
        out[folder].append(uid)
    return out


def leaves(structure: list):
    """(type, subtype, disposition) of every non-multipart part of a BODYSTRUCTURE."""
    if structure and isinstance(structure[0], list):
        for part in structure:
            if isinstance(part, list):
                yield from leaves(part)
        return
    disposition = ""
    for item in structure[7:]:
        is_disposition = isinstance(item, list) and item and isinstance(item[0], str)
        if is_disposition and item[0].upper() in ("ATTACHMENT", "INLINE"):
            disposition = item[0].upper()
    yield str(structure[0]).lower(), str(structure[1]).lower(), disposition


def expand(spec: str) -> list[int]:
    out: list[int] = []
    for piece in spec.split(","):
        low, _, high = piece.partition(":")
        out.extend(range(int(low), int(high or low) + 1))
    return out


def decoded(value) -> str:
    try:
        return str(value) if value is not None else ""
    except Exception:  # noqa: BLE001  # an unknown charset in a header must not stop the sync
        return ""


def raw_header(message, name: str) -> str:
    return next((str(v) for k, v in message.raw_items() if k.lower() == name.lower()), "")


def header_text(message, name: str) -> str:
    """One header as text. Reading it parses it, and a stranger's header can make that raise."""
    raw = raw_header(message, name)
    if not raw:
        return ""
    try:
        return str(email.policy.default.header_fetch_parse(name, raw[:HEADER_CHARS]))
    except Exception:  # noqa: BLE001
        return ""


def first_id(text) -> str | None:
    found = re.search(r"<[^<>\s]+>", decoded(text))
    return found.group(0) if found else None


def moment(message, internal: str | None) -> datetime:
    # the header's date, else the server's; one that can't be converted to UTC is passed over
    for text in (header_text(message, "Date"), internal):
        try:
            when = parsedate_to_datetime(text)
            return (when.replace(tzinfo=UTC) if when.tzinfo is None else when).astimezone(UTC)
        except Exception:  # noqa: BLE001, S112  # a stranger's date: nothing to log
            continue
    return datetime.now(UTC)


def first_recipient(value: str) -> str:
    name, address = next(iter(addresses_of([value], strict=False)), ("", ""))
    return name or address


def header_from(folder: str, item: dict) -> Header:
    uid = int(item["UID"])
    raw = next((v for k, v in item.items() if k.startswith("BODY[HEADER")), b"") or b""
    # the old policy reads no header while it parses; `header_text` reads each one safely
    message = email.message_from_bytes(raw, policy=email.policy.compat32)
    name, address = address_of(header_text(message, "From"))
    flags = {f.lower() for f in (item.get("FLAGS") or [])}
    kinds = list(leaves(item["BODYSTRUCTURE"])) if item.get("BODYSTRUCTURE") else []
    invite = any(t == "text" and s == "calendar" for t, s, _ in kinds)
    attached = any(
        (d == "ATTACHMENT" or t == "application") and s != "calendar" for t, s, d in kinds
    )
    refs = first_id(header_text(message, "References")) or first_id(
        header_text(message, "In-Reply-To")
    )
    thread = refs or first_id(header_text(message, "Message-ID")) or f"uid-{uid}"
    to = header_text(message, "To")
    return Header(
        message_id=f"{folder}|{uid}",
        thread_id=thread,
        from_name=name or address,
        from_addr=address,
        to_count=recipient_count(raw_header(message, "To"), raw_header(message, "Cc")),
        subject=header_text(message, "Subject"),
        sent_at=moment(message, item.get("INTERNALDATE")),
        unread="\\seen" not in flags,
        flagged="\\flagged" in flags,
        has_attachment=attached,
        invite=invite,
        to_name=first_recipient(to),
        folder_id=folder,
    )


def fetch_items(responses) -> list[dict]:
    out = []
    for response in responses:
        if response.kind == "FETCH" and response.items:
            flat = response.items[0]
            out.append({str(k).upper(): v for k, v in zip(flat[::2], flat[1::2], strict=False)})
    return out


def server_name(host: str) -> str:
    return next((n for k, n in BUSY_NAMES.items() if k in host.lower()), "The mail server")


class LoginGate:
    """The logins of one account: one at a time, and none while a refusal's wait runs, so a
    server that refuses logins when an account opens too many (Yahoo does) is not hammered.

    Yahoo refuses such logins with the same words as a wrong password, so a refusal for a
    password that already worked counts as busy for a few tries before Email says to sign in
    again. `trusted` is that the password worked before."""

    def __init__(self, who: str = "The mail server", *, trusted: bool = False, clock=None):
        self.who, self.trusted = who, trusted
        self.clock = clock or time.monotonic
        self.lock = asyncio.Lock()
        self.until = 0.0
        self.strikes = 0
        self.denied = False

    def wait(self) -> int:
        return max(0, math.ceil(self.until - self.clock()))

    def message(self) -> str:
        n = self.wait()
        then = f"Retrying in {n} s." if n else "Retrying now."
        return f"{self.who} is limiting connections. {then}"

    def error(self) -> ProviderError:
        return (
            ProviderError("auth_failed")
            if self.denied
            else ProviderError("throttled", self.message())
        )

    def check(self) -> None:
        if self.wait():
            raise self.error()

    def passed(self) -> None:
        self.until, self.strikes, self.trusted, self.denied = 0.0, 0, True, False

    def refused(self, busy: bool) -> ProviderError:
        self.until = self.clock() + WAITS[min(self.strikes, len(WAITS) - 1)]
        self.strikes += 1
        self.denied = not busy and not (self.trusted and self.strikes <= TRUSTED_STRIKES)
        return self.error()


class ImapProvider:
    supports_delete_forever = True

    def __init__(self, creds: dict, endpoints: Endpoints, session) -> None:
        self._creds = creds
        self._conn: ImapConnection | None = None
        self._lock = asyncio.Lock()
        self._passes: dict[str, int] = {}  # flag passes per folder, for the bounded diff
        self._folders: list[Folder] | None = None
        self._delimiter = "/"
        # Sync shares one gate between the connections of an account
        self.gate = LoginGate(server_name(creds["imap"]["host"]))

    @property
    def supports_idle(self) -> bool:
        return self._conn is not None and "IDLE" in self._conn.caps

    async def _new(self) -> ImapConnection:
        setup = self._creds["imap"]
        try:  # checked again and pinned: the name may have moved since the hub checked it
            addresses = await blocked_hosts.pinned(setup["host"])
        except blocked_hosts.Blocked:
            raise ProviderError("rejected", blocked_hosts.REFUSED) from None
        except OSError:
            raise ImapError("BYE", "connect") from None
        gate = self.gate
        async with gate.lock:
            gate.check()
            conn = ImapConnection(
                setup["host"],
                int(setup["port"]),
                setup["security"],
                setup.get("fingerprint"),
                addresses=addresses,
            )
            try:
                await conn.open(self._creds["username"], self._creds["password"])
            except AuthError as error:
                await conn.close()
                raise gate.refused(error.busy) from None
            except BaseException:
                await conn.close()
                raise
            gate.passed()
        return conn

    async def _reset(self) -> None:
        conn, self._conn = self._conn, None
        if conn:
            await conn.close()

    @asynccontextmanager
    async def _locked(self):
        async with self._lock:
            if self._conn is not None and self._conn.gone():  # Yahoo closes quiet ones early
                await self._reset()
            if self._conn is not None and time.monotonic() - self._conn.used > CHECK_AFTER:
                try:  # a kept connection the server may have dropped while it sat unused
                    await self._conn.run("NOOP", timeout=CHECK_TIMEOUT)
                except ImapError:
                    await self._reset()
            try:
                if self._conn is None:
                    self._conn = await self._new()
                yield self._conn
            except ImapError as error:
                if error.status == "BYE":
                    await self._reset()
                    changed = (
                        error.text == "certificate"
                    )  # the pinned certificate is not the one presented
                    hint = blocked_hosts.loopback_hint(self._creds["imap"]["host"])
                    raise ProviderError(
                        "unreachable",
                        tlspin.CHANGED if changed else MESSAGES["unreachable"] + hint,
                    ) from None
                raise ProviderError("rejected") from None
            except ProviderError:
                raise
            except BaseException:  # cancelled mid command: its answer may still be unread
                conn, self._conn = self._conn, None
                if conn is not None:
                    conn.abort()
                raise

    async def _select(self, conn: ImapConnection, name: str) -> tuple[int, int]:
        conn.selected = None
        answers, _ = await conn.run("SELECT", quote(name))
        conn.selected = name
        text = " ".join(a.text for a in answers if a.kind == "OK")
        validity = re.search(r"UIDVALIDITY (\d+)", text)
        uidnext = re.search(r"UIDNEXT (\d+)", text)
        if not (validity and uidnext):
            raise ProviderError("rejected")
        return int(validity.group(1)), int(uidnext.group(1))

    async def _enter(self, conn: ImapConnection, name: str) -> None:
        """Selects the mailbox unless the connection already has it open (UID commands need no
        fresh counts, and each SELECT costs a round trip)."""
        if conn.selected != name:
            await self._select(conn, name)

    async def _search(self, conn: ImapConnection, *criteria) -> list[int]:
        answers, _ = await conn.run("UID", "SEARCH", *criteria)
        return sorted(int(n) for a in answers if a.kind == "SEARCH" for n in a.items)

    async def _headers(self, conn: ImapConnection, folder: str, uids: list[int]) -> list[Header]:
        out: list[Header] = []
        for start in range(0, len(uids), CHUNK):
            answers, _ = await conn.run("UID", "FETCH", uid_set(uids[start : start + CHUNK]), FETCH)
            rows = [item for item in fetch_items(answers) if "UID" in item]
            # reading a hostile header is slow: other requests go on meanwhile
            out.extend(await asyncio.to_thread(list, map(partial(header_from, folder), rows)))
        return out

    async def folders(self) -> list[Folder]:
        async with self._locked() as conn:
            answers, _ = await conn.run("LIST", '""', '"*"')
        out = []
        for answer in answers:
            if answer.kind != "LIST" or len(answer.items) < 3:
                continue
            attrs, delimiter, raw_name = answer.items[:3]
            attrs = {str(a).lower() for a in attrs or []}
            if attrs & {"\\noselect", "\\nonexistent"}:
                continue
            name = raw_name.decode() if isinstance(raw_name, bytes) else str(raw_name)
            # shortcut: names stay as the server sends them (modified UTF-7), decode when needed
            self._delimiter = str(delimiter) if delimiter else self._delimiter
            parent, _, leaf = name.rpartition(delimiter) if delimiter else ("", "", name)
            role = next((SPECIAL[a] for a in attrs if a in SPECIAL), None)
            if name.upper() == "INBOX":
                role = "inbox"
            role = role or NAMES.get(leaf.lower(), "other")
            out.append(Folder(name, leaf, role, parent or None))
        self._folders = out
        return out

    async def _role(self, role: str) -> Folder:
        found = next((f for f in self._folders or await self.folders() if f.role == role), None)
        if found is None:
            raise ProviderError("rejected", f"This account has no {role} folder.")
        return found

    async def changes(
        self,
        folder: Folder,
        cursor: str | None,
        known: dict[str, tuple[bool, bool]] | None = None,
    ) -> Changes:
        async with self._locked() as conn:
            validity, uidnext = await self._select(conn, folder.folder_id)
            now = f"{validity}:{uidnext}"
            if cursor is None or int(cursor.split(":")[0]) != validity:
                uids = (await self._search(conn, "ALL"))[-FIRST_SYNC:]
                headers = await self._headers(conn, folder.folder_id, uids)
                return Changes(headers, [], now, reset=cursor is not None)
            old_next = int(cursor.split(":")[1])
            fresh = [u for u in await self._search(conn, "UID", f"{old_next}:*") if u >= old_next]
            more = len(fresh) > BACKLOG
            if more:
                fresh = fresh[:BACKLOG]
                now = f"{validity}:{fresh[-1] + 1}"
            upserts = await self._headers(conn, folder.folder_id, fresh)
            removed: list[str] = []
            if known:
                ids = {split_id(m)[1]: m for m in known}
                passes = self._passes[folder.folder_id] = self._passes.get(folder.folder_id, 0) + 1
                if len(ids) > FLAG_WINDOW and passes % FLAG_FULL_EVERY:
                    # shortcut: older mail is checked every 20th pass, upgrade to CONDSTORE
                    ids = {u: ids[u] for u in sorted(ids)[-FLAG_WINDOW:]}
                    known = {m: known[m] for m in ids.values()}
                seen: dict[int, tuple[bool, bool]] = {}
                for piece in uid_sets(list(ids)):  # short commands: servers cap the line
                    answers, _ = await conn.run("UID", "FETCH", piece, "(UID FLAGS)")
                    for item in fetch_items(answers):
                        flags = {f.lower() for f in item.get("FLAGS") or []}
                        seen[int(item["UID"])] = ("\\seen" not in flags, "\\flagged" in flags)
                removed = [m for u, m in ids.items() if u not in seen]
                changed = [u for u, state in seen.items() if known[ids[u]] != state]
                upserts += await self._headers(conn, folder.folder_id, changed)
            return Changes(upserts, removed, now, more=more)

    async def older(self, folder: Folder, before: datetime, limit: int = 200) -> list[Header]:
        # BEFORE compares the day only: ask up to the end of the cutoff's day, then cut exactly
        end = before + timedelta(days=1)
        day = f"{end.day}-{MONTHS[end.month - 1]}-{end.year}"
        found: list[Header] = []
        async with self._locked() as conn:
            await self._select(conn, folder.folder_id)
            uids = await self._search(conn, "BEFORE", day)
            # newest first in chunks: mail later the same day must not crowd out the older ones
            for _ in range(10):
                if not uids or len(found) >= limit:
                    break
                chunk, uids = uids[-limit:], uids[:-limit]
                headers = await self._headers(conn, folder.folder_id, chunk)
                found += [h for h in headers if h.sent_at < before]
        return sorted(found, key=lambda h: h.sent_at)

    async def raw(self, message_id: str) -> bytes:
        folder, uid = split_id(message_id)
        async with self._locked() as conn:
            await self._enter(conn, folder)
            answers, _ = await conn.run("UID", "FETCH", str(uid), "(BODY.PEEK[])")
        for item in fetch_items(answers):
            if str(item.get("UID", "")) != str(uid):  # a leftover answer for another message
                continue
            body = next((v for k, v in item.items() if k.startswith("BODY[")), None)
            if isinstance(body, bytes):
                return body
        raise ProviderError("not_found")

    async def search(self, query: Query, limit: int = 100) -> list[Header]:
        criteria: list = []
        for word, value in (
            ("FROM", query.from_),
            ("TO", query.to),
            ("SUBJECT", query.subject),
            ("TEXT", query.text),
        ):
            if value:
                criteria += [word, quote(value)]
        if query.flagged:
            criteria.append("FLAGGED")
        if any(isinstance(c, Literal) for c in criteria):
            criteria = ["CHARSET", "UTF-8", *criteria]
        found = Found()
        deadline = time.monotonic() + SEARCH_BUDGET
        # Flagged keeps every folder's flags in the cache; a text search looks where mail usually is
        scope = [
            f
            for f in await self.folders()
            if (f.role not in ("trash", "junk") if query.flagged else f.role in SEARCHED)
        ]
        scope.sort(key=lambda f: f.role not in ("inbox", "sent", "archive"))  # stable: these first
        for folder in scope:  # one folder per lock, so a pass is never held for the whole scan
            if time.monotonic() > deadline:
                found.complete = False
                break
            async with self._locked() as conn:
                await self._select(conn, folder.folder_id)
                uids = await self._search(conn, *(criteria or ["ALL"]))
                if not query.has_attachment:
                    found += await self._headers(conn, folder.folder_id, uids[-limit:])
                    continue
                # no server criterion for attachments: read the newest first, chunk by chunk
                uids, hits = uids[-ATTACHMENT_SCAN:], 0
                while uids and hits < limit:
                    chunk, uids = uids[-CHUNK:], uids[:-CHUNK]
                    more = [
                        h
                        for h in await self._headers(conn, folder.folder_id, chunk)
                        if h.has_attachment
                    ]
                    found.extend(more)
                    hits += len(more)
        hits = Found(sorted(found, key=lambda h: h.sent_at, reverse=True)[:limit])
        hits.complete = found.complete
        return hits

    async def set_flags(
        self, ids: list[str], *, unread: bool | None = None, flagged: bool | None = None
    ) -> None:
        changes = []
        if unread is not None:
            changes.append(("\\Seen", not unread))
        if flagged is not None:
            changes.append(("\\Flagged", flagged))
        async with self._locked() as conn:
            for folder, uids in by_folder(ids).items():
                await self._enter(conn, folder)
                for part in pieces(uids):
                    for flag, on in changes:
                        sign = "+" if on else "-"
                        await conn.run(
                            "UID", "STORE", uid_set(part), f"{sign}FLAGS.SILENT", f"({flag})"
                        )

    async def _expunge(self, conn: ImapConnection, uids: list[int]) -> None:
        if "UIDPLUS" in conn.caps:
            await conn.run("UID", "EXPUNGE", uid_set(uids))
        else:
            # shortcut: also removes messages another client marked deleted, upgrade on request
            await conn.run("EXPUNGE")

    async def move(self, ids: list[str], to: Folder) -> list[str]:
        done: list[str] = []
        try:
            return await self._move(ids, to, done)
        except Exception as error:
            error.moved = done  # type: ignore[attr-defined]  # what moved before it failed
            raise

    async def _move(self, ids: list[str], to: Folder, done: list[str]) -> list[str]:
        new: dict[tuple[str, int], int] = {}
        async with self._locked() as conn:
            if "MOVE" not in conn.caps and "UIDPLUS" not in conn.caps:
                raise ProviderError("rejected", "This server cannot move messages safely.")
            for folder, all_uids in by_folder(ids).items():
                await self._enter(conn, folder)
                target = quote(to.folder_id)
                for uids in pieces(all_uids):
                    # without UIDPLUS no COPYUID comes back: remember the Message-IDs to find the
                    # mail in the target afterwards
                    wanted = await self._message_ids(conn, uids)
                    if "MOVE" in conn.caps:
                        answers, note = await conn.run("UID", "MOVE", uid_set(uids), target)
                        text = note + " ".join(a.text for a in answers)
                    else:
                        _, text = await conn.run("UID", "COPY", uid_set(uids), target)
                        await conn.run(
                            "UID", "STORE", uid_set(uids), "+FLAGS.SILENT", "(\\Deleted)"
                        )
                        await self._expunge(conn, uids)
                    done += [f"{folder}|{u}" for u in uids]
                    found = re.search(r"COPYUID \d+ ([\d:,]+) ([\d:,]+)", text)
                    if found:
                        new.update(
                            {
                                (folder, s): d
                                for s, d in zip(
                                    expand(found.group(1)), expand(found.group(2)), strict=False
                                )
                            }
                        )
                    for uid, message_id in wanted.items():
                        if (folder, uid) not in new:
                            await self._select(conn, to.folder_id)
                            there = await self._search(
                                conn, "HEADER", "Message-ID", quote(message_id)
                            )
                            if there:
                                new[(folder, uid)] = there[-1]
                            await self._enter(conn, folder)
        moved = [f"{to.folder_id}|{new[(f, u)]}" for f, u in map(split_id, ids) if (f, u) in new]
        if ids and not moved:  # without COPYUID the new place is unknown and jobs could not find it
            raise ProviderError("rejected", "This server did not say where the mail went.")
        return moved

    async def _message_ids(self, conn: ImapConnection, uids: list[int]) -> dict[int, str]:
        out: dict[int, str] = {}
        for piece in uid_sets(uids):
            answers, _ = await conn.run(
                "UID", "FETCH", piece, "(UID BODY.PEEK[HEADER.FIELDS (MESSAGE-ID)])"
            )
            for item in fetch_items(answers):
                raw = next((v for k, v in item.items() if k.startswith("BODY[HEADER")), b"")
                found = first_id(email.message_from_bytes(raw or b"")["Message-ID"])
                if found and "UID" in item:
                    out[int(item["UID"])] = found
        return out

    async def delete_forever(self, ids: list[str]) -> None:
        async with self._locked() as conn:
            for folder, uids in by_folder(ids).items():
                await self._enter(conn, folder)
                for part in pieces(uids):
                    await conn.run("UID", "STORE", uid_set(part), "+FLAGS.SILENT", "(\\Deleted)")
                    await self._expunge(conn, part)

    def _valid_name(self, name: str) -> None:
        # shortcut: ASCII names only (no modified UTF-7 encoder), upgrade when asked
        if not re.fullmatch(r"[ -~]+", name) or self._delimiter in name or "&" in name:
            raise ProviderError(
                "rejected", "That folder name uses characters this server cannot hold."
            )

    async def create_folder(self, name: str) -> Folder:
        await self.folders()
        self._valid_name(name)
        async with self._locked() as conn:
            await conn.run("CREATE", quote(name))
        return Folder(name, name, "other")

    async def rename_folder(self, folder: Folder, name: str) -> Folder:
        await self.folders()
        self._valid_name(name)
        async with self._locked() as conn:
            await conn.run("RENAME", quote(folder.folder_id), quote(name))
        return Folder(name, name, folder.role)

    async def delete_folder(self, folder: Folder, trash: Folder | None) -> None:
        """Every message goes to `trash` first; the folder is removed only when that worked."""
        async with self._locked() as conn:
            await self._enter(conn, folder.folder_id)
            uids = await self._search(conn, "ALL")
        if uids:
            if trash is None:
                raise ProviderError("rejected", "This account has no Trash folder.")
            await self.move([f"{folder.folder_id}|{u}" for u in uids], trash)
        async with self._locked() as conn:
            await self._enter(conn, "INBOX")  # a server may refuse to delete the open folder
            await conn.run("DELETE", quote(folder.folder_id))

    async def ensure_folder(self, role: Lit["snoozed"]) -> Folder:
        found = next((f for f in await self.folders() if f.role == role), None)
        if found:
            return found
        async with self._locked() as conn:
            await conn.run("CREATE", quote("Snoozed"))
        return Folder("Snoozed", "Snoozed", "snoozed")

    async def _append(self, folder: Folder, flags: str, message: EmailMessage) -> int:
        """Files a message in `folder` and returns its UID."""
        if not message["Message-ID"]:
            message["Message-ID"] = make_msgid()
        data = message.as_bytes(policy=email.policy.SMTP)
        async with self._locked() as conn:
            _, note = await conn.run("APPEND", quote(folder.folder_id), flags, Literal(data))
            found = re.search(r"APPENDUID \d+ (\d+)", note)
            if found:
                return int(found.group(1))
            await self._select(conn, folder.folder_id)
            wanted = quote(message["Message-ID"])
            matches = await self._search(conn, "HEADER", "Message-ID", wanted)
            if not matches:
                raise ProviderError("rejected")
            return matches[-1]

    async def save_draft(self, message: EmailMessage, replace_id: str | None) -> str:
        drafts = await self._role("drafts")
        if replace_id:
            await self._own_draft(replace_id)  # never delete another mail through a draft save
        uid = await self._append(drafts, "(\\Draft \\Seen)", message)
        if replace_id:
            try:
                await self.delete_forever([replace_id])
            except ProviderError:
                log.warning("the old copy of a draft could not be removed")  # the new one is saved
        return f"{drafts.folder_id}|{uid}"

    async def save_sent(self, message: EmailMessage) -> tuple[str, Header | None]:
        """Files the copy of a mail sent over SMTP, which an IMAP server does not do itself.
        Returns the Sent folder and the copy's header, so it shows without waiting for a sync."""
        sent = await self._role("sent")
        uid = await self._append(sent, "(\\Seen)", message)
        async with self._locked() as conn:
            await self._select(
                conn, sent.folder_id
            )  # Yahoo shows an open folder's new mail only then
            found = await self._headers(conn, sent.folder_id, [uid])
        return sent.folder_id, found[0] if found else None

    async def _own_draft(self, draft_id: str) -> None:
        # a draft id is only ever a message in the Drafts folder, never any other mail
        if split_id(draft_id)[0] != (await self._role("drafts")).folder_id:
            raise ProviderError("not_found", "That draft does not exist.")

    async def draft(self, draft_id: str) -> bytes:
        await self._own_draft(draft_id)
        return await self.raw(draft_id)

    async def delete_draft(self, draft_id: str) -> None:
        await self._own_draft(draft_id)
        await self.delete_forever([draft_id])

    async def rsvp(self, message_id: str, uid: str, answer: Lit["accept", "tentative", "decline"]):
        raise ProviderError("rejected", "Answering invites is not available for this account.")

    async def idle(self, folder: Folder) -> AsyncIterator[None]:
        try:
            conn = await self._new()
        except ImapError:
            raise ProviderError("unreachable") from None
        try:
            last = await self._select(conn, folder.folder_id)
            pushed = False  # IDLE_REFRESH only once the server has pushed
            wait = WATCH  # grows to a minute while quiet; a missed push starts again at 5 s
            while True:
                changed = False
                if "IDLE" in conn.caps:
                    changed = await conn.idle(wait)
                else:
                    await asyncio.sleep(WATCH)
                now = await self._select(conn, folder.folder_id)  # a new UIDNEXT is new mail
                if changed:
                    pushed, wait = True, PUSH_WAIT
                elif now != last:  # found only by looking: this server does not push
                    pushed, wait = False, WATCH
                elif not pushed:
                    wait = min(wait * 2, 60.0)
                if changed or now != last:
                    last = now
                    yield
        except ImapError:
            raise ProviderError("unreachable") from None
        finally:
            await conn.close()

    async def close(self) -> None:
        async with self._lock:
            await self._reset()
