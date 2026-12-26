"""A company's own framework: its list of requirements pasted from Excel or read from a CSV, each
item pointing at library controls. Nothing here ships a standard's text: the person brings it.
An item with no control is "not mapped" and is never counted as met."""

import csv
import io
import re

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from omnikrux.audit.store import actor_of
from omnikrux.compliance import library, scan
from omnikrux.compliance.models import Framework, FrameworkItem, utc
from omnikrux.compliance.router import ROLES, WRITE, fail, refuse_cross_origin
from omnikrux.security.identity import require
from omnikrux.stamp import check, guard, stamp

MAX_BYTES, MAX_ROWS, MAX_FRAMEWORKS = 1_000_000, 500, 10
LIMITS = {"ref": 40, "title": 300, "text": 4_000, "controls": 1_000}
SHOWN = 200  # problems returned; a huge bad list must not make a huge answer
COLUMNS = ("ref", "title", "text", "controls")
CONTROL_IDS = {c.id for c in library.CONTROLS}
BY_ISO: dict[str, list[str]] = {}
BY_SOC2: dict[str, list[str]] = {}
for _c in library.CONTROLS:
    for _i in _c.iso:
        BY_ISO.setdefault(_i, []).append(_c.id)
    for _i in _c.soc2:
        BY_SOC2.setdefault(_i, []).append(_c.id)

router = APIRouter(
    prefix="/api/compliance/frameworks",
    dependencies=[Depends(refuse_cross_origin), Depends(ROLES)],
)


def _translate(token: str) -> list[str] | str:
    """The library controls a written control stands for, or why none does."""
    key = token.strip().upper()
    if key in CONTROL_IDS:
        return [key]
    iso = key.removeprefix("A.")
    for found, names in ((BY_ISO, iso), (BY_SOC2, key)):
        if names in found:
            return found[names]
    if iso in library.ISO or key in library.SOC2:
        return f"{token.strip()} is a real id, but no OmniKrux control maps to it"
    return f"{token.strip()} is not an OmniKrux control, an ISO 27001 Annex A number or a SOC 2 criterion"


def parse(text: str) -> tuple[list[dict], list[dict]]:
    rows, problems = _parse(text)
    if len(problems) > SHOWN:
        more = len(problems) - SHOWN
        problems = [*problems[:SHOWN], {"row": 0, "reason": f"{more} more problems are not shown."}]
    return rows, problems


def _parse(text: str) -> tuple[list[dict], list[dict]]:
    """Rows and problems of pasted cells or a CSV. Row 1 is the header, as in the spreadsheet."""
    problems: list[dict] = []
    if len(text.encode()) > MAX_BYTES:
        return [], [{"row": 0, "reason": "The text is over 1 MB. Split it into smaller lists."}]
    text = text.lstrip("\ufeff")
    first = next((ln for ln in text.splitlines() if ln.strip()), "")
    sep = max("\t;,", key=lambda c: (first.count(c), c == ","))  # a header line has no quotes
    try:
        # the number is the spreadsheet row, blank rows included
        reader = csv.reader(io.StringIO(text, newline=""), delimiter=sep, strict=True)
        records = [(n, r) for n, r in enumerate(reader, 1) if any(c.strip() for c in r)]
    except csv.Error as exc:
        why = (
            "A quote is never closed, or text follows a closing quote"
            if "end of data" in str(exc) or "expected" in str(exc)
            else str(exc)
        )
        return [], [{"row": 0, "reason": f"{why}. Check the quotes near line {reader.line_num}."}]
    if not records:
        return [], [
            {"row": 0, "reason": "There is nothing to read. Paste the header line and the rows."}
        ]
    header = [h.strip().lower() for h in records[0][1]]
    while header and not header[-1]:  # Excel often ends each line with a separator
        header.pop()
    for name in ("ref", "title"):
        if name not in header:
            problems.append({"row": records[0][0], "reason": f'The header has no "{name}" column.'})
    for h in header:
        if h not in COLUMNS:
            problems.append(
                {
                    "row": records[0][0],
                    "reason": f'Column "{h}" is not known. Use ref, title, text and controls.',
                }
            )
    if len(set(header)) != len(header):
        problems.append({"row": records[0][0], "reason": "A column name is used twice."})
    if problems:
        return [], problems
    if len(records) - 1 > MAX_ROWS:
        return [], [
            {"row": 0, "reason": f"There are {len(records) - 1} rows. The limit is {MAX_ROWS}."}
        ]
    rows, seen = [], {}
    for n, record in records[1:]:
        cell = {h: (record[i].strip() if i < len(record) else "") for i, h in enumerate(header)}
        found = []
        if any(c.strip() for c in record[len(header) :]):
            found.append("has more cells than the header, put control lists with commas in quotes")
        for field in ("ref", "title", "text"):
            value = cell.get(field, "")
            if field != "text" and not value:
                found.append(f"{field} is empty")
            elif len(value) > LIMITS[field]:
                found.append(f"{field} is over {LIMITS[field]} characters")
        ref = cell["ref"].casefold()
        if cell["ref"] and ref in seen:
            found.append(f'"{cell["ref"]}" is already on row {seen[ref]}')
        seen.setdefault(ref, n)
        controls: set[str] = set()
        listed = cell.get("controls", "")
        if len(listed) > LIMITS["controls"]:
            found.append(f"controls is over {LIMITS['controls']} characters")
            listed = ""
        for token in filter(None, re.split(r"[,;\s]+", listed)):
            got = _translate(token)
            if isinstance(got, str):
                found.append(got)
            else:
                controls.update(got)
        problems += [{"row": n, "reason": why[0].upper() + why[1:] + "."} for why in found]
        rows.append({"row": n, "ref": cell["ref"], "title": cell["title"],
                     "text": cell.get("text", ""), "controls": sorted(controls)})  # fmt: skip
    return rows, problems


def _item(i: FrameworkItem) -> dict:
    return {"id": i.id, "position": i.position, "ref": i.ref, "title": i.title,
            "text": i.text or "", "controls": i.controls, "version": stamp(i.controls)}  # fmt: skip


def _head(f: Framework) -> dict:
    return {"id": f.id, "title": f.title, "version": f.version,
            "created_at": utc(f.created_at).isoformat(), "created_by": f.created_by}  # fmt: skip


async def _one(session, framework_id: str) -> Framework:
    row = await session.get(Framework, framework_id)
    if row is None:
        raise fail(404, "not_found", "That framework doesn't exist.")
    return row


class TextIn(BaseModel):
    text: str = Field(max_length=MAX_BYTES)


class FrameworkIn(TextIn):
    title: str = Field(min_length=1, max_length=200)
    version: str | None = Field(default=None, max_length=40)


@router.post("/preview")
async def preview(body: TextIn, request: Request) -> dict:
    require(request, "compliance", "operator")
    rows, problems = parse(body.text)
    return {"rows": rows, "problems": problems}


@router.get("")
async def frameworks(request: Request) -> list[dict]:
    async with request.app.state.sessionmaker() as session:
        counts: dict[str, list[int]] = {}
        for fw, controls in (
            await session.execute(select(FrameworkItem.framework_id, FrameworkItem.controls))
        ).all():
            total = counts.setdefault(fw, [0, 0])
            total[0] += 1
            total[1] += bool(controls)
        rows = await session.scalars(select(Framework).order_by(Framework.created_at))
        return [
            _head(f) | dict(zip(("items", "mapped"), counts.get(f.id, (0, 0)), strict=True))
            for f in rows
        ]


@router.get("/{framework_id}")
async def one(framework_id: str, request: Request) -> dict:
    async with request.app.state.sessionmaker() as session:
        row = await _one(session, framework_id)
        items = await session.scalars(
            select(FrameworkItem)
            .where(FrameworkItem.framework_id == framework_id)
            .order_by(FrameworkItem.position)
        )
        return _head(row) | {"items": [_item(i) for i in items]}


@router.post("", dependencies=WRITE, status_code=201)
async def add(body: FrameworkIn, request: Request) -> dict:
    require(request, "compliance", "operator")
    rows, problems = parse(body.text)
    title = body.title.strip()
    if not title:
        raise fail(422, "missing", "Give the framework a title.")
    if problems:
        raise fail(422, "bad_rows", f"{len(problems)} problems in the list: nothing was saved.")
    state = request.app.state
    async with guard("frameworks"), state.sessionmaker() as session:
        have = list(await session.scalars(select(Framework)))
        if len(have) >= MAX_FRAMEWORKS:
            raise fail(
                409, "too_many", f"There are already {MAX_FRAMEWORKS} frameworks. Remove one first."
            )
        if any(f.title.casefold() == title.casefold() for f in have):
            raise fail(409, "exists", "A framework with that title exists.")
        fw = Framework(id=scan.new_id("fw"), title=title, version=(body.version or "").strip() or None,
                       created_by=actor_of(request))  # fmt: skip

        async def work() -> None:
            session.add(fw)
            session.add_all(
                FrameworkItem(id=scan.new_id("fwi"), framework_id=fw.id, position=n, ref=r["ref"],
                              title=r["title"], text=r["text"] or None, controls=r["controls"])
                for n, r in enumerate(rows)
            )  # fmt: skip
            await session.commit()

        await scan.audited(state, fw.created_by, "compliance_framework_add", "Framework", title,
                           {"id": fw.id, "items": len(rows),
                            "unmapped": sum(not r["controls"] for r in rows)}, work)  # fmt: skip
        return _head(fw) | {"items": len(rows), "mapped": sum(bool(r["controls"]) for r in rows)}


class MapIn(BaseModel):
    controls: list[str] = Field(max_length=60)
    version: str  # what the form was opened from


@router.put("/{framework_id}/items/{item_id}", dependencies=WRITE)
async def map_item(framework_id: str, item_id: str, body: MapIn, request: Request) -> dict:
    require(request, "compliance", "operator")
    after: set[str] = set()
    for token in body.controls:
        got = _translate(token)
        if isinstance(got, str):
            raise fail(422, "bad_control", got)
        after.update(got)
    state = request.app.state
    async with guard(f"fwitem:{item_id}"), state.sessionmaker() as session:
        row = await session.get(FrameworkItem, item_id)
        if row is None or row.framework_id != framework_id:
            raise fail(404, "not_found", "That item doesn't exist.")
        check(body.version, stamp(row.controls))
        before, after = row.controls, sorted(after)

        async def work() -> None:
            async with guard("frameworks"):  # the same lock as removing the framework
                if (
                    await session.scalar(
                        select(FrameworkItem.id).where(FrameworkItem.id == item_id)
                    )
                    is None
                ):
                    raise fail(404, "not_found", "That item doesn't exist.")
                row.controls = after
                await session.commit()

        fw = await _one(session, framework_id)
        await scan.audited(state, actor_of(request), "compliance_framework_change", "Framework item",
                           f"{fw.title}: {row.ref}",
                           {"id": row.id, "before": before, "after": after}, work)  # fmt: skip
        return _item(row)


@router.delete("/{framework_id}", dependencies=WRITE, status_code=204)
async def remove(framework_id: str, request: Request) -> Response:
    """Only the list and its mapping go. Controls, answers and evidence are not its."""
    require(request, "compliance", "admin")
    state = request.app.state
    async with state.sessionmaker() as session:
        fw = await _one(session, framework_id)

        async def work() -> None:
            async with guard("frameworks"):
                if await session.get(Framework, fw.id, populate_existing=True) is None:
                    raise fail(
                        404, "not_found", "That framework doesn't exist."
                    )  # removed meanwhile
                await session.execute(
                    delete(FrameworkItem).where(FrameworkItem.framework_id == fw.id)
                )
                await session.delete(fw)
                await session.commit()

        await scan.audited(state, actor_of(request), "compliance_framework_remove", "Framework",
                           fw.title, {"id": fw.id}, work)  # fmt: skip
    return Response(status_code=204)
