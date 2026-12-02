"""A tiny SMTP server on loopback that accepts AUTH PLAIN and keeps what it was sent."""

import asyncio
import base64
from contextlib import asynccontextmanager


class FakeSmtp:
    def __init__(self) -> None:
        self.port = 0
        self.mails: list[bytes] = []
        self.logins: list[bytes] = []

    async def _client(self, reader, writer) -> None:
        async def say(text: str) -> None:
            writer.write(text.encode() + b"\r\n")
            await writer.drain()

        await say("220 fake ESMTP")
        try:
            while line := (await reader.readline()).decode().strip():
                verb = line.split(" ", 1)[0].upper()
                if verb == "EHLO":
                    writer.write(b"250-fake\r\n250 AUTH PLAIN\r\n")
                    await writer.drain()
                elif verb == "AUTH":
                    self.logins.append(base64.b64decode(line.split()[-1]))
                    await say("235 2.7.0 ok")
                elif verb == "DATA":
                    await say("354 go on")
                    data = b""
                    while (row := await reader.readline()) != b".\r\n":
                        data += row
                    self.mails.append(data)
                    await say("250 queued")
                elif verb == "QUIT":
                    await say("221 bye")
                    break
                else:
                    await say("250 ok")
        finally:
            writer.close()

    @asynccontextmanager
    async def serving(self):
        server = await asyncio.start_server(self._client, "127.0.0.1", 0)
        self.port = server.sockets[0].getsockname()[1]
        try:
            yield self
        finally:
            server.close()
            await server.wait_closed()
