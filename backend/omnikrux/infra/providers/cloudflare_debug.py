"""Cloudflare's free audit log, for the drift watcher: the account's successful writes."""

from datetime import datetime

from omnikrux.infra.providers.base import Ctx, parse_time
from omnikrux.infra.providers.cloudflare import _CLOUD, READ_AUDIT

AUDIT_PAGES = 10  # more than this many pages in one read and the watcher checks everything
PER_PAGE = 100


async def writes(
    ctx: Ctx, accounts: list[str], since: datetime, until: datetime
) -> tuple[list[tuple[datetime, list[str]]], bool]:
    """The successful writes of each account, as (when, [names the resource may be held as]),
    and whether an account had more than AUDIT_PAGES pages."""
    found, cut = [], False
    for account in accounts:
        base = (f"{ctx.endpoints.url('cloudflare_api')}/accounts/{account}/audit_logs"
                f"?since={since:%Y-%m-%dT%H:%M:%SZ}&before={until:%Y-%m-%dT%H:%M:%SZ}"
                f"&per_page={PER_PAGE}")  # fmt: skip
        for page in range(1, AUDIT_PAGES + 1):
            creds = await ctx.creds()
            reply = await ctx.http.json(
                "GET",
                f"{base}&page={page}",
                cloud=_CLOUD,
                action=f"read the audit log (token permission {READ_AUDIT})",
                headers={"Authorization": f"Bearer {creds['token']}"},
            )
            for e in reply.get("result") or []:
                what, how = e.get("action") or {}, e.get("resource") or {}
                at, rid = parse_time(e.get("when")), str(how.get("id") or "")
                zone = str((e.get("zone") or {}).get("id") or "")
                done = what.get("result") in (True, "success")
                if not (at and rid and done) or what.get("type") == "view":
                    continue
                names = [rid, f"zones/{rid}", f"zones/{zone}/records/{rid}",
                         f"zones/{zone}/certificate_packs/{rid}"]  # fmt: skip
                found.append((at, names + ([zone, f"zones/{zone}"] if zone else [])))
            if len(reply.get("result") or []) < PER_PAGE:  # the log may not say how many pages
                break
        else:
            cut = True
    return found, cut
