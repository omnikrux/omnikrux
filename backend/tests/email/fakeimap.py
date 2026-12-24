"""A small IMAP server on loopback: enough of the protocol for the Email app's adapter."""

import asyncio
import email
import email.policy
import re
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from email.message import EmailMessage
from email.utils import format_datetime


@dataclass
class Box:
    validity: int = 1
    next_uid: int = 1
    attrs: tuple = ()
    msgs: dict = field(default_factory=dict)  # uid -> [raw bytes, set(flags)]


def mail(subject="Hello", sender="Ana <ana@example.com>", msgid=None, refs=None, **extra) -> bytes:
    message = EmailMessage()
    message["From"], message["To"], message["Subject"] = (
        sender,
        "ops@northwind.example.com",
        subject,
    )
    message["Date"] = format_datetime(extra.pop("when", datetime(2026, 12, 2, 10, 0, tzinfo=UTC)))
    if msgid:
        message["Message-ID"] = msgid
    if refs:
        message["References"] = refs
    message.set_content(extra.pop("body", "Body text"))
    if extra.pop("invite", False):
        message.add_attachment(
            "BEGIN:VCALENDAR\r\nEND:VCALENDAR\r\n", subtype="calendar", params={"method": "REQUEST"}
        )
    if extra.pop("attach", False):
        message.add_attachment(b"zip", maintype="application", subtype="zip", filename="a.zip")
    return message.as_bytes()


def structure(message) -> str:
    if message.is_multipart():
        inner = "".join(structure(p) for p in message.iter_parts())
        return f'({inner} "{message.get_content_subtype().upper()}")'
    disposition = message.get_content_disposition()
    disp = f'("{disposition.upper()}" NIL)' if disposition else "NIL"
    kind, sub = message.get_content_maintype().upper(), message.get_content_subtype().upper()
    return f'("{kind}" "{sub}" NIL NIL NIL "7BIT" 10 1 NIL {disp} NIL)'


def uids_of(spec: str, box: Box) -> list[int]:
    top = max(box.msgs, default=0)
    out = []
    for piece in spec.split(","):
        low, _, high = piece.partition(":")
        lo = top if low == "*" else int(low)
        hi = top if high == "*" else int(high or low)
        out += [u for u in sorted(box.msgs) if min(lo, hi) <= u <= max(lo, hi)]
    return sorted(set(out))


def tokens(line: str) -> list[str]:
    out, pos = [], 0
    while pos < len(line):
        char = line[pos]
        if char == " ":
            pos += 1
        elif char == '"':
            end = pos + 1
            value = ""
            while line[end] != '"':
                if line[end] == "\\":
                    end += 1
                value += line[end]
                end += 1
            out.append(value)
            pos = end + 1
        elif char == "(":
            depth, end = 0, pos
            while True:
                depth += (line[end] == "(") - (line[end] == ")")
                end += 1
                if depth == 0:
                    break
            out.append(line[pos:end])
            pos = end
        else:
            end = pos
            while end < len(line) and line[end] != " ":
                if line[end] == "[":
                    end = line.index("]", end)
                end += 1
            out.append(line[pos:end])
            pos = end
    return out


class FakeImap:
    def __init__(self) -> None:
        self.boxes = {
            "INBOX": Box(),
            "Sent": Box(attrs=("\\Sent",)),
            "Drafts": Box(attrs=("\\Drafts",)),
        }
        self.caps = {"IMAP4rev1", "UIDPLUS", "IDLE", "MOVE"}
        self.hang = False
        self.chatty = False  # an untagged line comes before every `+`, as on a busy mailbox
        self.max_line: int | None = None  # a longer command is answered BAD, like Dovecot
        self.copyuid = True  # False: COPY and MOVE do not say where the mail went
        self.stall: str | None = (
            None  # a command answered only after a pause, as a slow server does
        )
        # Yahoo's habits: tagged answers read "OK <COMMAND> completed", and a busy account has
        # its logins refused with the same words as a wrong password
        self.yahoo = False
        self.refuse = 0  # how many of the next good logins are refused
        self.quiet = False  # Yahoo: nothing is pushed during IDLE, a new SELECT shows new mail
        self.logins = 0
        self.commands: list[str] = []
        self._writers: list = []
        self.port = 0
        self._idlers: list[tuple[str, asyncio.Queue]] = []
        self._server = None

    def add(self, folder="INBOX", raw=None, flags=()) -> int:
        box = self.boxes[folder]
        uid = box.next_uid
        box.next_uid += 1
        box.msgs[uid] = [raw or mail(), set(flags)]
        for name, queue in self._idlers:
            if name == folder and not self.quiet:
                queue.put_nowait(f"* {len(box.msgs)} EXISTS")
        return uid

    def drop_all(self) -> None:
        """Closes every open connection, as a server does with ones it thinks are idle."""
        for writer in self._writers:
            writer.close()

    def restart_validity(self, folder: str) -> None:
        box = self.boxes[folder]
        box.validity += 1
        box.msgs.clear()
        box.next_uid = 1

    @asynccontextmanager
    async def serving(self):
        self._server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = self._server.sockets[0].getsockname()[1]
        try:
            yield self
        finally:
            self._server.close()
            await self._server.wait_closed()

    def creds(self) -> dict:
        return {
            "kind": "password",
            "provider": "imap",
            "address": "ops@northwind.example.com",
            "username": "ops",
            "password": "pw",
            "imap": {"host": "127.0.0.1", "port": self.port, "security": "none"},
        }

    async def _read(self, reader, writer) -> tuple[str, str, list]:
        line = (await reader.readline()).decode().rstrip("\r\n")
        literals = []
        while found := re.search(r"\{(\d+)\}$", line):
            writer.write((b"* 5 EXISTS\r\n" if self.chatty else b"") + b"+ go\r\n")
            literals.append(await reader.readexactly(int(found.group(1))))
            line = (
                line[: found.start()] + '"\x00"' + (await reader.readline()).decode().rstrip("\r\n")
            )
        tag, _, rest = line.partition(" ")
        return tag, rest, literals

    async def _client(self, reader, writer) -> None:
        if self.hang:
            await reader.read()  # accept and never answer, until the client gives up
            writer.close()
            return
        writer.write(b"* OK ready\r\n")
        self._writers.append(writer)
        selected = None
        try:
            while True:
                tag, rest, literals = await self._read(reader, writer)
                if not rest:
                    break
                if self.max_line and len(rest) > self.max_line:
                    writer.write(f"{tag} BAD Too long argument\r\n".encode())
                    continue
                words = tokens(rest)
                command = words[0].upper()
                self.commands.append(command if command != "UID" else f"UID {words[1].upper()}")
                if self.stall == self.commands[-1]:
                    await asyncio.sleep(0.5)
                out: list[str] = []
                done = f"OK {command} completed" if self.yahoo else "OK done"
                if command == "CAPABILITY":
                    out.append("* CAPABILITY " + " ".join(sorted(self.caps)))
                elif command == "LOGIN":
                    self.logins += 1
                    if words[1:3] != ["ops", "pw"] or self.refuse:
                        self.refuse = max(0, self.refuse - 1)
                        done = "NO [AUTHENTICATIONFAILED] LOGIN Invalid credentials"
                elif command == "LIST":
                    for name, box in self.boxes.items():
                        attrs = " ".join(box.attrs)
                        out.append(f'* LIST ({attrs}) "/" "{name}"')
                elif command == "SELECT":
                    selected = words[1]
                    box = self.boxes[selected]
                    out += [
                        f"* {len(box.msgs)} EXISTS",
                        f"* OK [UIDVALIDITY {box.validity}] ok",
                        f"* OK [UIDNEXT {box.next_uid}] ok",
                    ]
                elif command == "CREATE":
                    self.boxes[words[1]] = Box()
                elif command == "RENAME":
                    self.boxes[words[2]] = self.boxes.pop(words[1])
                elif command == "DELETE":
                    del self.boxes[words[1]]
                elif command == "APPEND":
                    box = self.boxes[words[1]]
                    uid = self.add(words[1], literals[0], flags=("\\Seen", "\\Draft"))
                    done = f"OK [APPENDUID {box.validity} {uid}] done"
                elif command == "UID":
                    out, done = self._uid(words[1:], self.boxes.get(selected), selected)
                elif command == "EXPUNGE":
                    box = self.boxes[selected]
                    box.msgs = {u: m for u, m in box.msgs.items() if "\\Deleted" not in m[1]}
                elif command == "IDLE":
                    writer.write(b"+ idling\r\n")
                    queue: asyncio.Queue = asyncio.Queue()
                    self._idlers.append((selected, queue))
                    waiting = asyncio.create_task(reader.readline())
                    while not waiting.done():
                        pushed = asyncio.create_task(queue.get())
                        await asyncio.wait({waiting, pushed}, return_when=asyncio.FIRST_COMPLETED)
                        if pushed.done():
                            writer.write(pushed.result().encode() + b"\r\n")
                            await writer.drain()
                        else:
                            pushed.cancel()
                    self._idlers.remove((selected, queue))
                elif command == "LOGOUT":
                    writer.write(f"* BYE\r\n{tag} OK bye\r\n".encode())
                    break
                for item in out:
                    writer.write(item.encode("latin-1") if isinstance(item, str) else item)
                    writer.write(b"\r\n")
                writer.write(f"{tag} {done}\r\n".encode())
                await writer.drain()
        except (ConnectionError, asyncio.IncompleteReadError, OSError):
            pass
        finally:
            self._writers.remove(writer)
            writer.close()

    def _uid(self, words, box, selected):
        verb = words[0].upper()
        out: list = []
        done = "OK done"
        if verb == "SEARCH":
            uids = self._match(words[1:], box)
            out.append("* SEARCH " + " ".join(map(str, uids)))
        elif verb == "FETCH":
            for uid in uids_of(words[1], box):
                raw, flags = box.msgs[uid]
                seq = sorted(box.msgs).index(uid) + 1
                parts = [f"UID {uid}", "FLAGS (" + " ".join(sorted(flags)) + ")"]
                spec = words[2]
                if "INTERNALDATE" in spec:
                    parts.append('INTERNALDATE "02-Dec-2026 10:00:00 +0000"')
                if "BODYSTRUCTURE" in spec:
                    parts.append(
                        "BODYSTRUCTURE "
                        + structure(email.message_from_bytes(raw, policy=email.policy.default))
                    )
                text = " ".join(parts)
                if "HEADER.FIELDS" in spec:
                    head = raw.split(b"\r\n\r\n", 1)[0] + b"\r\n\r\n"
                    out.append(
                        f"* {seq} FETCH ({text} BODY[HEADER.FIELDS (FROM TO)] {{{len(head)}}}\r\n".encode(
                            "latin-1"
                        )
                        + head
                        + b")"
                    )
                elif "BODY.PEEK[]" in spec:
                    out.append(
                        f"* {seq} FETCH ({text} BODY[] {{{len(raw)}}}\r\n".encode() + raw + b")"
                    )
                else:
                    out.append(f"* {seq} FETCH ({text})")
        elif verb == "STORE":
            sign, flag = words[2][0], words[3].strip("()")
            for uid in uids_of(words[1], box):
                (box.msgs[uid][1].add if sign == "+" else box.msgs[uid][1].discard)(flag)
        elif verb in ("COPY", "MOVE"):
            target = self.boxes[words[2]]
            uids = uids_of(words[1], box)
            new = []
            for uid in uids:
                raw, flags = box.msgs[uid]
                new.append(self.add(words[2], raw, flags))
            if verb == "MOVE":
                for uid in uids:
                    del box.msgs[uid]
            note = (
                f"[COPYUID {target.validity} {','.join(map(str, uids))} {','.join(map(str, new))}]"
            )
            note = note if self.copyuid else ""
            if verb == "MOVE":
                out.append(f"* OK {note} moved")
            else:
                done = f"OK {note} copied"
        elif verb == "EXPUNGE":
            for uid in uids_of(words[1], box):
                if "\\Deleted" in box.msgs[uid][1]:
                    del box.msgs[uid]
        return out, done

    def _match(self, words, box) -> list[int]:
        words = [w for w in words if w != "\x00"]
        uids = sorted(box.msgs)
        i = 0
        while i < len(words):
            word = words[i].upper()
            if word == "CHARSET":
                i += 2
            elif word == "ALL":
                i += 1
            elif word == "UID":
                uids = [u for u in uids if u in uids_of(words[i + 1], box)]
                i += 2
            elif word == "FLAGGED":
                uids = [u for u in uids if "\\Flagged" in box.msgs[u][1]]
                i += 1
            elif word == "BEFORE":
                day = datetime.strptime(words[i + 1], "%d-%b-%Y").replace(tzinfo=UTC)
                uids = [u for u in uids if self._date(box, u) < day]
                i += 2
            elif word == "HEADER":
                uids = [u for u in uids if words[i + 2].encode() in box.msgs[u][0]]
                i += 3
            else:
                needle = words[i + 1].lower()
                field_ = {"FROM": "from", "TO": "to", "SUBJECT": "subject"}.get(word)
                uids = [u for u in uids if self._has(box, u, field_, needle)]
                i += 2
        return uids

    def _date(self, box, uid):
        return email.message_from_bytes(box.msgs[uid][0], policy=email.policy.default)[
            "Date"
        ].datetime

    def _has(self, box, uid, field_, needle) -> bool:
        message = email.message_from_bytes(box.msgs[uid][0], policy=email.policy.default)
        if field_:
            return needle in str(message[field_]).lower()
        return needle in box.msgs[uid][0].decode("utf-8", "replace").lower()
