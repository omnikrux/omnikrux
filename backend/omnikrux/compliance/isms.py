"""The ISMS core under /api/compliance: records, policies with acceptance, uploaded evidence,
coverage over an audit period, and each person's own tasks. Viewers read, Operators write,
Admins publish and delete. No audit record, no change."""

import hashlib
import re
from dataclasses import asdict, dataclass
from datetime import date, datetime, time, timedelta
from typing import Annotated
from urllib.parse import quote

from fastapi import APIRouter, Depends, File, Form, Request, Response, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import defer

from omnikrux import team
from omnikrux.appkit import MB, HubAnswered, HubUnreachable
from omnikrux.audit.store import actor_of
from omnikrux.compliance import checks, documents, library, scan
from omnikrux.compliance.models import (
    Ack,
    Evidence,
    Policy,
    PolicyVersion,
    Record,
    Scan,
    Task,
    now,
    utc,
)
from omnikrux.compliance.router import ROLES, WRITE, fail, refuse_cross_origin
from omnikrux.security.identity import identity_of, require
from omnikrux.security.secrets import SecretBox
from omnikrux.stamp import check, guard, stamp

EVIDENCE_LIMIT = 25 * MB
STALE = timedelta(days=2)  # a directory read older than this is shown as old, never as current
KINDS = {k.id: k for k in documents.RECORDS}
# Kept and edited like a policy, but nobody has to accept it.
DESCRIPTION = documents.Policy(
    "system-description", "System description", ("GOV-1",), documents.SYSTEM_DESCRIPTION
)
POLICIES = {p.id: p for p in (*documents.POLICIES, DESCRIPTION)}
CONTROL_IDS = {c.id for c in library.CONTROLS}

router = APIRouter(
    prefix="/api/compliance", dependencies=[Depends(refuse_cross_origin), Depends(ROLES)]
)


async def a_member(request: Request) -> None:
    require(request, "compliance", "member")


# Anyone with a role here, Members too: only their own tasks.
mine = APIRouter(
    prefix="/api/compliance/me",
    dependencies=[Depends(refuse_cross_origin), Depends(a_member)],
)


def _stamp(moment) -> str | None:
    return utc(moment).isoformat() if moment else None


# Records


def clean(kind: documents.RecordKind, given: dict) -> dict:
    """The record's fields, checked against its kind: nothing unknown, required ones filled."""
    unknown = set(given) - {f.name for f in kind.fields}
    if unknown:
        raise fail(422, "bad_field", f"{kind.title} has no field {min(unknown)!r}.")
    out = {}
    for f in kind.fields:
        value = given.get(f.name, "")
        if not isinstance(value, str):
            raise fail(422, "bad_field", f"{f.label} must be text.")
        value = value.strip()
        if not value:
            if f.required:
                raise fail(422, "missing", f'Fill in the "{f.label}" field.')
            continue
        if len(value) > (10_000 if f.type == "long" else 500):
            raise fail(422, "too_long", f"{f.label} is too long.")
        if f.type == "choice" and value not in f.choices:
            raise fail(422, "bad_choice", f"{f.label} is one of: {', '.join(f.choices)}.")
        if f.type == "date":
            try:
                value = date.fromisoformat(value).isoformat()
            except ValueError:
                raise fail(422, "bad_date", f"{f.label} must be a date.") from None
        out[f.name] = value
    if (
        kind.id == "supplier"
        and out.get("review_due")
        and out.get("reviewed")
        and out["review_due"] < out["reviewed"]
    ):
        raise fail(422, "bad_range", "Next review can't be before the last review.")
    if kind.id == "audit-period" and out["to"] < out["from"]:
        raise fail(422, "bad_range", "The period ends before it starts.")
    return out


def _record(r: Record) -> dict:
    return {
        "id": r.id,
        "kind": r.kind,
        "fields": r.fields,
        "version": stamp(r.fields),
        "created_at": _stamp(r.created_at),
        "created_by": r.created_by,
        "updated_at": _stamp(r.updated_at),
        "updated_by": r.updated_by,
    }


def _kind(kind: str) -> documents.RecordKind:
    if kind not in KINDS:
        raise fail(404, "not_found", "There is no such kind of record.")
    return KINDS[kind]


async def _hold(state, session, changed: str, fields: dict | None) -> None:
    """Tell the hub where the earliest open audit period starts, with this change made, before it
    is saved: a hub that can't be told means no change, so retention is never shorter than said."""
    rows = await session.scalars(select(Record).where(Record.kind == "audit-period"))
    periods = {r.id: r.fields for r in rows}
    periods[changed] = fields
    starts = [p["from"] for p in periods.values() if p and p["status"] != "closed"]
    try:
        await state.hub.call(
            "POST", "/internal/compliance/audit-hold", {"start": min(starts, default=None)}
        )
    except (HubUnreachable, HubAnswered):
        raise fail(
            503,
            "hub_unavailable",
            "The hub can't be told about the audit period, so nothing was saved. Try again.",
        ) from None


async def _save(
    request: Request, kind: str, record_id: str | None, given: dict, version: str | None = None
) -> dict:
    if kind == "audit-period":  # changing one can lift the retention hold
        require(request, "compliance", "admin")
    state = request.app.state
    found = _kind(kind)
    fields = clean(found, given)
    actor = actor_of(request)
    async with guard(f"record:{record_id}"), state.sessionmaker() as session:
        if record_id is None:
            row = Record(id=scan.new_id("rec"), kind=kind, created_by=actor)
        else:
            row = await session.get(Record, record_id)
            if row is None or row.kind != kind:
                raise fail(404, "not_found", "That record doesn't exist.")
            check(version, stamp(row.fields))
        if kind == "soa":
            rows = await session.scalars(select(Record).where(Record.kind == "soa"))
            if any(o.fields["title"] == fields["title"] and o.id != row.id for o in rows):
                raise fail(409, "answered", "That control already has an answer: change it.")

        async def work() -> None:
            if kind == "audit-period":
                await _hold(state, session, row.id, fields)
            row.fields, row.updated_by, row.updated_at = fields, actor, now()
            session.add(row)
            await session.commit()

        details = {"id": row.id, "fields": fields, "before": row.fields}
        await scan.audited(
            state, actor, "compliance_record_save", found.title, fields["title"], details, work
        )
        return _record(row)


class RecordIn(BaseModel):
    fields: dict
    version: str | None = None  # what the form was opened from


@router.get("/record-kinds")
async def record_kinds() -> list[dict]:
    return [asdict(k) for k in documents.RECORDS]


@router.get("/records/{kind}")
async def records(kind: str, request: Request) -> list[dict]:
    _kind(kind)
    async with request.app.state.sessionmaker() as session:
        rows = await session.scalars(
            select(Record).where(Record.kind == kind).order_by(Record.created_at.desc())
        )
        return [_record(r) for r in rows]


@router.post("/records/{kind}", dependencies=WRITE, status_code=201)
async def add_record(kind: str, body: RecordIn, request: Request) -> dict:
    return await _save(request, kind, None, body.fields)


@router.put("/records/{kind}/{record_id}", dependencies=WRITE)
async def change_record(kind: str, record_id: str, body: RecordIn, request: Request) -> dict:
    return await _save(request, kind, record_id, body.fields, body.version)


@router.delete("/records/{kind}/{record_id}", dependencies=WRITE, status_code=204)
async def delete_record(kind: str, record_id: str, request: Request) -> Response:
    require(request, "compliance", "admin")
    state = request.app.state
    found = _kind(kind)
    async with state.sessionmaker() as session:
        row = await session.get(Record, record_id)
        if row is None or row.kind != kind:
            raise fail(404, "not_found", "That record doesn't exist.")

        async def work() -> None:
            if kind == "audit-period":
                await _hold(state, session, row.id, None)
            async with guard(f"record:{row.id}"):
                await session.delete(row)
                await session.commit()

        await scan.audited(
            state,
            actor_of(request),
            "compliance_record_delete",
            found.title,
            row.fields["title"],
            {"id": row.id, "fields": row.fields},  # what was removed stays in the trail
            work,
        )
    return Response(status_code=204)


# Policies


async def all_policies(session) -> tuple[dict[str, documents.Policy], dict[str, Policy]]:
    """The library policies and the company's own, and each one's saved row."""
    rows = {p.id: p for p in await session.scalars(select(Policy))}
    own = {
        i: documents.Policy(i, r.title, tuple(r.controls), "") for i, r in rows.items() if r.title
    }
    return POLICIES | own, rows


async def _policy(session, policy_id: str) -> documents.Policy:
    docs, _ = await all_policies(session)
    if policy_id not in docs:
        raise fail(404, "not_found", "There is no such policy.")
    return docs[policy_id]


def _controls(given: set[str], what: str) -> list[str]:
    if not given or not given <= CONTROL_IDS:
        raise fail(422, "bad_control", f"Pick the controls {what}.")
    return sorted(given)


async def published(session) -> dict[str, PolicyVersion]:
    """Each policy's newest published version."""
    rows = await session.scalars(select(PolicyVersion).order_by(PolicyVersion.version))
    return {v.policy_id: v for v in rows}


async def _people(state) -> tuple[set[str], dict] | None:
    return counted(await state.read_facts(state))


def counted(facts: dict | str) -> tuple[set[str], dict] | None:
    """Whom acceptance is counted over, and which list that is: the directory's people who count
    once a read exists (a person not signed in yet by their directory id), else the people who
    have signed in. Break-glass accounts never count. None: the hub can't be read."""
    if isinstance(facts, str) or "access" not in facts:
        return None
    read = facts.get("directory") or {}
    about = {k: read.get(k) for k in ("provider", "read_at", "failed_at", "error", "group")}
    if read.get("read_at"):
        ids = {p["user_id"] or f"directory:{p['id']}" for p in read["people"]}
        old = now() - datetime.fromisoformat(read["read_at"]) > STALE
        return ids, about | {"list": "directory", "stale": old}
    signed_in = {
        p["id"]
        for p in facts["access"]["people"]
        if p.get("last_seen_at") and p.get("kind") != "break_glass"
    }
    return signed_in, about | {"list": "signed_in", "stale": False}


def _placeholder(doc: documents.Policy, draft: str) -> str | None:
    """The first of the template's [Company] style blanks still in the text."""
    return next((p for p in re.findall(r"\[[^\]\d][^\]]*\]", doc.body) if p in draft), None)


def _policy_stamp(doc: documents.Policy, row: Policy | None) -> str:
    """What a policy form started from: the saved draft and details, not the published version."""
    due = row.review_due.isoformat() if row and row.review_due else None
    return stamp(
        row.draft if row else doc.body,
        row.owner if row else None,
        row.owner_id if row else None,
        due,
        doc.title,
        doc.controls,
    )


def _policy_out(doc: documents.Policy, row: Policy | None, v: PolicyVersion | None) -> dict:
    return {
        "stamp": _policy_stamp(doc, row),
        "id": doc.id,
        "title": doc.title,
        "controls": list(doc.controls),
        "accepted_by_people": doc.id != DESCRIPTION.id,
        "custom": row is not None and row.title is not None,
        "draft": row.draft if row else doc.body,
        "owner": row.owner if row else None,
        "owner_id": row.owner_id if row else None,
        "review_due": row.review_due.isoformat() if row and row.review_due else None,
        "version": v.version if v else 0,
        "published_at": _stamp(v.published_at) if v else None,
        "published_by": v.published_by if v else None,
        "placeholder": _placeholder(doc, row.draft if row else doc.body),
        "unpublished": v is None or (row is not None and row.draft != v.body),
    }


@router.get("/policies")
async def policies(request: Request) -> dict:
    state = request.app.state
    found = await _people(state)
    people, counted_over = found or (None, None)
    async with state.sessionmaker() as session:
        docs, rows = await all_policies(session)
        await team.backfill(state, session, list(rows.values()), "policies")
        versions = await published(session)
        acks = (await session.scalars(select(Ack))).all()
    out = []
    for doc in docs.values():
        v = versions.get(doc.id)
        item = _policy_out(doc, rows.get(doc.id), v)
        done = {a.person_id for a in acks if v and (a.item, a.version) == (doc.id, v.version)}
        item["accepted"] = None if people is None else len(done & people)
        out.append(item)
    return {
        "partial": []
        if people is not None
        else [
            {
                "name": "People",
                "why": "Who is in the company could not be read, so no one is counted.",
            }
        ],
        "policies": out,
        "people": None if people is None else len(people),
        "counted_over": counted_over,
    }


class PolicyIn(BaseModel):
    draft: str = Field(min_length=1, max_length=100_000)
    owner_id: str | None = Field(default=None, max_length=64)  # left out: the owner stays
    review_due: date | None = None
    # A company's own policy only, and only its Admin.
    title: str | None = Field(default=None, max_length=200)
    controls: list[str] | None = Field(default=None, max_length=200)
    stamp: str | None = None  # what the form was opened from (`version` here is the published one)


async def _write_policy(
    request: Request, session, row: Policy, doc: documents.Policy, body: PolicyIn
) -> dict:
    state, actor = request.app.state, actor_of(request)
    details = {"id": doc.id}
    if body.title is not None or body.controls is not None:
        details |= {"title": doc.title, "controls": list(doc.controls)}

    if "owner_id" in body.model_fields_set:
        owner_id, owner = await team.resolve(state.hub, body.owner_id)
    else:
        owner_id, owner = row.owner_id, row.owner

    async def work() -> None:
        row.title, row.controls = (
            (doc.title, list(doc.controls)) if doc.id not in POLICIES else (None, None)
        )
        row.draft = body.draft.replace("\r\n", "\n").strip()
        row.owner, row.owner_id, row.review_due = owner, owner_id, body.review_due
        row.updated_by, row.updated_at = actor, now()
        session.add(row)
        await session.commit()

    await scan.audited(state, actor, "compliance_policy_save", "Policy", doc.title, details, work)
    return _policy_out(doc, row, (await published(session)).get(doc.id))


def _own(policy_id: str, body: PolicyIn, was: documents.Policy | None) -> documents.Policy:
    """A company policy as this change leaves it, its title and controls checked."""
    title = body.title if body.title is not None else (was.title if was else "")
    if not title.strip():
        raise fail(422, "missing", "Give the policy a title.")
    given = body.controls if body.controls is not None else (was.controls if was else ())
    return documents.Policy(
        policy_id, title.strip(), tuple(_controls(set(given), "this policy covers")), ""
    )


@router.post("/policies", dependencies=WRITE, status_code=201)
async def add_policy(body: PolicyIn, request: Request) -> dict:
    require(request, "compliance", "admin")
    doc = _own(scan.new_id("pol"), body, None)
    async with request.app.state.sessionmaker() as session:
        return await _write_policy(request, session, Policy(id=doc.id), doc, body)


@router.put("/policies/{policy_id}", dependencies=WRITE)
async def save_policy(policy_id: str, body: PolicyIn, request: Request) -> dict:
    async with guard(f"policy:{policy_id}"), request.app.state.sessionmaker() as session:
        doc = await _policy(session, policy_id)
        row = await session.get(Policy, policy_id)
        check(body.stamp, _policy_stamp(doc, row))  # against what is stored, before a rename
        if body.title is not None or body.controls is not None:
            require(request, "compliance", "admin")
            if policy_id in POLICIES:
                raise fail(422, "library_policy", "A library policy keeps its title and controls.")
            doc = _own(policy_id, body, doc)
        row = row or Policy(id=policy_id)
        return await _write_policy(request, session, row, doc, body)


@router.delete("/policies/{policy_id}", dependencies=WRITE, status_code=204)
async def delete_policy(policy_id: str, request: Request) -> None:
    """A company policy that was never published. A published one is evidence and stays."""
    require(request, "compliance", "admin")
    state = request.app.state
    async with state.sessionmaker() as session:
        doc = await _policy(session, policy_id)
        if policy_id in POLICIES:
            raise fail(422, "library_policy", "A library policy can't be deleted.")
        if (await published(session)).get(policy_id):
            raise fail(409, "published", "A published policy stays: people may have accepted it.")
        row = await session.get(Policy, policy_id)

        async def work() -> None:
            async with guard(f"policy:{policy_id}"):
                await session.delete(row)
                await session.commit()

        await scan.audited(
            state, actor_of(request), "compliance_record_delete", "Policy", doc.title,
            {"id": policy_id}, work,
        )  # fmt: skip


class PublishIn(BaseModel):
    stamp: str | None = None  # the draft the person read


@router.post("/policies/{policy_id}/publish", dependencies=WRITE)
async def publish(policy_id: str, request: Request, body: PublishIn | None = None) -> dict:
    require(request, "compliance", "admin")
    state = request.app.state
    actor = actor_of(request)
    async with guard(f"policy:{policy_id}"), state.sessionmaker() as session:
        doc = await _policy(session, policy_id)
        row = await session.get(Policy, policy_id)
        check(body and body.stamp, _policy_stamp(doc, row))  # not a draft its person never saw
        v = (await published(session)).get(policy_id)
        if row is None:
            raise fail(409, "not_saved", "Adapt the template and save it first.")
        if left := _placeholder(doc, row.draft):
            raise fail(409, "placeholders", f"Replace {left} with your own words first.")
        if v and v.body == row.draft:
            raise fail(409, "unchanged", "Nothing changed since the published version.")
        new = PolicyVersion(
            policy_id=policy_id,
            version=v.version + 1 if v else 1,
            body=row.draft,
            published_by=actor,
            published_at=now(),
        )

        async def work() -> None:
            session.add(new)
            await session.commit()

        details = {"id": doc.id, "version": new.version}
        await scan.audited(
            state, actor, "compliance_policy_publish", "Policy", doc.title, details, work
        )
        return _policy_out(doc, row, new)


# Uploaded evidence


def _evidence(e: Evidence) -> dict:
    return {
        "id": e.id,
        "name": e.name,
        "size": e.size,
        "sha256": e.sha256,
        "controls": e.controls,
        "note": e.note,
        "evidence_date": e.evidence_date.isoformat(),
        "added_at": _stamp(e.added_at),
        "added_by": e.added_by,
    }


def safe_name(name: str) -> str:
    """A file name alone: no folders, no control characters, so it is safe in a header or a zip."""
    name = name.replace("\\", "/").rsplit("/", 1)[-1]
    name = "".join(c for c in name if c.isprintable() and c not in '<>:"|?*').strip(" .")
    return name[-150:] or "file"


@router.get("/evidence")
async def evidence(request: Request) -> list[dict]:
    async with request.app.state.sessionmaker() as session:
        rows = await session.scalars(select(Evidence).order_by(Evidence.added_at.desc()))
        return [_evidence(e) for e in rows]


@router.post("/evidence", dependencies=WRITE, status_code=201)
async def add_evidence(
    request: Request,
    file: Annotated[UploadFile, File()],
    controls: Annotated[str, Form(max_length=1000)],
    evidence_date: Annotated[date, Form()],
    note: Annotated[str, Form(max_length=2000)] = "",
) -> dict:
    state = request.app.state
    picked = _controls(set(controls.replace(",", " ").split()), "this file is evidence for")
    data = await file.read(EVIDENCE_LIMIT + 1)
    if len(data) > EVIDENCE_LIMIT:
        raise fail(413, "too_large", "An evidence file is 25 MB at most.")
    if not data:
        raise fail(422, "empty", "That file is empty.")
    actor = actor_of(request)
    row = Evidence(
        id=scan.new_id("evd"),
        name=safe_name(file.filename or ""),
        size=len(data),
        sha256=hashlib.sha256(data).hexdigest(),
        controls=picked,
        note=note.strip() or None,
        evidence_date=evidence_date,
        added_by=actor,
        added_at=now(),
        data=SecretBox.from_settings(state.settings).encrypt(data),
    )
    async with state.sessionmaker() as session:

        async def work() -> None:
            session.add(row)
            await session.commit()

        details = {"id": row.id, "sha256": row.sha256, "controls": picked}
        await scan.audited(
            state, actor, "compliance_evidence_add", "Evidence", row.name, details, work
        )
    return _evidence(row)


@router.get("/evidence/{evidence_id}/file")
async def evidence_file(evidence_id: str, request: Request) -> Response:
    state = request.app.state
    async with state.sessionmaker() as session:
        row = await session.get(Evidence, evidence_id)
        if row is None:
            raise fail(404, "not_found", "That file doesn't exist.")

        async def work() -> bytes:
            await session.refresh(row, ["data"])
            return SecretBox.from_settings(state.settings).decrypt(row.data)

        details = {"id": row.id, "sha256": row.sha256}
        data = await scan.audited(
            state,
            actor_of(request),
            "compliance_evidence_download",
            "Evidence",
            row.name,
            details,
            work,
        )
    # Always a download, never shown by the browser: the file came from outside.
    return Response(
        data,
        media_type="application/octet-stream",
        headers={"Content-Disposition": f"attachment; filename*=UTF-8''{quote(row.name)}"},
    )


class DeleteIn(BaseModel):
    reason: str = Field(max_length=2000)


async def _kept_by(state, session, row: Evidence) -> str | None:
    """Why this file must stay (spec 4.3), in words; None: it may be deleted."""
    facts = await state.read_facts(state)
    try:
        days = checks.number(facts, "audit_retention")
    except (checks.Unread, TypeError, KeyError, AttributeError):  # a read that failed is words
        raise fail(
            503,
            "facts_unread",
            "The audit trail retention can't be read from the hub, so nothing was deleted.",
        ) from None
    for p in await session.scalars(select(Record).where(Record.kind == "audit-period")):
        f = p.fields
        if f["status"] != "closed" and f["from"] <= row.evidence_date.isoformat() <= f["to"]:
            return f"The audit period {f['title']!r} covers this file's date and isn't closed."
    if days == 0:
        return "The audit trail is kept for ever, so evidence is too."
    # the date is typed by the uploader, so a file also stays for as long as it was uploaded
    if max(row.evidence_date, row.added_at.date()) >= state.clock().date() - timedelta(days=days):
        return f"The audit trail retention of {days} days still covers this file's date."
    return None


@router.post("/evidence/{evidence_id}/delete", dependencies=WRITE, status_code=204)
async def delete_evidence(evidence_id: str, body: DeleteIn, request: Request) -> Response:
    require(request, "compliance", "admin")
    state = request.app.state
    reason = body.reason.strip()
    if not reason:
        raise fail(422, "no_reason", "Say why the file is deleted.")
    async with state.sessionmaker() as session:
        row = await session.get(Evidence, evidence_id)
        if row is None:
            raise fail(404, "not_found", "That file doesn't exist.")
        if why := await _kept_by(state, session, row):
            raise fail(409, "retained", why)

        async def work() -> None:
            await session.delete(row)
            await session.commit()

        details = {"id": row.id, "sha256": row.sha256, "reason": reason}
        await scan.audited(
            state,
            actor_of(request),
            "compliance_evidence_delete",
            "Evidence",
            row.name,
            details,
            work,
        )
    return Response(status_code=204)


# Coverage


async def period_of(session, period_id: str) -> tuple[Record, date, date]:
    row = await session.get(Record, period_id)
    if row is None or row.kind != "audit-period":
        raise fail(404, "not_found", "That audit period doesn't exist.")
    return row, date.fromisoformat(row.fields["from"]), date.fromisoformat(row.fields["to"])


def record_date(r: Record) -> date:
    """The day a record speaks of: its kind's first date field (not a due date), else when it
    was made."""
    for f in KINDS[r.kind].fields:
        if f.type == "date" and f.name not in ("due", "review_due") and f.name in r.fields:
            return date.fromisoformat(r.fields[f.name])
    return utc(r.created_at).date()


async def gather(session, start: date, end: date, facts: bool = True) -> dict:
    """What speaks for the period: files and records dated in it, scans run in it, and the policy
    version in force at its end."""
    files = await session.scalars(
        select(Evidence).where(Evidence.evidence_date.between(start, end))
    )
    rows = await session.scalars(select(Record).order_by(Record.created_at))
    asked = select(Scan).where(
        Scan.finished_at >= datetime.combine(start, time.min),
        Scan.finished_at <= datetime.combine(end, time.max),
    )  # the period in SQL: a year of scans is never loaded to keep a month
    if not facts:  # coverage counts results only; the export reads the facts
        asked = asked.options(defer(Scan.facts))
    scans = await session.scalars(asked.order_by(Scan.finished_at))
    versions = await session.scalars(select(PolicyVersion).order_by(PolicyVersion.version))
    in_force = {v.policy_id: v for v in versions if utc(v.published_at).date() <= end}
    docs, _ = await all_policies(session)
    return {
        "docs": docs,
        "evidence": files.all(),
        "records": [
            r
            for r in rows
            if r.kind not in ("audit-period", "soa") and start <= record_date(r) <= end
        ],
        "scans": [s for s in scans if start <= utc(s.finished_at).date() <= end],
        "policies": list(in_force.values()),
    }


@router.get("/coverage")
async def coverage(period: str, request: Request) -> dict:
    """Per control, what the period holds for it; a control with nothing is a gap."""
    async with request.app.state.sessionmaker() as session:
        row, start, end = await period_of(session, period)
        found = await gather(session, start, end, facts=False)
    counts = {c: {"files": 0, "records": 0, "scans": 0, "policies": 0} for c in sorted(CONTROL_IDS)}

    def add(controls, what: str) -> None:
        for c in set(controls) & CONTROL_IDS:
            counts[c][what] += 1

    for e in found["evidence"]:
        add(e.controls, "files")
    for r in found["records"]:
        add(KINDS[r.kind].controls, "records")
    for s in found["scans"]:  # a passed check is evidence; an open one is not
        add([c for r in s.results if r["status"] == "pass" for c in r["controls"]], "scans")
    for v in found["policies"]:
        add(found["docs"][v.policy_id].controls, "policies")
    return {"period": _record(row), "controls": counts}


# Reviews that are late


@dataclass
class LateReview:
    """A vendor or policy review past its date; `owner` and `owner_id` read like a task's."""

    key: str
    title: str
    due: date
    owner: str | None
    owner_id: str | None
    link: str


async def late_reviews(session, today: date) -> list[LateReview]:
    """Overdue vendor reviews and overdue policy reviews, oldest first."""
    out = []
    for r in await session.scalars(select(Record).where(Record.kind == "supplier")):
        due = r.fields.get("review_due")
        if due and due < today.isoformat():
            out.append(LateReview(f"review-vendor:{r.id}", f"Review vendor {r.fields['title']}",
                                  date.fromisoformat(due), r.fields.get("owner"), None,
                                  "#/compliance/records"))  # fmt: skip
    docs, rows = await all_policies(session)
    for row in rows.values():
        if row.review_due and row.review_due < today and row.id in docs:
            out.append(LateReview(f"review-policy:{row.id}", f"Review policy {docs[row.id].title}",
                                  row.review_due, row.owner, row.owner_id,
                                  f"#/compliance/policies/{row.id}"))  # fmt: skip
    return sorted(out, key=lambda x: x.due)


# My tasks


def mine_task(task: Task, who) -> bool:
    """The task is the signed-in person's: their id, or an old typed owner that is their name."""
    if task.owner_id:
        return task.owner_id == who.person
    return (task.owner or "").strip().casefold() in {
        n.casefold() for n in (who.name, who.email) if n
    }


@mine.get("")
async def my_tasks(request: Request) -> dict:
    who = identity_of(request)
    async with request.app.state.sessionmaker() as session:
        versions = await published(session)
        acks = {
            (a.item, a.version)
            for a in await session.scalars(select(Ack).where(Ack.person_id == who.id))
        }
        training = await session.scalars(select(Record).where(Record.kind == "training"))
        open_tasks = list(await session.scalars(select(Task).where(Task.done_at.is_(None))))
        await team.backfill(request.app.state, session, open_tasks, "tasks")
        docs, _ = await all_policies(session)
        return {
            "policies": [
                {
                    "id": doc.id,
                    "title": doc.title,
                    "version": v.version,
                    "body": v.body,
                    "accepted": (doc.id, v.version) in acks,
                }
                for doc in docs.values()
                if doc.id != DESCRIPTION.id and (v := versions.get(doc.id))
            ],
            "training": [
                {"id": r.id, **r.fields, "done": (f"training:{r.id}", 1) in acks} for r in training
            ],
            "tasks": [
                {
                    "id": t.id,
                    "title": t.title,
                    "due": t.due.isoformat() if t.due else None,
                    "check": t.check_id,
                    "target": t.target,
                }
                for t in open_tasks
                if mine_task(t, who)
            ],
            "late": [
                {"id": r.key, "title": r.title, "due": r.due.isoformat(), "link": r.link}
                for r in await late_reviews(session, request.app.state.clock().date())
                if mine_task(r, who)
            ],
        }


@mine.get("/channel")
async def reminder_channel(request: Request) -> dict:
    """Where reminders go besides the bell: the hub's default channel, when one is set. `known`
    is false when the hub can't say, so the page claims neither."""
    try:
        found = await request.app.state.hub.call("GET", "/internal/channels")
        name = next(
            (
                c["name"]
                for c in found["channels"]
                if c["id"] == found["default_id"] and c["kind"] != "omnikrux"
            ),
            None,
        )
    except (HubUnreachable, HubAnswered, KeyError, TypeError):
        return {"known": False, "channel": None}
    return {"known": True, "channel": name}


class AcceptIn(BaseModel):
    item: str = Field(max_length=100)  # a policy id, or "training:<record id>"
    version: int = Field(ge=1)


@mine.post("/accept", dependencies=WRITE, status_code=204)
async def accept(body: AcceptIn, request: Request) -> Response:
    state = request.app.state
    who = identity_of(request)
    if who.kind == "token":
        raise fail(403, "people_only", "Only a person accepts a policy or confirms training.")
    async with state.sessionmaker() as session:
        if body.item.startswith("training:"):
            row = await session.get(Record, body.item.removeprefix("training:"))
            title = row.fields["title"] if row and row.kind == "training" else None
            current = 1
        else:
            docs, _ = await all_policies(session)
            doc = None if body.item == DESCRIPTION.id else docs.get(body.item)
            v = (await published(session)).get(body.item)
            title, current = (doc.title, v.version) if doc and v else (None, 0)
        if title is None:
            raise fail(404, "not_found", "There is nothing like that to accept.")
        if body.version != current:
            raise fail(409, "new_version", "A newer version was published. Read it first.")
        if await session.get(Ack, (body.item, body.version, who.id)):
            return Response(status_code=204)

        async def work() -> None:
            session.add(
                Ack(item=body.item, version=body.version, person_id=who.id, person=who.name)
            )
            await session.commit()

        await scan.audited(
            state,
            actor_of(request),
            "compliance_accept",
            "Acceptance",
            title,
            {"item": body.item, "version": body.version},
            work,
        )
    return Response(status_code=204)
