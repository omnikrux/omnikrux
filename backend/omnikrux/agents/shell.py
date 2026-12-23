"""The agents app's side of the shell server (`server.py`, in the `agents-shell` container): one
JSON line asked, one answered; `attach` keeps the line open as a terminal."""

import asyncio
import base64
import contextlib
import json

from omnikrux.exec.session import STATUS, STDOUT

CONNECT_SECONDS = 5
ANSWER_SECONDS = 60  # a wipe of a big home, or the first version check
LINE_LIMIT = 1024 * 1024


class ShellUnreachable(Exception):
    pass


class ShellRefused(Exception):
    """The shell server said no; `str()` is its code (`too_many`, `not_installed`, ...)."""


def _status(code: object) -> bytes:
    """The exit as the pod terminal's status channel says it, for `exit_from_status`."""
    if code == 0:
        return b'{"status":"Success"}'
    if type(code) is not int:
        return b'{"status":"Failure","message":"The program was stopped."}'
    cause = {"reason": "ExitCode", "message": str(code)}
    return json.dumps({"status": "Failure", "details": {"causes": [cause]}}).encode()


class Shell:
    def __init__(self, host: str, port: int) -> None:
        self.host = host
        self.port = port

    async def _open(self, ask: dict) -> tuple[asyncio.StreamReader, asyncio.StreamWriter, dict]:
        try:
            async with asyncio.timeout(CONNECT_SECONDS):
                reader, writer = await asyncio.open_connection(
                    self.host, self.port, limit=LINE_LIMIT
                )
            writer.write(json.dumps(ask).encode() + b"\n")
            async with asyncio.timeout(ANSWER_SECONDS):
                await writer.drain()
                line = await reader.readline()
            answer = json.loads(line)
        except (OSError, TimeoutError, ValueError) as exc:
            raise ShellUnreachable(type(exc).__name__) from None
        if not isinstance(answer, dict):
            writer.close()
            raise ShellUnreachable("bad answer")
        if "error" in answer:
            writer.close()
            raise ShellRefused(str(answer["error"]))
        return reader, writer, answer

    async def call(self, op: str, **fields: object) -> dict:
        _, writer, answer = await self._open({"op": op, **fields})
        writer.close()
        return answer

    async def attach(self, session_id: str) -> "ShellChannel":
        reader, writer, _ = await self._open({"op": "attach", "id": session_id})
        return ShellChannel(reader, writer)


class ShellChannel:
    """An `ExecChannel` on one session. `close` only lets go of it: the session runs on."""

    def __init__(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self._reader = reader
        self._writer = writer
        self._ended = False

    async def _send(self, message: dict) -> None:
        if self._writer.is_closing():
            return  # `read` reports the end
        with contextlib.suppress(ConnectionError):
            self._writer.write(json.dumps(message).encode() + b"\n")
            await self._writer.drain()

    async def send_stdin(self, data: bytes) -> None:
        await self._send({"in": base64.b64encode(data).decode()})

    async def resize(self, cols: int, rows: int) -> None:
        await self._send({"cols": cols, "rows": rows})

    async def read(self) -> tuple[int, bytes] | None:
        if self._ended:
            return None
        line = await self._reader.readline()
        if not line:
            raise ConnectionError("the shell server closed the session")
        message = json.loads(line)
        if "exit" in message:
            self._ended = True
            return STATUS, _status(message["exit"])
        return STDOUT, base64.b64decode(message["out"])

    async def close(self) -> None:
        self._writer.close()
        with contextlib.suppress(ConnectionError):
            await self._writer.wait_closed()
