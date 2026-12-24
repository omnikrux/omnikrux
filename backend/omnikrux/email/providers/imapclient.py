"""A small asyncio IMAP client: tagged commands, literals, STARTTLS, IDLE.

Written here because the common async library cannot do STARTTLS, which accounts on port 143
need. It speaks only what the Email app uses."""

import asyncio
import re
import socket
import ssl
import time
from dataclasses import dataclass, field

from omnikrux import tlspin

TIMEOUT = 30.0
LITERAL_TIMEOUT = 120.0
IDLE_REFRESH = 25 * 60.0
# the OS probes a quiet connection after a minute, so one a router or the server dropped without
# a word is seen as closed within two minutes instead of hanging the next command
KEEPALIVE = {"TCP_KEEPIDLE": 60, "TCP_KEEPINTVL": 20, "TCP_KEEPCNT": 3}
_MARK = re.compile(r"\x00(\d+)\x00")


class ImapError(Exception):
    """`status` is NO, BAD or BYE; `text` is the server's words and is never shown to users."""

    def __init__(self, status: str, text: str = "") -> None:
        super().__init__(f"{status} {text}")
        self.status = status
        self.text = text


class AuthError(ImapError):
    """The server refused the login. `busy` is True when its answer says to come back later
    (Yahoo and others refuse logins this way when an account opens too many)."""

    def __init__(self, status: str, text: str = "") -> None:
        super().__init__(status, text)
        self.busy = bool(_BUSY.search(text))


_BUSY = re.compile(
    r"\[(UNAVAILABLE|LIMIT|INUSE|SERVERBUG)\]|try again|too many|later|busy|temporar", re.IGNORECASE
)
_CAPS = re.compile(r"\[CAPABILITY ([^\]]*)\]", re.IGNORECASE)


@dataclass
class Literal:
    data: bytes


@dataclass
class Resp:
    kind: str  # FETCH, LIST, SEARCH, EXISTS, EXPUNGE, OK, CAPABILITY ...
    num: int | None = None
    items: list = field(default_factory=list)
    text: str = ""


def quote(value: str) -> "str | Literal":
    if value.isascii() and not any(c in value for c in "\r\n\x00"):
        return '"' + value.replace("\\", "\\\\").replace('"', '\\"') + '"'
    return Literal(value.encode("utf-8"))


def parse(text: str, literals: list[bytes]) -> list:
    """Parenthesised lists, quoted strings, literals and atoms (with `[...]` sections) as
    nested Python lists; NIL is None."""
    pos = 0

    def sequence(closing: bool) -> list:
        nonlocal pos
        out: list = []
        while pos < len(text):
            char = text[pos]
            if char == " ":
                pos += 1
            elif char == ")":
                pos += 1
                if closing:
                    return out
            elif char == "(":
                pos += 1
                out.append(sequence(True))
            elif char == '"':
                pos += 1
                value = []
                while text[pos] != '"':
                    if text[pos] == "\\":
                        pos += 1
                    value.append(text[pos])
                    pos += 1
                pos += 1
                out.append("".join(value))
            elif char == "\x00":
                end = text.index("\x00", pos + 1)
                out.append(literals[int(text[pos + 1 : end])])
                pos = end + 1
            else:
                start = pos
                while pos < len(text) and text[pos] not in " ()":
                    if text[pos] == "[":
                        pos = text.index("]", pos)
                    pos += 1
                atom = text[start:pos]
                out.append(None if atom == "NIL" else atom)
        return out

    return sequence(False)


def _ranges(uids: list[int]) -> list[str]:
    """Sorted unique UIDs as IMAP pieces: runs become `low:high`."""
    out: list[str] = []
    ordered = sorted(set(uids))
    start = 0
    for i, uid in enumerate(ordered):
        if i + 1 == len(ordered) or ordered[i + 1] != uid + 1:
            low = ordered[start]
            out.append(str(low) if low == uid else f"{low}:{uid}")
            start = i + 1
    return out


def uid_set(uids: list[int]) -> str:
    return ",".join(_ranges(uids))


def uid_sets(uids: list[int], limit: int = 2000) -> list[str]:
    """`uid_set` split so that no piece is longer than `limit` characters (servers cap a
    command line; Dovecot's default is about 64 KB)."""
    out: list[str] = []
    current: list[str] = []
    size = 0
    for piece in _ranges(uids):
        if current and size + len(piece) + 1 > limit:
            out.append(",".join(current))
            current, size = [], 0
        current.append(piece)
        size += len(piece) + 1
    if current:
        out.append(",".join(current))
    return out


def keepalive(sock) -> None:
    if sock is None:
        return
    try:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
        for name, value in KEEPALIVE.items():
            if hasattr(socket, name):  # Linux has all three; other systems keep their defaults
                sock.setsockopt(socket.IPPROTO_TCP, getattr(socket, name), value)
    except OSError:
        pass


class ImapConnection:
    def __init__(
        self,
        host: str,
        port: int,
        security: str,
        pin: str | None = None,
        *,
        addresses: list[str] | None = None,  # where to connect, in turn; TLS checks `host`
    ) -> None:
        self._host, self._port, self._security, self._pin = host, port, security, pin
        self._addresses = addresses or [host]
        self._reader: asyncio.StreamReader | None = None
        self._writer: asyncio.StreamWriter | None = None
        self._n = 0
        self.caps: set[str] = set()
        self.lock = asyncio.Lock()
        self.selected: str | None = None  # the mailbox the last SELECT opened
        self.used = time.monotonic()

    async def open(self, username: str, password: str) -> None:
        context = tlspin.context(self._pin)
        tls = {"ssl": context, "server_hostname": self._host} if self._security == "tls" else {}
        for address in self._addresses:
            try:
                self._reader, self._writer = await asyncio.wait_for(
                    asyncio.open_connection(address, self._port, limit=2**22, **tls), TIMEOUT
                )
                break
            except (OSError, TimeoutError, ssl.SSLError):
                pass
        else:
            raise ImapError("BYE", "connect")
        keepalive(self._writer.get_extra_info("socket"))
        await self._read_greeting()
        if self._security == "starttls":
            await self.run("STARTTLS")
            if self._reader._buffer:  # sent in the clear: it must not be read as said over TLS
                raise ImapError("BYE", "starttls")
            await asyncio.wait_for(
                self._writer.start_tls(context, server_hostname=self._host), TIMEOUT
            )
        if self._pin and self._security != "none":
            try:  # a changed pinned certificate is refused before the password goes out
                tlspin.check(self._writer.get_extra_info("ssl_object"), self._pin)
            except tlspin.CertChanged:
                raise ImapError("BYE", "certificate") from None
        self.caps = set()
        try:
            await self.run("LOGIN", quote(username), quote(password))
        except ImapError as error:
            if error.status == "BYE":
                raise
            raise AuthError(error.status, error.text) from None
        if not self.caps:  # servers that put no [CAPABILITY] code on the login answer
            await self.run("CAPABILITY")

    async def _read_greeting(self) -> None:
        text, _ = await self._read_logical(TIMEOUT)
        if text.upper().startswith("* BYE"):  # a server that is busy says so before the login
            raise AuthError("BYE", text) if _BUSY.search(text) else ImapError("BYE", "greeting")
        if not text.startswith("* "):
            raise ImapError("BYE", "greeting")

    async def _read_logical(self, timeout: float) -> tuple[str, list[bytes]]:
        assert self._reader is not None
        text, literals = "", []
        while True:
            try:
                line = await asyncio.wait_for(self._reader.readline(), timeout)
            except (
                TimeoutError,
                ssl.SSLError,
                ConnectionError,
                asyncio.IncompleteReadError,
                ValueError,  # a line over the reader limit: the stream cannot be trusted any more
            ):
                raise ImapError("BYE", "read") from None
            if not line:
                raise ImapError("BYE", "closed")
            decoded = line.decode("latin-1")
            found = re.search(r"\{(\d+)\}\r\n$", decoded)
            if found:
                try:
                    data = await asyncio.wait_for(
                        self._reader.readexactly(int(found.group(1))), LITERAL_TIMEOUT
                    )
                except (TimeoutError, ConnectionError, asyncio.IncompleteReadError):
                    raise ImapError("BYE", "read") from None
                text += decoded[: found.start()] + f"\x00{len(literals)}\x00"
                literals.append(data)
                continue
            return text + decoded.rstrip("\r\n"), literals

    def _resp(self, text: str, literals: list[bytes]) -> Resp:
        body = text[2:]
        words = body.split(" ", 2)
        if words[0].isdigit() and len(words) > 1:
            kind = words[1].upper()
            num = int(words[0])
            rest = text[2 + len(words[0]) + 1 + len(words[1]) :]
            return Resp(kind, num, parse(rest, literals) if kind == "FETCH" else [], rest)
        kind = words[0].upper()
        rest = body[len(words[0]) :]
        if kind in ("OK", "NO", "BAD", "PREAUTH", "BYE"):
            return Resp(kind, None, [], rest.strip())
        return Resp(kind, None, parse(rest, literals), rest)

    async def _send(self, data: bytes) -> None:
        assert self._writer is not None
        try:
            self._writer.write(data)
            await asyncio.wait_for(self._writer.drain(), TIMEOUT)
        except (TimeoutError, ConnectionError, ssl.SSLError):
            raise ImapError("BYE", "write") from None

    async def _plus(self, timeout: float, early: list[Resp]) -> bool:
        """Reads up to the `+` that asks for more; ordinary untagged lines before it are kept."""
        while True:
            text, literals = await self._read_logical(timeout)
            if text.startswith("* "):
                early.append(self._resp(text, literals))
                continue
            return text.startswith("+")

    async def run(
        self, *parts: "str | Literal", timeout: float = TIMEOUT
    ) -> tuple[list[Resp], str]:
        """One command; returns its untagged answers and the tagged OK's text. NO and BAD raise."""
        self.used = time.monotonic()
        self._n += 1
        tag = f"A{self._n}"
        pending = tag + " "
        untagged: list[Resp] = []
        for part in parts:
            if isinstance(part, Literal):
                await self._send(f"{pending}{{{len(part.data)}}}\r\n".encode())
                if not await self._plus(timeout, untagged):
                    raise ImapError("NO", "literal refused")
                await self._send(part.data)
                pending = " "  # the next part is a new token, not a continuation of the literal
            else:
                pending += part + " "
        await self._send((pending.rstrip(" ") if pending else "").encode() + b"\r\n")
        while True:
            text, literals = await self._read_logical(timeout)
            if text.startswith(tag + " "):
                status, _, note = text[len(tag) + 1 :].partition(" ")
                if status.upper() != "OK":
                    raise ImapError(status.upper(), note)
                for item in untagged:
                    if item.kind == "CAPABILITY":
                        self.caps = {c.upper() for c in item.text.split()}
                # only a [CAPABILITY ...] code lists them: Yahoo ends with "OK CAPABILITY completed"
                found = _CAPS.match(note)
                if found:
                    self.caps = {c.upper() for c in found.group(1).split()}
                return untagged, note
            if text.startswith("* "):
                untagged.append(self._resp(text, literals))

    async def idle(self, timeout: float = IDLE_REFRESH) -> bool:
        """IDLE until something changes (True) or `timeout` passes (False)."""
        self._n += 1
        tag = f"A{self._n}"
        await self._send(f"{tag} IDLE\r\n".encode())
        if not await self._plus(TIMEOUT, []):
            raise ImapError("NO", "idle refused")
        changed = False
        try:
            while True:
                text, _ = await self._read_logical(timeout)
                if re.match(r"\* \d+ (EXISTS|EXPUNGE|FETCH)", text):
                    changed = True
                    break
        except ImapError:
            if self._writer is None or self._writer.is_closing():
                raise
        await self._send(b"DONE\r\n")
        while True:
            text, _ = await self._read_logical(TIMEOUT)
            if text.startswith(tag + " "):
                return changed
            if re.match(r"\* \d+ (EXISTS|EXPUNGE|FETCH)", text):
                changed = True  # some servers hold news until IDLE ends

    def gone(self) -> bool:
        """Whether the server closed the connection or said BYE while it sat unused: between
        commands a server sends nothing else. Seen without a round trip."""
        reader = self._reader
        # shortcut: reads StreamReader's buffer, the only way to see a BYE without reading it
        return reader is None or reader.at_eof() or bool(getattr(reader, "_buffer", b""))

    def abort(self) -> None:
        """Drops the connection at once, without waiting: safe while being cancelled."""
        if self._writer is not None:
            self._writer.close()
            self._writer = None

    async def close(self) -> None:
        if self._writer is None:
            return
        try:
            self._writer.close()
            await asyncio.wait_for(self._writer.wait_closed(), 2)
        except (OSError, TimeoutError, ssl.SSLError):
            pass
        self._writer = None
