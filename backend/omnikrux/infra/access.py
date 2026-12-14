"""Who reaches each cloud account, read only, for the Compliance Access area through the hub relay:
the IAM principals the inventory already lists. Nothing new is asked of any cloud. And, for the
Compliance change checks, each environment's second-approver policy and the applied plans."""

from datetime import UTC, datetime

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field
from sqlalchemy import select

from omnikrux.infra.models import Account, Environment, Plan, Resource
from omnikrux.infra.routes import Session, iso
from omnikrux.security import compliance

internal = APIRouter(prefix="/internal")

CAP = 2000  # principals in one answer, all accounts together: well under the relay's 1.5 MB
# Each principal type and whether it is a person by default (else a service identity).
PRINCIPALS = {"iam:user": True, "iam:role": False, "iam.googleapis.com/ServiceAccount": False}
# shortcut: only AWS and Google Cloud inventories list IAM principals; Azure, OCI and the rest
# say "IAM not read yet" until their inventory reads principals (no new paid API for it).
READS_IAM = {"aws", "gcp"}


def _email(r: Resource) -> str | None:
    for value in (r.name, r.native_id.rsplit("/", 1)[-1]):
        if "@" in value:
            return value
    return None


@internal.get("/access")
async def access(session: Session) -> dict:
    """Each account's IAM principals, cloud-made ones (such as service-linked roles) left out."""
    accounts = list(await session.scalars(select(Account).order_by(Account.name, Account.id)))
    rows = list(await session.scalars(
        select(Resource)
        .where(Resource.type.in_(PRINCIPALS), Resource.ownership != "cloud_made")
        .order_by(Resource.account_id, Resource.name, Resource.id)
        .limit(CAP + 1)
    ))  # fmt: skip
    by: dict[str, list[dict]] = {}
    for r in rows[:CAP]:
        by.setdefault(r.account_id, []).append({
            "id": r.id, "native_id": r.native_id, "name": r.name, "type": r.type,
            "person": PRINCIPALS[r.type], "email": _email(r), "last_seen": iso(r.last_seen),
        })  # fmt: skip
    return {
        "accounts": [
            {
                "id": a.id,
                "name": a.name,
                "provider": a.provider,
                "updated_at": iso(a.updated_at),
                "error": (a.error or {}).get("message"),
                "iam": a.provider in READS_IAM,
                "principals": by.get(a.id, []) if a.provider in READS_IAM else [],
            }
            for a in accounts
        ],
        "truncated": len(rows) > CAP,
    }


class EvidenceIn(BaseModel):
    plans: list[str] = Field(default_factory=list, max_length=3000)  # the hub's CHANGES_CAP


@internal.post("/evidence")
async def evidence(body: EvidenceIn, request: Request, session: Session) -> dict:
    """Each environment, whether it is protected (production) and whether an apply to it waits
    for a second person (`approvals.mode` for a person signed in the usual way), and of each
    asked plan: its environment, status, apply record and approval."""
    try:
        on = await compliance.is_on(request.app.state)
    except HTTPException as exc:  # the hub can't say whether compliance mode is on
        return {"error": exc.detail["message"] if isinstance(exc.detail, dict) else str(exc.detail)}
    e = Environment
    rows = await session.execute(
        select(e.id, e.service, e.name, e.protected).order_by(e.service, e.name)
    )
    plans = await session.execute(
        select(Plan.id, Plan.environment_id, Plan.status, Plan.audit_id, Plan.approval).where(
            Plan.id.in_(body.plans)
        )
    )
    return {
        "read_at": datetime.now(UTC).isoformat(),
        "environments": [
            {"id": r.id, "label": f"{r.service}/{r.name}", "protected": r.protected,
             "second_approver": r.protected and on}
            for r in rows
        ],
        "plans": {
            p.id: {"environment_id": p.environment_id, "status": p.status, "audit_id": p.audit_id,
                   "decision": (p.approval or {}).get("decision"),
                   "break_glass": bool((p.approval or {}).get("break_glass"))}
            for p in plans
        },
    }  # fmt: skip
