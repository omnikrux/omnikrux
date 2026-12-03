from omnikrux.email.providers.imapclient import ImapConnection, Literal, quote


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
