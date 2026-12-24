"""Who holds power in each cloud account, read only, for the Security app through the hub relay
(only Security may ask). Nothing is asked of a cloud here: the inventory sync keeps the facts
(AWS credential report and keys, GCP owners and service account keys, Azure role assignments).
A fact the sync could not read stays `null` ("not read", never false) and the check is named in
`not_checked`. A key id is its last 4 characters; no secret is ever kept or answered."""

import re

from fastapi import APIRouter
from sqlalchemy import select

from omnikrux.infra.models import Account, Coverage, Resource
from omnikrux.infra.routes import Session, iso

internal = APIRouter(prefix="/internal")

CAP = 2000  # principals in one answer, all accounts together, under the relay's size limit
PRINCIPALS = {  # resource type: principal kind
    "iam:user": "user", "iam.googleapis.com/ServiceAccount": "service_account",
    "entra:user": "user", "entra:group": "group",
    "entra:serviceprincipal": "service_principal", "entra:managedidentity": "managed_identity",
}  # fmt: skip
ROOT = "iam:root"
OWNERS = "iam.googleapis.com/ProjectOwners"
OWNER_KINDS = {"user": "user", "group": "group", "serviceAccount": "service_account"}
_AZURE_MFA = "Needs a Microsoft Entra ID licence, so it is not read."
_AZURE_GUESTS = "Guest users live in Microsoft Graph, which OmniKrux's Reader login can't read."


def _email(r: Resource) -> str | None:
    for value in (r.facts.get("email"), r.name, r.native_id.rsplit("/", 1)[-1]):
        if value and "@" in value:
            return value
    return None


def _not_read(rows: list[Coverage], service: str, why: str) -> dict | None:
    """The check is Not checked unless the sync wrote a coverage row for it and all read."""
    bad = next((c for c in rows if c.service == service and c.status != "read"), None)
    if bad:
        return {"reason": bad.message or why}
    return None if any(c.service == service for c in rows) else {"reason": why}


def _subscription_owner(role: str) -> bool:
    """Owner on a whole subscription (or a management group above it), not on one resource group."""
    where = role.removeprefix("Owner at ") if role.startswith("Owner at ") else ""
    return bool(
        re.fullmatch(
            r"/subscriptions/[^/]+|/providers/Microsoft\.Management/managementGroups/[^/]+", where
        )
    )


def _owners(r: Resource) -> list[dict]:
    """A project's owners, as principals; a group or a service account of another project too."""
    return [
        {"id": f"{r.id}#{o['email']}", "kind": OWNER_KINDS[o["kind"]], "name": o["email"],
         "email": o["email"], "console": None, "mfa": None, "admin": True, "owner": True,
         "guest": None, "last_used": None, "keys": []}
        for o in r.facts.get("owners") or []
    ]  # fmt: skip


def _principal(r: Resource, provider: str) -> dict:
    i = r.facts.get("identity") or {}
    roles = str(r.cells.get("roles") or "")
    owner = bool(i.get("owner")) or any(_subscription_owner(x) for x in roles.split("; "))
    keys = i.get("keys")
    return {
        "id": r.id, "kind": PRINCIPALS[r.type], "name": r.name, "email": _email(r),
        "console": i.get("console"), "mfa": i.get("mfa"),
        "admin": bool(i.get("admin")) or (provider == "azure" and owner), "owner": owner,
        "guest": None, "last_used": i.get("last_used"),
        "keys": [
            {"hint": str(k["hint"])[-4:], "created": k["created"], "last_used": k["last_used"],
             "active": bool(k["active"])}
            for k in keys or []
        ],
    }  # fmt: skip


@internal.get("/identity")
async def identity(session: Session) -> dict:
    accounts = list(await session.scalars(select(Account).order_by(Account.name, Account.id)))
    rows = list(await session.scalars(
        select(Resource)
        .where(Resource.type.in_([*PRINCIPALS, OWNERS]), Resource.ownership != "cloud_made")
        .order_by(Resource.account_id, Resource.name, Resource.id)
    ))  # fmt: skip
    roots = list(await session.scalars(select(Resource).where(Resource.type == ROOT)))
    coverage: dict[str, list[Coverage]] = {}
    for c in await session.scalars(select(Coverage)):
        coverage.setdefault(c.account_id, []).append(c)
    by: dict[str, list[Resource]] = {}
    for r in rows:
        by.setdefault(r.account_id, []).append(r)
    root_of = {r.account_id: r.facts.get("identity") or {} for r in roots}
    left, over = CAP, False
    out = []
    for a in accounts:
        base = {"account_id": a.id, "provider": a.provider, "name": a.name,
                "read_at": iso(a.updated_at), "root": None, "principals": [],
                "not_checked": []}  # fmt: skip
        if a.provider not in ("aws", "gcp", "azure"):
            out.append(base | {"read": False,
                               "reason": f"Identity is not read for {a.provider} yet."})  # fmt: skip
            continue
        if a.error:
            out.append(base | {"read": False, "reason": a.error.get("message") or "Not read."})
            continue
        cov, missing = coverage.get(a.id, []), []
        if a.provider == "aws":
            rep = "The IAM credential report could not be read. Grant ReadOnlyAccess."
            bad = _not_read(cov, "iam-credentials", rep)
            if bad is None and a.id in root_of:
                root = root_of[a.id]
                base["root"] = {"last_used": root.get("last_used"), "mfa": root.get("mfa"),
                                "keys": int(root.get("keys") or 0)}  # fmt: skip
            else:
                bad = bad or {"reason": rep}
                missing += [{"check": c, **bad} for c in ("root", "mfa", "key_age", "key_use")]
        elif a.provider == "gcp":
            for service, checks in (("iam-keys", ("key_age", "key_use")), ("iam-owners", ("owners",))):  # fmt: skip
                if bad := _not_read(cov, service, "Not read: grant Security Reviewer."):
                    missing += [{"check": c, **bad} for c in checks]
            missing.append({"check": "key_use", "reason": "Google does not say when a key was used."})  # fmt: skip
            missing = list({m["check"]: m for m in missing}.values())
        else:
            if bad := _not_read(cov, "iam", "Role assignments were not read."):
                missing.append({"check": "owners", **bad})
            missing += [{"check": "mfa", "reason": _AZURE_MFA},
                        {"check": "guests", "reason": _AZURE_GUESTS}]  # fmt: skip
        principals = [
            p for r in by.get(a.id, [])
            for p in (_owners(r) if r.type == OWNERS else [_principal(r, a.provider)])
        ]  # fmt: skip
        kept = principals[:left]
        over, left = over or len(kept) < len(principals), left - len(kept)
        out.append(base | {"read": True, "reason": None, "not_checked": missing,
                           "principals": kept})  # fmt: skip
    return {"accounts": out, "truncated": over}
