"""Reply templates: stored in Email, inserted in one click."""

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from omnikrux.email.models import TemplateRow
from omnikrux.stamp import check, stamp


class TemplateIn(BaseModel):
    name: str = Field(min_length=1, max_length=80, pattern=r"\S")
    shortcut: str = Field(pattern=r"^/[a-z0-9-]{1,20}$")
    body: str = Field(max_length=5000)
    version: str | None = None


class ShortcutTaken(Exception):
    pass


class Gone(Exception):
    """The template was removed while it was being saved."""


def out(row: TemplateRow) -> dict:
    return {
        "id": row.id,
        "name": row.name,
        "shortcut": row.shortcut,
        "body": row.body,
        "version": stamp(row.name, row.shortcut, row.body),
    }


async def list_templates(session) -> list[dict]:
    rows = await session.scalars(select(TemplateRow).order_by(TemplateRow.position, TemplateRow.id))
    return [out(r) for r in rows]


async def taken(session, shortcut: str, except_id: int | None = None) -> bool:
    query = select(TemplateRow.id).where(TemplateRow.shortcut == shortcut)
    if except_id is not None:
        query = query.where(TemplateRow.id != except_id)
    return await session.scalar(query) is not None


async def save(session, body: TemplateIn, template_id: int | None = None) -> dict:
    """Adds, or changes `template_id`. Raises ShortcutTaken, or Gone when that template is gone."""
    if await taken(session, body.shortcut, template_id):
        raise ShortcutTaken
    if template_id is None:
        position = (await session.scalar(select(func.max(TemplateRow.position)))) or 0
        row = TemplateRow(**body.model_dump(exclude={"version"}), position=position + 1)
        session.add(row)
    else:
        row = await session.get(TemplateRow, template_id)
        if row is None:
            raise Gone
        check(body.version, stamp(row.name, row.shortcut, row.body))
        row.name, row.shortcut, row.body = body.name, body.shortcut, body.body
    try:
        await session.flush()
    except IntegrityError:
        raise ShortcutTaken from None
    return out(row)
