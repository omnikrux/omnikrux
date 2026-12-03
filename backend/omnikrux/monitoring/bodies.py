"""Request bodies read with a limit: an oversized one is refused before it is held in memory."""

from fastapi import Request

TOO_BIG = "The request is too large."


async def limited_body(request: Request, limit: int) -> bytes | None:
    """The body, or None when it is longer than `limit` bytes (by its Content-Length when it
    has one, otherwise as the chunks arrive)."""
    declared = request.headers.get("content-length", "")
    if declared.isdigit() and int(declared) > limit:
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > limit:
            return None
    return bytes(body)
