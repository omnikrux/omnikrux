"""The Access area's routes: who reaches what (Auditor or Admin), the Admins' links and cluster
prefixes, and access reviews (Operator starts one, the reviewer decides each item in My tasks).
Compliance never changes RBAC, IAM or the identity provider: each item says where it is removed."""

from typing import Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select

from omnikrux.audit.store import actor_of
from omnikrux.compliance import access, scan
from omnikrux.compliance.isms import a_member
from omnikrux.compliance.models import AccessState, Link, Review, ReviewItem, utc
from omnikrux.compliance.router import WRITE, fail, refuse_cross_origin
from omnikrux.security.identity import can, identity_of, role_check
from omnikrux.team import resolve

LINKS = "/api/compliance/access/links"
# GET needs more than Viewer here: each route asks for its own role below.
router = APIRouter(
    prefix="/api/compliance/access",
    dependencies=[
        Depends(refuse_cross_origin),
        Depends(role_check("compliance", admin=frozenset({LINKS, "/api/compliance/access/prefixes/{cluster_id}"}))),
    ],
)  # fmt: skip
mine = APIRouter(
    prefix="/api/compliance/me/reviews",
    dependencies=[Depends(refuse_cross_origin), Depends(a_member)],
)


def _may(
    request: Request,
    *roles: str,
    say: str = "The Access area needs Auditor or Admin on Compliance.",
) -> None:
    who = identity_of(request)
    if not any(can(who, "compliance", r) for r in roles):
        raise fail(403, "forbidden", say)


async def _now_view(request: Request) -> tuple[dict, dict]:
    state = request.app.state
    async with state.sessionmaker() as session:
        held = await access.stored(session)
    return access.view(held["read"], held["links"], held["prefixes"], state.clock()), held


def _public(v: dict) -> dict:
    return {k: x for k, x in v.items() if not k.startswith("_")}


def _review(r: Review, items: list[ReviewItem]) -> dict:
    own = [i for i in items if i.review_id == r.id]
    return {
        "id": r.id, "area": r.area, "area_name": r.area_name, "reviewer": r.reviewer,
        "started_at": utc(r.started_at).isoformat(), "started_by": r.started_by,
        "closed_at": utc(r.closed_at).isoformat() if r.closed_at else None, "cancelled": r.cancelled,
        "items": len(own), "decided": sum(bool(i.decision) for i in own),
        "removed": sum(i.decision == "remove" for i in own),
        "gone": sum(bool(i.gone_at) for i in own),
    }  # fmt: skip


def _item(i: ReviewItem) -> dict:
    return {
        "key": i.key, "row": i.row, "decision": i.decision, "reason": i.reason,
        "decided_at": utc(i.decided_at).isoformat() if i.decided_at else None,
        "decided_by": i.decided_by, "gone_at": utc(i.gone_at).isoformat() if i.gone_at else None,
        "decider": i.decider,
    }  # fmt: skip


def _caller(request: Request) -> set[str]:
    """The ids `access.about` uses, for the person signed in."""
    who = identity_of(request)
    return {f"u:{who.id}"} | ({who.email.casefold()} if who.email else set())


def _routed_to(i: ReviewItem, request: Request) -> bool:
    """An item about the reviewer's own access, routed to this caller, who is not concerned by it.
    Never the break-glass account: it carries no email, so who is behind it is not known."""
    if identity_of(request).method == "break_glass":
        return False
    if not i.decider or _caller(request) & set(i.not_by or ()):
        return False
    if i.decider == "admin":
        return can(identity_of(request), "compliance", "admin")
    return i.decider == _email(request)


async def _all_items(session) -> list[ReviewItem]:
    return list(await session.scalars(select(ReviewItem)))


@router.get("")
async def who_reaches_what(request: Request) -> dict:
    _may(request, "auditor")
    v, _ = await _now_view(request)
    shown = _public(v)
    await access.mark_removed(request.app.state, shown)
    return shown


@router.get("/people")
async def find_people(request: Request, q: str = "") -> list[dict]:
    """Whom an Admin may link a subject to: up to 20 people by name or email."""
    _may(request, "auditor")
    _, held = await _now_view(request)
    if not held["read"] or len(q.strip()) < 2:
        return []
    people = access.People(held["read"].get("hub") or {}, request.app.state.clock())
    needle = q.strip().casefold()
    found = [p for p in people.by.values()
             if needle in p["name"].casefold() or needle in (p["email"] or "").casefold()]  # fmt: skip
    return [{k: p[k] for k in ("key", "name", "email", "status")} for p in found[:20]]


class LinkIn(BaseModel):
    area: str = Field(max_length=200)  # an area id, or "people" to mark a person kept on purpose
    subject: str = Field(max_length=500)  # a row's subject id, or a person key for "people"
    person: str | None = Field(default=None, max_length=200)
    service: bool = False
    owner: str | None = Field(default=None, max_length=200)
    owner_id: str | None = Field(
        default=None, max_length=64
    )  # a person: the server writes the name
    reason: str = Field(min_length=3, max_length=500)

    @model_validator(mode="after")
    def one_of(self):
        if self.area == "people":
            if self.person or self.service:
                raise ValueError("A person is marked, not linked.")
        elif self.service == bool(self.person):
            raise ValueError("Link to one person, or mark a service identity.")
        if self.service and not ((self.owner or "").strip() or self.owner_id):
            raise ValueError("A service identity needs an owner.")
        return self


async def _relink(
    session, held: dict, links: list[Link], area: str, subject: str | None, now
) -> tuple[list[str], list[str]]:
    """After a hand link or a cluster prefix changes: whom each open review's undecided or
    self-decided item about this subject (None: every subject of the area) is about, and who
    decides it. Nobody decides their own access: an item that
    becomes the reviewer's own goes to an Admin, and a decision its decider made on their own
    access is cleared. Returns the "<review>/<item>" keys changed, and those of them nobody may
    decide now (every Admin is concerned: the review can only be cancelled)."""
    v = access.view(held["read"], links, held["prefixes"], now)
    rows = [r for r in v["_rows"] if r["area"] == area]
    hit = {r["key"]: r for r in rows if (subject is None or r["subject"].get("id") == subject) and not r["key"].startswith("m:")}  # fmt: skip
    going = {r.id: r for r in held["reviews"] if not r.closed_at and r.area == area}
    if not hit or not going:
        return [], []
    people = access.People(held["read"].get("hub") or {}, now)
    about = access.about(rows, people)
    admins = access.deciders(held["read"].get("hub") or {}, people, access.kept_people(v))
    items = await session.scalars(
        select(ReviewItem).where(
            ReviewItem.review_id.in_(list(going)), ReviewItem.key.in_(list(hit))
        )
    )
    changed, stuck = [], []
    for i in items:
        if i.not_by is None or i.gone_at:
            continue
        before = (i.decider, i.decision, i.not_by, i.row)
        concerned, own = about[i.key], access.ids_of(people, going[i.review_id].reviewer)
        if i.decider is None:
            was = own  # the reviewer
        else:
            was = set() if i.decider == "admin" else access.ids_of(people, i.decider)
        # shortcut: a decider with no email is not recognised here, add their user id to items if Admins without email become common
        who = access.ids_of(people, i.decided_by) if i.decided_by else set()
        if i.decision and (was | who) & concerned:  # they decided their own access
            i.decision = i.reason = i.decided_at = i.decided_by = None
        if not i.decision and not concerned & own:
            i.decider = None
        elif not i.decision and (i.decider is None or was & concerned):
            i.decider = "admin"
        i.not_by = sorted(concerned)
        keys = ("person", "match", "link", "service", "owner", "members")
        i.row = i.row | {k: hit[i.key].get(k) for k in keys if k in hit[i.key] or k in i.row}
        if (i.decider, i.decision, i.not_by, i.row) != before:
            changed.append(f"{i.review_id}/{i.key}")
            if i.decider == "admin" and not i.decision and all(a & concerned for a in admins):
                stuck.append(f"{i.review_id}/{i.key}")
    return changed, stuck


@router.post("/links", dependencies=WRITE, status_code=204)
async def link(body: LinkIn, request: Request) -> Response:
    """An Admin links a subject the read could not match to a person, marks it a service identity
    with its owner, or marks a person as kept outside the directory on purpose. Audited. The open
    reviews of its area follow the link (`_relink`)."""
    state = request.app.state
    v, held = await _now_view(request)
    if not held["read"]:
        raise fail(409, "not_read", "Run the scan first: who reaches what was not read yet.")
    people = access.People(held["read"].get("hub") or {}, state.clock())
    if body.area == "people":
        if body.subject not in people.by:
            raise fail(404, "not_found", "That person is not in the latest read.")
    elif not any(
        r["area"] == body.area and r["subject"].get("id") == body.subject for r in v["_rows"]
    ):
        raise fail(404, "not_found", "That subject is not in the latest read.")
    if body.person and body.person not in people.by:
        raise fail(404, "not_found", "That person is not in the latest read.")
    actor = actor_of(request)
    owner = (body.owner or "").strip() or None
    if (
        body.owner_id
    ):  # shortcut: the link keeps the name only, as before; the id is checked, not kept
        owner = (await resolve(state.hub, body.owner_id))[1]
    made = Link(area=body.area, subject=body.subject, person=body.person, service=body.service,
                owner=owner, reason=body.reason.strip(), at=state.clock(), by=actor)  # fmt: skip
    links = [lk for lk in held["links"] if (lk.area, lk.subject) != (body.area, body.subject)]
    async with state.sessionmaker() as session:
        moved, stuck = await _relink(session, held, [*links, made], body.area, body.subject, state.clock())  # fmt: skip

        async def work() -> None:
            await session.merge(made)
            await session.commit()

        await scan.audited(state, actor, "compliance_access_link", "Access", body.subject,
                           body.model_dump() | {"reviews": moved, "nobody_decides": stuck}, work)  # fmt: skip
    return Response(status_code=204)


@router.delete("/links", dependencies=WRITE, status_code=204)
async def unlink(area: str, subject: str, request: Request) -> Response:
    """An Admin undoes a link or a mark: the subject is matched by the read alone again, and the
    open reviews of its area follow. Audited, with the link it removed."""
    state = request.app.state
    _, held = await _now_view(request)
    gone = next((lk for lk in held["links"] if (lk.area, lk.subject) == (area, subject)), None)
    if gone is None:
        raise fail(404, "not_found", "That subject has no link.")
    actor = actor_of(request)
    links = [lk for lk in held["links"] if lk is not gone]
    async with state.sessionmaker() as session:
        moved, stuck = (
            await _relink(session, held, links, area, subject, state.clock())
            if held["read"]
            else ([], [])
        )

        async def work() -> None:
            await session.delete(await session.merge(gone))
            await session.commit()

        details = {"area": area, "subject": subject, "person": gone.person, "service": gone.service,
                   "owner": gone.owner, "reason": gone.reason, "by": gone.by, "reviews": moved,
                   "nobody_decides": stuck}  # fmt: skip
        await scan.audited(
            state, actor, "compliance_access_unlink", "Access", subject, details, work
        )
    return Response(status_code=204)


class PrefixIn(BaseModel):
    prefix: str = Field(default="", max_length=100)


@router.put("/prefixes/{cluster_id}", dependencies=WRITE, status_code=204)
async def set_prefix(cluster_id: str, body: PrefixIn, request: Request) -> Response:
    """The cluster's own OIDC username and group prefix (as set on its API server), stripped
    before matching; never guessed.
    shortcut: one prefix for users and groups, split it when a cluster sets them apart."""
    state = request.app.state
    v, held = await _now_view(request)
    if cluster_id not in ((held["read"] or {}).get("clusters") or {}):
        raise fail(404, "not_found", "That cluster is not in the latest read.")
    area = f"cluster:{cluster_id}"
    # open items follow the prefix only from a whole read: a part missing would unmatch people
    if any(r.area == area and not r.closed_at for r in held["reviews"]) and not (
        access.whole(v, area) and access.whole(v, "omnikrux")
    ):
        say = "This cluster has a review going and was not read whole: run the scan first."
        raise fail(409, "not_whole", say)
    actor = actor_of(request)
    made = AccessState(
        key=f"prefix:{cluster_id}", value={"prefix": body.prefix}, at=state.clock(), by=actor
    )
    async with state.sessionmaker() as session:
        then = held | {"prefixes": held["prefixes"] | {cluster_id: body.prefix}}
        moved, stuck = await _relink(session, then, held["links"], area, None, state.clock())  # fmt: skip

        async def work() -> None:
            await session.merge(made)
            await session.commit()

        await scan.audited(state, actor, "compliance_access_prefix", "Cluster", cluster_id,
                           {"prefix": body.prefix, "reviews": moved[:50], "moved": len(moved),
                            "nobody_decides": stuck[:50], "stuck": len(stuck)}, work)  # fmt: skip
    return Response(status_code=204)


@router.get("/reviews")
async def reviews(request: Request) -> dict:
    _may(request, "auditor", "operator")
    v, held = await _now_view(request)
    async with request.app.state.sessionmaker() as session:
        items = await _all_items(session)
    areas = [{"id": a["id"], "name": a["name"], "kind": a["kind"], "items": sum(r["area"] == a["id"] for r in v["_rows"]),
              "whole": access.whole(v, a["id"])} for a in v["areas"] if a["id"] != "cloud"]  # fmt: skip
    return {"areas": areas, "reviews": [_review(r, items) for r in reversed(held["reviews"])]}


@router.get("/reviews/{review_id}")
async def review(review_id: str, request: Request) -> dict:
    _may(request, "auditor")  # its rows say who reaches what
    async with request.app.state.sessionmaker() as session:
        found = await session.get(Review, review_id)
        if found is None:
            raise fail(404, "not_found", "That review doesn't exist.")
        items = list(
            await session.scalars(select(ReviewItem).where(ReviewItem.review_id == review_id))
        )
    out = _review(found, items) | {"rows": [_item(i) for i in items]}
    await access.mark_removed(request.app.state, out)
    return out


class ReviewIn(BaseModel):
    area: str = Field(max_length=200)
    reviewer: str = Field(min_length=3, max_length=200)  # an email, one person in the latest read


@router.post("/reviews", dependencies=WRITE, status_code=201)
async def start_review(body: ReviewIn, request: Request) -> dict:
    """An Operator starts a review of one area: every grant in it, as the latest read has it."""
    state = request.app.state
    v, held = await _now_view(request)
    area = next((a for a in v["areas"] if a["id"] == body.area and a["id"] != "cloud"), None)
    if area is None:
        raise fail(404, "not_found", "That area is not in the latest read.")
    if not access.whole(v, area["id"]):
        raise fail(
            409, "not_whole", "This area was not read whole and current: run the scan first."
        )
    if any(r.area == area["id"] and not r.closed_at for r in held["reviews"]):
        raise fail(409, "open", "This area already has a review going.")
    rows = [r for r in v["_rows"] if r["area"] == area["id"]]
    if not rows:
        raise fail(409, "empty", "Nobody holds a grant here, so there is nothing to review.")
    people = access.People(held["read"].get("hub") or {}, state.clock())
    reviewer = people.email.get(body.reviewer.strip().casefold())
    if reviewer is None:
        raise fail(
            422,
            "reviewer_unknown",
            "Name the reviewer by their email, as a person OmniKrux knew at the last scan. Someone added since needs a new scan first.",
        )
    if people.by[reviewer]["email"].casefold() == _email(request):  # they would read every row
        _may(request, "auditor", say="Only an Auditor or Admin can review an area themself.")
    actor = actor_of(request)
    found = Review(id=scan.new_id("rev"), area=area["id"], area_name=area["name"],
                   reviewer=people.by[reviewer]["email"], started_by=actor)  # fmt: skip
    # Nobody decides their own access: such an item goes to the starter, or to any Admin when
    # the starter is the reviewer, has no email (a token) or is concerned by it too. A subject
    # matched to nobody stays with the reviewer, shown as not matched, until an Admin links it.
    about, own = access.about(rows, people), access.ids(people, reviewer)
    starter_key = people.email.get(_email(request))
    starter = _caller(request) | (access.ids(people, starter_key) if starter_key else set())
    by_starter = identity_of(request).kind == "user" and _email(request) and not starter & own
    made = []
    for r in rows:
        concerned = about[r["key"]]
        decider = None
        if concerned & own:
            decider = _email(request) if by_starter and not starter & concerned else "admin"
        made.append(ReviewItem(review_id=found.id, key=r["key"], row=r, decider=decider,
                               not_by=sorted(concerned)))  # fmt: skip

    admins = access.deciders(held["read"].get("hub") or {}, people, access.kept_people(v))
    stuck = next((i for i in made if i.decider == "admin" and all(a & set(i.not_by) for a in admins)), None)  # fmt: skip
    if stuck:
        raise fail(409, "nobody_decides",
                   f"Nobody may decide {stuck.row['subject']['name']}, {stuck.row['what']}: it is "
                   "the reviewer's own access and about every Admin on Compliance too. Give Admin "
                   "on Compliance to someone it is not about, then start again.")  # fmt: skip

    async def work() -> None:
        async with state.sessionmaker() as session:
            session.add(found)
            session.add_all(made)
            await session.commit()

    details = {"id": found.id, "area": area["id"], "reviewer": found.reviewer, "items": len(made),
               "own_access": {i.key: i.decider for i in made if i.decider}}  # fmt: skip
    await scan.audited(
        state, actor, "compliance_review_start", "Access review", area["name"], details, work
    )
    return _review(found, made)


class CancelIn(BaseModel):
    reason: str = Field(min_length=3, max_length=500)


@router.post("/reviews/{review_id}/cancel", dependencies=WRITE, status_code=204)
async def cancel_review(review_id: str, body: CancelIn, request: Request) -> Response:
    """An Operator ends a review that can't finish (the reviewer left). It never counts. Audited."""
    state = request.app.state
    actor = actor_of(request)
    async with state.sessionmaker() as session:
        found = await session.get(Review, review_id)
        if found is None:
            raise fail(404, "not_found", "That review doesn't exist.")
        if found.closed_at:
            raise fail(409, "closed", "That review is finished.")

        async def work() -> None:
            found.closed_at, found.cancelled = state.clock(), True
            await session.commit()

        details = {"id": review_id, "reviewer": found.reviewer, "reason": body.reason.strip()}
        await scan.audited(
            state,
            actor,
            "compliance_review_cancel",
            "Access review",
            found.area_name,
            details,
            work,
        )
    return Response(status_code=204)


def _email(request: Request) -> str:
    return (identity_of(request).email or "").casefold()


@mine.get("")
async def my_reviews(request: Request) -> list[dict]:
    """The open reviews this person reviews (by their email), with every item, `mine` on the
    ones they decide; and the reviews with an item about the reviewer's own access routed to
    them, with only those items."""
    email = _email(request)
    async with request.app.state.sessionmaker() as session:
        open_ = list(await session.scalars(select(Review).where(Review.closed_at.is_(None))))
        items = list(
            await session.scalars(
                select(ReviewItem).where(ReviewItem.review_id.in_([r.id for r in open_]))
            )
        )
    out = []
    for r in open_:
        own = [i for i in items if i.review_id == r.id]
        if email and r.reviewer.casefold() == email:
            rows = [_item(i) | {"mine": not i.decider} for i in own]
        else:  # a routed decider sees and counts only the items routed to them
            own = [i for i in own if _routed_to(i, request)]
            rows = [_item(i) | {"mine": True} for i in own]
        if rows:
            out.append(_review(r, own) | {"rows": rows})
    return out


class DecideIn(BaseModel):
    key: str = Field(max_length=600)
    decision: Literal["keep", "remove"]
    reason: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def why_removed(self):
        if self.decision == "remove" and len((self.reason or "").strip()) < 3:
            raise ValueError("Say why it is removed.")
        return self


@mine.post("/{review_id}/decide", dependencies=WRITE, status_code=204)
async def decide(review_id: str, body: DecideIn, request: Request) -> Response:
    """The reviewer keeps or removes one item. A removal counts once a later read shows it gone;
    the review closes when every item is decided and every removal is gone."""
    state = request.app.state
    who = identity_of(request)
    if who.kind == "token":
        raise fail(403, "people_only", "Only a person reviews access.")
    actor = actor_of(request)
    async with state.sessionmaker() as session:
        found = await session.get(Review, review_id)
        item = found and await session.get(ReviewItem, (review_id, body.key))
        reviewer = (
            found is not None
            and bool(_email(request))
            and found.reviewer.casefold() == _email(request)
        )
        if found is None or not (reviewer or (item and _routed_to(item, request))):
            raise fail(404, "not_found", "That review is not yours.")
        if found.closed_at:
            raise fail(409, "closed", "That review is finished.")
        if item is None:
            raise fail(404, "not_found", "That item is not in this review.")
        if item.not_by is None:  # started before own-access routing (g0005)
            raise fail(409, "started_before", "This review started before own access was routed: "
                       "cancel it and start it again.")  # fmt: skip
        mine = _caller(request) & set(item.not_by)  # also covers a reviewer `about` missed
        if mine or item.decider and not _routed_to(item, request):
            to = "an Admin on Compliance" if item.decider == "admin" else item.decider
            say = f"This is your own access: {to} decides it." if to else "This is your own access."
            raise fail(403, "own_access", say)
        if item.gone_at:
            raise fail(409, "gone", "That grant was already removed.")
        if body.decision == "remove" and item.row.get("revoke", {}).get("kind") == "none":
            raise fail(409, "always_there", "The break-glass account can't be removed: keep it.")

        async def work() -> None:
            # the email, so a later link can tell whose decision it was
            item.decision, item.decided_at = body.decision, state.clock()
            item.decided_by = _email(request) or actor
            item.reason = (body.reason or "").strip() or None
            await session.flush()
            await access.close_done(session, state.clock())
            await session.commit()

        details = {"review": review_id, "key": body.key, "decision": body.decision, "reason": body.reason,
                   "what": item.row.get("what"), "subject": item.row.get("subject"),
                   "decider": item.decider or "reviewer"}  # fmt: skip
        await scan.audited(
            state,
            actor,
            "compliance_review_decide",
            "Access review",
            found.area_name,
            details,
            work,
        )
    return Response(status_code=204)
