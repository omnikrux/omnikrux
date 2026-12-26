"""The auditor's download: a zip with a folder per ISO Annex A control, or per SOC 2 criterion,
holding what an audit period has for it, and the audit records of the period."""

import asyncio
import csv
import io
import json
import tempfile
import zipfile
from datetime import date
from typing import Literal
from urllib.parse import urlencode

from fastapi import APIRouter, Depends, Request
from fastapi.responses import StreamingResponse
from sqlalchemy import select

from omnikrux.appkit import HubAnswered, HubUnreachable
from omnikrux.audit.store import FORMULA_START, actor_of
from omnikrux.compliance import alerting, changes, isms, library, scan
from omnikrux.compliance.models import Evidence, Framework, FrameworkItem, Record
from omnikrux.compliance.router import ROLES, fail, refuse_cross_origin
from omnikrux.security.identity import identity_of, require
from omnikrux.security.secrets import SecretBox

router = APIRouter(
    prefix="/api/compliance", dependencies=[Depends(refuse_cross_origin), Depends(ROLES)]
)
LAYOUTS = {"iso": "iso", "soc2": "soc2"}
CHUNK = 1024 * 1024


def _csv(header: list[str], rows: list[list]) -> str:
    out = io.StringIO()
    writer = csv.writer(out)
    writer.writerow(header)
    for row in rows:  # a spreadsheet runs a cell that starts with = + - @ as a formula
        writer.writerow(
            "'" + v if isinstance(v, str) and v.startswith(FORMULA_START) else v for v in row
        )
    return out.getvalue()


def folders(controls, layout: str) -> list[str]:
    """The ISO ids or SOC 2 criteria these controls answer. Some answer the standard's main
    clauses only (the risk register): they go in "management-system", never nowhere."""
    wanted = set(controls)
    ids = {i for c in library.CONTROLS if c.id in wanted for i in getattr(c, LAYOUTS[layout])}
    named = sorted(f"A.{i}" if layout == "iso" else i for i in ids)
    return named or (["management-system"] if wanted else [])


async def _audit_records(request: Request, start: date, end: date) -> tuple[list, dict | None]:
    """The period's audit records from the hub. No chain: this person may not read them."""
    records: list[dict] = []
    chain, after = None, None
    while True:
        query = {"start": start.isoformat(), "end": end.isoformat()}
        if after:
            query["after"] = after
        try:
            page = await request.app.state.hub.call(
                "GET",
                f"/internal/compliance/audit?{urlencode(query)}",
                person=identity_of(request),
            )
        except HubAnswered as exc:
            if exc.status == 403:
                return [], None
            raise fail(502, "hub_unavailable", "The audit records couldn't be read.") from None
        except HubUnreachable:
            raise fail(502, "hub_unavailable", "The hub can't be reached.") from None
        records += page["records"]
        chain = chain or page.get("chain")
        after = page["next"]
        if not after:
            return records, chain


async def _changes(request: Request, start: date, end: date) -> tuple[dict | None, str]:
    """The period's change log from the hub, and the README line saying what came of it."""
    try:
        got = await changes.log(request.app.state, start, end, person=identity_of(request))
    except HubAnswered as exc:
        if exc.status == 403:
            return None, "Change log: NOT included. Reading it takes Auditor on OmniKrux."
        raise fail(502, "hub_unavailable", "The change log couldn't be read.") from None
    except HubUnreachable:
        raise fail(502, "hub_unavailable", "The hub can't be reached.") from None
    if "error" in got:
        raise fail(502, "hub_unavailable", "The hub gave a change log this can't read.")
    sessions = got["sessions"]
    cut = " Only the oldest are here: the log was cut." if got["truncated"] else ""
    words = (
        f"Change log: {len(got['changes'])} changes and {len(sessions)} shells and debug "
        f"containers, in changes.csv and changes.json.{cut}"
    )
    return got | {"changes": sorted(got["changes"] + sessions, key=lambda c: c["at"])}, words


CHANGE_COLUMNS = ["when (UTC)", "app", "action", "target", "actor", "approver", "break-glass",
                  "plan or request", "outcome"]  # fmt: skip


def _change_row(c: dict) -> list:
    target = "/".join(x for x in (c["cluster"], c["namespace"], c["kind"], c["name"]) if x)
    return [c["at"][:19].replace("T", " "), c["app"], c["action"], target, c["actor"],
            c["approver"] or "", "yes" if c["break_glass"] else "no",
            c["plan"] or c["request"] or "", c["outcome"]]  # fmt: skip


def add_changes(out, layout: str, log: dict) -> None:
    """The change log under the change management control (OPS-17), as CSV and JSON."""
    rows = [_change_row(c) for c in log["changes"]]
    text = json.dumps({"read_at": log["read_at"], "truncated": log["truncated"],
                       "changes": [dict(zip(CHANGE_COLUMNS, r)) for r in rows]})  # fmt: skip
    for folder in folders(("OPS-17",), layout):
        out.writestr(f"{folder}/changes.csv", _csv(CHANGE_COLUMNS, rows))
        out.writestr(f"{folder}/changes.json", text)


def add_file(out, layout: str, e, blob: bytes, box: SecretBox) -> None:
    data = box.decrypt(blob)
    for folder in folders(e.controls, layout):
        out.writestr(f"{folder}/files/{e.id}-{e.name}", data)


def build(out, layout: str, found: dict, soa: list) -> None:
    """Write the records, policies, checks and statement of applicability into the zip."""
    by_folder: dict[tuple[str, str], list] = {}
    for r in found["records"]:
        kind = isms.KINDS[r.kind]
        for folder in folders(kind.controls, layout):
            by_folder.setdefault((folder, kind.id), []).append(r)
    for (folder, kind_id), rows in by_folder.items():
        names = [f.name for f in isms.KINDS[kind_id].fields]
        out.writestr(
            f"{folder}/records/{kind_id}.csv",
            _csv(
                [*names, "created_by", "updated_at"],
                [
                    [*(r.fields.get(n, "") for n in names), r.created_by, str(r.updated_at)]
                    for r in rows
                ],
            ),
        )
    for v in found["policies"]:
        doc = found["docs"][v.policy_id]
        head = f"{doc.title}, version {v.version}, published {v.published_at:%Y-%m-%d} by "
        text = f"{head}{v.published_by}\n\n{v.body}\n"
        for folder in folders(doc.controls, layout):
            out.writestr(f"{folder}/policies/{doc.id}.txt", text)
    checks: dict[str, list] = {}
    each: dict[tuple[str, str], list] = {}  # one file per check too, for an auditor's sample
    for s in found["scans"]:
        for r in s.results:
            row = [s.id, f"{s.finished_at:%Y-%m-%d %H:%M}", r["check"], r["target"] or "",
                   r["status"], r["title"], r["found"]]  # fmt: skip
            for folder in folders(r["controls"], layout):
                checks.setdefault(folder, []).append(row)
                each.setdefault((folder, r["check"]), []).append(row)
    header = ["scan", "when (UTC)", "check", "target", "status", "title", "found"]
    for folder, rows in checks.items():
        out.writestr(f"{folder}/omnikrux-checks.csv", _csv(header, rows))
    for (folder, check), rows in each.items():
        out.writestr(f"{folder}/checks/{check}.csv", _csv(header, rows))
        out.writestr(
            f"{folder}/checks/{check}.json", json.dumps([dict(zip(header, r)) for r in rows])
        )
    for check in alerting.CHECKS:  # one CSV and one JSON a check, under each folder it answers
        rows, records = alerting.files(check, found["scans"])
        for folder in folders(check.controls, layout) if rows else ():
            out.writestr(f"{folder}/alerting/{check.id}.csv", _csv(alerting.HEADER, rows))
            out.writestr(f"{folder}/alerting/{check.id}.json", json.dumps(records))
    if layout == "iso":
        answers = {r["title"]: r for r in soa}
        rows = [
            [f"A.{i}", title, answers.get(i, {}).get("applicable", "not answered"),
             answers.get(i, {}).get("reason", "")]
            for i, title in library.ISO.items()
        ]  # fmt: skip
        header = ["control", "title", "applies", "why"]
        out.writestr("statement-of-applicability.csv", _csv(header, rows))


def add_frameworks(out, own: list[tuple[str, list]]) -> None:
    """One CSV per own framework: its items and the controls that meet them."""
    for n, (title, items) in enumerate(own, start=1):
        rows = [[i.ref, i.title, i.text or "", " ".join(i.controls) or "not mapped"] for i in items]
        out.writestr(f"own-frameworks/{n}.csv", _csv(["ref", "title", "text", "controls"], rows))
    if own:
        names = "".join(
            f"{n}.csv is {' '.join(title.split())}\n" for n, (title, _) in enumerate(own, start=1)
        )
        out.writestr("own-frameworks/README.txt", names)


@router.get("/export")
async def export(
    request: Request, period: str, layout: Literal["iso", "soc2"] = "iso"
) -> StreamingResponse:
    require(request, "compliance", "auditor")
    state = request.app.state
    async with state.sessionmaker() as session:
        row, start, end = await isms.period_of(session, period)
        found = await isms.gather(session, start, end)
        answered = await session.scalars(select(Record).where(Record.kind == "soa"))
        soa = [r.fields for r in answered]
        own = [
            (f.title, list(await session.scalars(select(FrameworkItem)
                .where(FrameworkItem.framework_id == f.id).order_by(FrameworkItem.position))))
            for f in await session.scalars(select(Framework).order_by(Framework.created_at))
        ]  # fmt: skip
    records, chain = await _audit_records(request, start, end)
    log, changed = await _changes(request, start, end)
    name = row.fields["title"]

    async def work():
        file = tempfile.SpooledTemporaryFile(max_size=50 * CHUNK)  # noqa: SIM115
        with zipfile.ZipFile(file, "w", zipfile.ZIP_DEFLATED) as out:
            box = SecretBox.from_settings(state.settings)
            async with state.sessionmaker() as session:
                for e in found["evidence"]:  # one file in memory at a time
                    blob = await session.scalar(select(Evidence.data).where(Evidence.id == e.id))
                    if blob is not None:  # deleted since the export began
                        await asyncio.to_thread(add_file, out, layout, e, blob, box)
            await asyncio.to_thread(build, out, layout, found, soa)
            await asyncio.to_thread(add_frameworks, out, own)
            if log is not None:
                await asyncio.to_thread(add_changes, out, layout, log)
            if chain is None:
                audit = (
                    "Audit records: NOT included. Reading them takes Auditor on OmniKrux; "
                    "export again with that role, or use the audit page's export."
                )
            else:
                audit = f"Audit records: {len(records)}, in audit/records.json."
                out.writestr("audit/records.json", json.dumps({"chain": chain, "records": records}))
            out.writestr(
                "README.txt",
                f"OmniKrux evidence export, {layout}.\n"
                f"Audit period: {name}, {start} to {end}.\n"
                f"A folder holds what the period has for that control. A control with no folder "
                f"has nothing recorded here.\n{audit}\n{changed}\n",
            )
        file.seek(0)
        return file

    details = {"period": row.id, "layout": layout, "audit_records": chain is not None,
               "change_log": log is not None}  # fmt: skip
    file = await scan.audited(
        state, actor_of(request), "compliance_export", "Export", name, details, work
    )

    def chunks():
        with file:
            while part := file.read(CHUNK):
                yield part

    filename = f"omnikrux-evidence-{layout}-{start}-to-{end}.zip"
    return StreamingResponse(
        chunks(),
        media_type="application/zip",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
