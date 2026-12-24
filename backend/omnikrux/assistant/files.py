"""Files and pictures on a message (X201): what a file is is read from its bytes, never from its
name or claimed type; only pictures and plain text reach a model, and only the provider in use
gets them. A picture is a fixed 1,500 tokens, never counted by its bytes."""

import base64
import binascii
import json
from dataclasses import dataclass
from urllib.parse import quote

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel
from sqlalchemy import func, select

from omnikrux.assistant.models import File
from omnikrux.assistant.router import fail, refuse_cross_origin, signed_in
from omnikrux.assistant.wrapper import _block, _dump
from omnikrux.security.identity import identity_of

MB = 1024 * 1024
MAX_FILES = 5  # on one message
MAX_FILE = 5 * MB
MAX_TOGETHER = 10 * MB  # of one question, earlier private messages included
STORE_MAX = 200 * MB  # one person's stored files
TEXT_CHARS = 100_000  # of a text file the model gets
PICTURE_TOKENS = 1500
PICTURE_CHARS = PICTURE_TOKENS * 4  # the same, as the characters the estimate counts
CUT = "Only the first part was sent."

router = APIRouter(
    prefix="/api/assistant", dependencies=[Depends(refuse_cross_origin), Depends(signed_in)]
)


class FileIn(BaseModel):
    name: str
    type: str = ""  # what the browser said: never trusted
    data: str  # base64


@dataclass
class Att:
    name: str
    type: str  # image/png ... for a picture, text/plain for the rest
    size: int
    data: bytes | None = None  # None until loaded (history is fitted before its bytes are read)
    id: str | None = None

    @property
    def picture(self) -> bool:
        return self.type.startswith("image/")


def picture_type(data: bytes) -> str | None:
    """PNG, JPEG, WebP or GIF by the first bytes (SVG is text and never a picture)."""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if data.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if data[:6] in (b"GIF87a", b"GIF89a"):
        return "image/gif"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "image/webp"
    return None


def clean_name(name: str) -> str:
    name = "".join(c for c in name.replace("\\", "/").rsplit("/", 1)[-1] if c.isprintable())
    return name.strip()[:255] or "file"


def read(f: FileIn) -> Att:
    """A file as the model would get it, or the sentence for the person (422 or 413)."""
    try:
        data = base64.b64decode(f.data, validate=True)
    except (binascii.Error, ValueError):
        raise fail(422, "file_refused", f"{clean_name(f.name)} could not be read.") from None
    name = clean_name(f.name)
    if len(data) > MAX_FILE:
        raise fail(413, "too_large", f"{name} is larger than 5 MB.")
    if kind := picture_type(data):
        return Att(name, kind, len(data), data)
    if data.startswith(b"%PDF"):
        raise fail(422, "file_refused", "PDF files cannot be read yet. Copy the text and paste it.")
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        data = b"\0"
    if b"\0" in data:
        raise fail(422, "file_refused",
                   f"{name} is not a picture or a text file, so it cannot be read.")  # fmt: skip
    return Att(name, "text/plain", len(data), data)


def read_all(files: list[FileIn]) -> list[Att]:
    if len(files) > MAX_FILES:
        raise fail(422, "file_refused", f"At most {MAX_FILES} files go with one message.")
    out = [read(f) for f in files]
    check_together(out)
    return out


def check_together(atts: list[Att]) -> None:
    if len(atts) > MAX_FILES:
        raise fail(422, "file_refused", f"At most {MAX_FILES} files go with one message.")
    if sum(a.size for a in atts) > MAX_TOGETHER:
        raise fail(413, "too_large", "The files together are larger than 10 MB.")


def tokens(a: Att) -> int:
    return PICTURE_TOKENS if a.picture else -(-min(a.size, TEXT_CHARS) // 4)


def text_of(a: Att) -> tuple[str, bool]:
    """The text a model gets of a text file, and whether it was cut."""
    text = (a.data or b"").decode("utf-8", "replace")
    return text[:TEXT_CHARS], len(text) > TEXT_CHARS


def content(text: str, atts: list[Att], sees: bool | None = True) -> str | list:
    """A person's message for the model: a string, or parts when a picture goes with it. A text
    file is a data block (escaped like a tool answer), so nothing in it is an instruction. A
    model known not to see pictures gets a note in place of each."""
    for a in atts:
        if a.picture:
            continue
        body, cut = text_of(a)
        text += "\n\n" + _block(a.name, "", _dump({"file": body, **({"note": CUT} if cut else {})}))
    pics = [a for a in atts if a.picture]
    if sees is False:
        return text + "".join(f"\n[a picture, {a.name}, was attached]" for a in pics)
    if not pics:
        return text
    return [{"type": "text", "text": text}] + [
        {"type": "image_url", "image_url": {"url": data_url(a)}} for a in pics
    ]


def data_url(a: Att) -> str:
    return f"data:{a.type};base64,{base64.b64encode(a.data or b'').decode()}"


def weigh(messages: list[dict]) -> int:
    """The characters the estimate counts for these messages, pictures by their fixed size."""
    plain, pictures = [], 0
    for m in messages:
        c = m.get("content")
        if isinstance(c, list):
            pictures += sum(p.get("type") == "image_url" for p in c)
            m = {**m, "content": [p for p in c if p.get("type") == "text"]}
        plain.append(m)
    return len(json.dumps(plain)) + pictures * PICTURE_CHARS


def cut_notes(atts: list[Att]) -> list[str]:
    return [f"{a.name}: {CUT}" for a in atts if not a.picture and text_of(a)[1]]


def parts_of(c: str | list) -> tuple[str, list[tuple[str, str]]]:
    """(text, [(media type, base64)]) of a message's content, for the providers' own forms."""
    if isinstance(c, str):
        return c, []
    text = "".join(p["text"] for p in c if p.get("type") == "text")
    pics = []
    for p in c:
        if p.get("type") == "image_url":
            head, _, b64 = p["image_url"]["url"].partition(";base64,")
            pics.append((head.removeprefix("data:"), b64))
    return text, pics


async def stored(session, person: str) -> int:
    return int(
        await session.scalar(
            select(func.coalesce(func.sum(File.size), 0)).where(File.person == person)
        )
    )


def check_store(used: int, adding: int) -> None:
    if used + adding > STORE_MAX:
        raise fail(422, "file_refused",
                   "Your stored files take 200 MB. Delete old chats to make room.")  # fmt: skip


@router.get("/files/{file_id}")
async def get_file(file_id: str, request: Request) -> Response:
    async with request.app.state.sessionmaker() as session:
        f = await session.get(File, file_id)
        if f is None or f.person != identity_of(request).person:
            raise fail(404, "not_found", "No such file.")
        shown = f.type if f.type.startswith("image/") else "application/octet-stream"
        how = "inline" if shown.startswith("image/") else "attachment"
        return Response(f.data, media_type=shown, headers={
            "Content-Disposition": f"{how}; filename*=UTF-8''{quote(f.name)}",
            "X-Content-Type-Options": "nosniff", "Content-Security-Policy": "sandbox",
            "Cache-Control": "private, no-store"})  # fmt: skip
