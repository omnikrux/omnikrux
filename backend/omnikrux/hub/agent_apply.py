"""A person's own agent applies its draft without the click, once that person turned the
connection's "Ask me before applying changes" off in Settings (X172). The Assistant sends a draft
id and nothing else: the hub reads the draft from the Assistant, the change from the app's pack
and the switches from its own store, plans again and writes through the app's own route, as that
person's token, so the app checks their rights at the moment of the write."""

import re
from dataclasses import replace
from datetime import UTC, datetime
from typing import Any
from urllib.parse import urlencode

import aiohttp
from fastapi import APIRouter, Request
from pydantic import ValidationError

from omnikrux.appkit_args import args_problem
from omnikrux.appkit_assistant import PLACE, fill_path, pack_path, validate_pack
from omnikrux.hub.apps import AppDirectory, utcnow
from omnikrux.hub.internal import (
    ASSISTANT_SECONDS,
    _assistant_refused,
    _relay_error,
)
from omnikrux.hub.people.store import People
from omnikrux.joinkey import caller
from omnikrux.security.identity import HEADER as IDENTITY_HEADER
from omnikrux.security.identity import Identity, can

router = APIRouter(prefix="/internal", include_in_schema=False)

APPLY_LIMIT = 60  # applied changes per connection per hour; above it they wait for the click
_ID = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
WINDOW = "It waits for the person to review and apply it in the OmniKrux assistant window."
ASKS = (
    '"Ask me before applying changes" is on for this connection (Settings, the connection\'s'
    f" switch). {WINDOW}"
)
DELETES = f'It deletes something and "Ask me before deleting" is on. {WINDOW}'
PRODUCTION = (
    "This cluster is production, or OmniKrux does not know what it is. "
    "Apply it yourself in the assistant's window."
)
NEEDS_REASON = f"It needs a reason from the person. {WINDOW}"
SECOND = "A second person must approve it: the request was made, and it waits in Kubernetes."
APPROVAL = f"It needs a second person's approval. {WINDOW}"
NEEDS_PERSON = (
    "This change can give more rights or open something up, so it always needs the person. "
    f"{WINDOW}"
)
ASK_LABEL = "Ask for approval"  # the pipeline's label for a plan a second person approves


def _answer(outcome: str, message: str, made: dict | None = None) -> dict[str, Any]:
    return {"outcome": outcome, "message": message, **({"made": made} if made else {})}


def _said(answer: Any, status: int) -> str:
    """The app's own words for a refusal."""
    detail = answer.get("detail", answer) if isinstance(answer, dict) else answer
    if isinstance(detail, dict):
        detail = detail.get("message") or detail.get("detail")
    if isinstance(detail, list):  # a 422 from the app's model
        detail = " ".join(str(d.get("msg", d)) if isinstance(d, dict) else str(d) for d in detail)
    return str(detail)[:500] if detail else f"The app refused it ({status})."


def _made(answer: Any, fallback: str | None = None) -> dict | None:
    o = answer if isinstance(answer, dict) else {}
    made = {
        k: str(v)[:200]
        for k, v in (("id", o.get("id")), ("name", o.get("name") or o.get("title") or fallback))
        if isinstance(v, (str, int)) and str(v)
    }
    return made or None


def _when(value: Any) -> datetime | None:
    try:
        at = datetime.fromisoformat(str(value))
    except ValueError:
        return None
    return at if at.tzinfo else at.replace(tzinfo=UTC)


def _query(apply: Any) -> str:
    """A DELETE has no body: the plan's flat `apply` goes as the query string (as the window)."""
    if apply is None:
        return ""
    if not isinstance(apply, dict) or any(
        not isinstance(v, (str, int, float, bool)) for v in apply.values()
    ):
        raise ValueError("not flat")
    flat = {k: str(v).lower() if isinstance(v, bool) else str(v) for k, v in apply.items()}
    return f"?{urlencode(flat)}" if flat else ""


@router.post("/assistant-apply/{draft_id}")
async def agent_apply(draft_id: str, request: Request) -> dict[str, Any]:
    if caller(request) != "assistant":
        raise _assistant_refused("Only the Assistant calls this way.")
    if not _ID.fullmatch(draft_id):
        raise _relay_error(400, "bad_relay_path", "That is not a draft id.")
    people: People = request.app.state.people
    directory: AppDirectory = request.app.state.directory
    try:
        named = Identity.decode(request.headers.get(IDENTITY_HEADER) or "")
    except (ValueError, TypeError, KeyError, AttributeError):
        named = None
    if named is None or not named.ref:
        raise _relay_error(400, "bad_identity", "The caller's identity can't be read.")
    # The token as it is now, from the hub's own records: revoked, ended or a locked maker is None.
    who = await people.for_agent(named.ref)
    if who is None or who.id != named.id:
        raise _relay_error(401, "signed_out", "Sign in to continue.")
    if who.kind != "token":  # the window keeps its click
        raise _assistant_refused("Only a person's own agent applies changes by itself.")
    if not can(who, "assistant", "operator"):
        raise _assistant_refused("This connection can't make changes.")
    switches = await people.agent_switches(who.id)
    if switches is None:
        raise _relay_error(401, "signed_out", "Sign in to continue.")
    since, asks_delete = switches
    if since is None:
        return _answer("waits", ASKS)

    async def call(app, method: str, path: str, body: Any = None, extra=None) -> tuple[int, Any]:
        return await directory.relay(app, method, path, body, ASSISTANT_SECONDS, extra)

    assistant = directory.get("assistant")
    if assistant is None or assistant.state(directory.now()) != "running":
        raise _relay_error(503, "app_not_responding", "The assistant is not responding.")
    try:
        status, d = await call(assistant, "GET", f"/internal/hub/drafts/{draft_id}")
    except (aiohttp.ClientError, TimeoutError, ValueError):
        raise _relay_error(503, "app_not_responding", "The assistant is not responding.") from None
    if status != 200 or not isinstance(d, dict) or d.get("person") != who.person:
        return _answer("refused", "No such draft.")
    if d.get("token_id") != who.id:
        return _answer("refused", f"This draft was not made by this connection. {WINDOW}")
    if d.get("state") != "waiting":
        return _answer("refused", f"This draft is already {d.get('state')}.")
    made_at, ends = _when(d.get("created_at")), _when(d.get("expires_at"))
    if ends is None or ends <= utcnow():
        return _answer("refused", "This draft expired. Prepare it again.")
    if made_at is None or made_at < since:
        return _answer("waits", f"It was prepared while the person asked to apply it. {WINDOW}")

    app_id = str(d.get("app"))
    app = directory.get(app_id)
    if app_id in ("hub", "assistant") or app is None:
        return _answer("refused", "That app is not installed.")
    if app.state(directory.now()) != "running":
        return _answer("refused", f"{app.title} is not responding.")
    # Audited by the app as "token <connection> for <person>", with the person's rights there now.
    acting = await people.agent_acting(who.id)
    if acting is None:
        raise _relay_error(401, "signed_out", "Sign in to continue.")
    acting = replace(acting.for_app(app_id), ref=acting.ref)  # for_app drops the ref
    extra = {IDENTITY_HEADER: acting.encode()}
    args = d.get("args") if isinstance(d.get("args"), dict) else {}
    try:
        status, pack = await call(app, "GET", pack_path(app_id), None, extra)
        change = next(
            (c for c in validate_pack(pack).changes if c.kind == d.get("kind")), None
        ) if status == 200 and isinstance(pack, dict) else None  # fmt: skip
        if change is None:
            return _answer("refused", f"{app.title} no longer offers this change.")
        # the stored args against the pack again: for Kubernetes this ties `action` to the change
        if args_problem(change.args_schema.model_dump(by_alias=True), args, flat=False):
            return _answer("refused", f"This draft does not fit {app.title}'s change. {WINDOW}")
        if app_id == "kubernetes":
            return await _kubernetes(people, call, app, extra, d, args, change, asks_delete)
        if change.apply is None:
            return _answer("refused", f"This change can't be applied by itself. {WINDOW}")
        route = {"plan": change.plan.path, "method": change.apply.method, "path": change.apply.path}
        if d.get("route") != route:
            return _answer("refused", f"{app.title}'s change is not the one prepared. {WINDOW}")
        used = set(PLACE.findall(change.plan.path))
        plan_path = fill_path(app_id, change.plan.path, args)
        status, plan = await call(
            app, "POST", plan_path, {k: v for k, v in args.items() if k not in used}, extra
        )
        if status >= 400 or not isinstance(plan, dict):
            return _answer("refused", _said(plan, status))
        if blocked := plan.get("blocked"):
            text = " ".join(map(str, blocked)) if isinstance(blocked, list) else str(blocked)
            return _answer("waits", f"{text[:300]} {WINDOW}")
        # a DELETE always counts as deleting, so a pack that forgets the mark cannot slip past
        deletes = bool(
            change.destructive
            or change.apply.method == "DELETE"
            or d.get("destructive")
            or plan.get("confirm_text")
        )
        if asks_delete and deletes:
            return _answer("waits", DELETES)
        write = fill_path(app_id, change.apply.path, args)
        used = set(PLACE.findall(change.apply.path))
        body = plan.get("apply")
        if change.apply.method == "DELETE":
            write, body = write + _query(body), None
        elif body is None:
            body = {k: v for k, v in args.items() if k not in used}
    except ValidationError:
        return _answer("refused", f"{app.title}'s assistant pack is not valid.")
    except ValueError:  # a value that fills no path, or an `apply` that is not flat
        return _answer("refused", f"This change can't be applied by itself. {WINDOW}")
    except (aiohttp.ClientError, TimeoutError):
        return _answer("refused", f"{app.title} is not responding.")
    return await _write(people, call, app, extra, d, change.apply.method, write, body, deletes)


async def _write(
    people, call, app, extra, d, method, path, body, deletes, made=None, discard=None
) -> dict[str, Any]:
    """The one write, after the draft's one claim: a second call for it, one over the hourly
    limit, or one after the person turned asking back on, never reaches the app."""
    claimed = await people.claim_apply(d["id"], d["token_id"], app.id, APPLY_LIMIT, deletes=deletes)
    if claimed:
        if discard:  # a Kubernetes plan this call made is let go, not left holding a place
            await _discard(call, app, extra, discard)
        if claimed == "asks":
            return _answer("waits", DELETES if deletes else ASKS)
        if claimed == "busy":
            return _answer(
                "waits", f"This connection applied {APPLY_LIMIT} changes in the last hour. {WINDOW}"
            )
        return _answer("refused", "This draft is already being applied.")
    try:
        status, answer = await call(app, method, path, body, extra)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        status = None
    if status is None or status >= 500:  # it may have written: never told as not done
        await people.settle_apply(d["id"], "failed")
        return _answer("unknown", f"{app.title} did not answer.")
    if status >= 400:
        await people.settle_apply(d["id"], "refused")
        return _answer("refused", _said(answer, status))
    await people.settle_apply(d["id"], "applied")
    # the Kubernetes pipeline says whether it is done, started or only asked for
    ran = answer.get("outcome") if app.id == "kubernetes" and isinstance(answer, dict) else None
    if ran == "pending":
        return _answer("waits", SECOND)
    told = f"Applied: {d.get('title')}."
    if ran == "started":
        told = f"Started: {d.get('title')}. It is still running; check it in Kubernetes."
    return _answer("applied", told, _made(answer, made))


async def _kubernetes(people, call, app, extra, d, args, change, asks_delete) -> dict[str, Any]:
    """Through the action pipeline, as the window does: plan, then apply that plan once."""
    sent = {
        "action": args.get("action"),
        "target": args.get("target"),
        "params": args.get("params") or {},
        "origin": {"assistant_proposal": d["id"]},
    }
    status, plan = await call(app, "POST", "/api/actions/plan", sent, extra)
    if status >= 400 or not isinstance(plan, dict):
        return _answer("refused", _said(plan, status))
    plan_id = str(plan.get("plan_id") or "")
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}", plan_id):
        return _answer("refused", "Kubernetes did not plan it.")
    cluster = plan.get("cluster") if isinstance(plan.get("cluster"), dict) else {}
    confirm = plan.get("confirm_text")
    wait = None
    if plan.get("blocked"):
        wait = f"{' '.join(map(str, plan['blocked']))[:300]} {WINDOW}"
    elif cluster.get("environment") in (None, "production", "unknown"):
        wait = PRODUCTION
    elif plan.get("needs_reason"):
        wait = NEEDS_REASON
    elif plan.get("apply_label") == ASK_LABEL:
        wait = APPROVAL
    elif plan.get("needs_person") is not False:
        # (an older Kubernetes app sends no answer, and that asks too)
        wait = NEEDS_PERSON
    deletes = bool(change.destructive or d.get("destructive") or confirm)
    if not wait and asks_delete and deletes:
        wait = DELETES
    if wait:  # the review the window will make is its own; this one is let go
        await _discard(call, app, extra, f"/api/actions/{plan_id}")
        return _answer("waits", wait)
    target = args.get("target") if isinstance(args.get("target"), dict) else {}
    body = {"confirm_text": confirm} if confirm else {}
    return await _write(
        people, call, app, extra, d, "POST", f"/api/actions/{plan_id}/apply", body, deletes,
        made=target.get("name"), discard=f"/api/actions/{plan_id}",
    )  # fmt: skip


async def _discard(call, app, extra, path: str) -> None:
    try:
        await call(app, "DELETE", path, None, extra)
    except (aiohttp.ClientError, TimeoutError, ValueError):
        pass
