"""Who reaches each cloud account, read only, for the Compliance Access area through the hub relay:
the IAM principals the inventory already lists. Nothing new is asked of any cloud."""

from fastapi import APIRouter
from sqlalchemy import select

from omnikrux.infra.models import Account, Resource
from omnikrux.infra.routes import Session, iso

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
