import asyncio

import pytest

from omnikrux.email.providers.imapclient import ImapConnection, ImapError, Literal, quote


async def test_a_space_follows_a_literal_before_the_next_part():
    conn = ImapConnection("h", 1, "none")
    sent: list[bytes] = []
    lines = iter(["+ go", "A1 OK done"])

    async def send(data: bytes) -> None:
        sent.append(data)

    async def read(timeout):
        return next(lines), []

    conn._send, conn._read_logical = send, read
    value = quote("é")
    assert isinstance(value, Literal)
    await conn.run("UID", "SEARCH", "CHARSET", "UTF-8", "FROM", value, "SUBJECT", '"x"')
    assert b"".join(sent) == (
        b"A1 UID SEARCH CHARSET UTF-8 FROM {2}\r\n" + "é".encode() + b' SUBJECT "x"\r\n'
    )


async def test_bytes_sent_after_the_starttls_answer_end_the_connection():
    got: list[bytes] = []

    async def serve(reader, writer):
        writer.write(b"* OK hello\r\n")
        tag = (await reader.readline()).split()[0]
        writer.write(tag + b" OK go\r\n* CAPABILITY injected\r\n")
        got.append(await reader.read(100))
        writer.close()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    conn = ImapConnection("127.0.0.1", server.sockets[0].getsockname()[1], "starttls")
    with pytest.raises(ImapError) as caught:
        await asyncio.wait_for(conn.open("u", "p"), 5)
    assert str(caught.value.text) == "starttls"
    conn._writer.close()
    server.close()
