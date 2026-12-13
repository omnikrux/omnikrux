"""Cloudflare reader: the account's zones with their DNS records, DNSSEC state and advanced
certificate packs, and its R2 buckets, with the account's API token. The hub lends the token per
read and it only ever goes into a request header."""

from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers.base import (
    Collected,
    Ctx,
    Detail,
    Found,
    Stored,
    backoff,
    fields_from,
    parse_time,
)

_CLOUD = "Cloudflare"
PAGES = 200  # a runaway list stops here rather than looping
# the zone's own name servers come and go with the zone
_OWN = ("NS",)
# R2 lists one jurisdiction at a time, chosen by a request header (none for the default one)
_JURISDICTIONS = ("default", "eu", "fedramp")
READ_ZONES = "Zone: Read"
READ_DNS = "DNS: Read"
READ_CERTS = "SSL and Certificates: Read"
READ_R2 = "Workers R2 Storage: Read"
READ_AUDIT = "Account Settings: Read"


async def _get(ctx: Ctx, path: str, what: str, permission: str, more: dict | None = None) -> dict:
    async def go():
        creds = await ctx.creds()
        return await ctx.http.json(
            "GET",
            f"{ctx.endpoints.url('cloudflare_api')}/{path}",
            cloud=_CLOUD,
            action=f"read {what} (token permission {permission})",
            headers={"Authorization": f"Bearer {creds['token']}"} | (more or {}),
        )

    return await backoff(ctx, go)


async def _list(ctx: Ctx, path: str, what: str, permission: str) -> list[dict]:
    out, page = [], 1
    joiner = "&" if "?" in path else "?"
    while page <= PAGES:
        reply = await _get(ctx, f"{path}{joiner}per_page=50&page={page}", what, permission)
        out += reply.get("result") or []
        if page >= ((reply.get("result_info") or {}).get("total_pages") or 1):
            break
        page += 1
    return out


def _zone(doc: dict, account: str, dnssec: str | None) -> Found:
    return Found(
        native_id=f"zones/{doc['id']}",
        name=doc["name"],
        type="cf:zone",
        kind="dns",
        scope=account,
        region="global",
        state=doc.get("status"),
        created_at=parse_time(doc.get("created_on")),
        props=doc | {"dnssec": dnssec},
        facts={"dnssec": dnssec},
        cells={
            "plan": (doc.get("plan") or {}).get("name"),
            "dnssec": dnssec or "not read",
            "name_servers": ", ".join(doc.get("name_servers") or []) or None,
        },
    )


def _record(zone: Found, doc: dict) -> Found:
    value = doc.get("content") or ""
    return Found(
        native_id=f"{zone.native_id}/records/{doc['id']}",
        name=f"{doc['type']} {doc['name']}",
        type="cf:record",
        kind=None,
        scope=zone.scope,
        region="global",
        created_at=parse_time(doc.get("created_on")),
        tags={},
        props=doc | {"uses": [zone.native_id]},
        parent=zone.native_id,
        cells={"value": value, "proxied": "Yes" if doc.get("proxied") else "No"},
    )


def _pack(zone: Found, doc: dict) -> Found:
    universal = doc.get("type") == "universal"
    # the earliest date: one certificate of a pack expiring is what the warning is for
    expires = min(
        (c["expires_on"] for c in doc.get("certificates") or [] if c.get("expires_on")), default=""
    )
    hosts = doc.get("hosts") or []
    found = Found(
        native_id=f"{zone.native_id}/certificate_packs/{doc['id']}",
        name=hosts[0] if hosts else doc["id"],
        type="cf:universal_certificate" if universal else "cf:certificate",
        kind="certificate",
        scope=zone.scope,
        region="global",
        state=doc.get("status"),
        props=doc | {"uses": [zone.native_id]},
        parent=zone.native_id,
        facts={"expires": expires or None, "hosts": hosts},
        cells={"subject": ", ".join(hosts) or None},
    )
    found.cells = {k: v for k, v in found.cells.items() if v is not None}
    if universal:
        found.ownership = "cloud_made"
        found.reason = "Cloudflare issues and renews the free universal certificate itself."
    return found


async def _dnssec(ctx: Ctx, zone_id: str) -> str | None:
    """Unreadable is not "off": the rule says it could not look."""
    try:
        reply = await _get(ctx, f"zones/{zone_id}/dnssec", "DNSSEC", READ_DNS)
    except CloudError as exc:
        if exc.status not in (401, 403):
            raise
        return None
    return (reply.get("result") or {}).get("status")


async def collect(ctx: Ctx) -> Collected:
    account = ctx.account["scope"]
    coverage: list[dict] = []
    unread: set = set()

    def covered(service: str, count: int, status: str = "read", action: str | None = None):
        ctx.step(service, "global", "done" if status == "read" else status, count)
        coverage.append({"service": service, "region": "global", "status": status,
                         "count": count, "action": action, "message": None})  # fmt: skip

    ctx.phase("Reading zones")
    ctx.step("cf:zone", "global", "reading", None)
    zones = await _list(ctx, f"zones?account.id={account}", "zones", READ_ZONES)
    covered("cf:zone", len(zones))
    out: list[Found] = []
    records = packs = 0
    denied: dict[str, str] = {}
    for doc in zones:
        zone = _zone(doc, account, await _dnssec(ctx, doc["id"]))
        out.append(zone)
        ctx.phase(f"Reading {zone.name}")
        try:
            for r in await _list(ctx, f"zones/{doc['id']}/dns_records", "DNS records", READ_DNS):
                if r["type"] not in _OWN or r["name"] != doc["name"]:
                    out.append(_record(zone, r))
                    records += 1
        except CloudError as exc:
            if exc.status not in (401, 403):
                raise
            denied["cf:record"] = f"a token with {READ_DNS}"
        try:
            path = f"zones/{doc['id']}/ssl/certificate_packs?status=all"
            for p in await _list(ctx, path, "certificates", READ_CERTS):
                out.append(_pack(zone, p))
                packs += 1
        except CloudError as exc:
            if exc.status not in (401, 403):
                raise
            denied["cf:certificate"] = f"a token with {READ_CERTS}"
    # a denied read keeps only its own rows, never the zones that were read
    unread |= {(t, "global") for t in denied} | (
        {("cf:universal_certificate", "global")} if "cf:certificate" in denied else set()
    )
    for service, count in (("cf:record", records), ("cf:certificate", packs)):
        covered(service, count, "denied" if service in denied else "read", denied.get(service))
    ctx.phase("Reading R2 buckets")
    out += await _buckets(ctx, account, covered, unread)
    return Collected(out, 1, coverage=coverage, unread=unread)


async def _buckets(ctx: Ctx, account: str, covered, unread: set) -> list[Found]:
    ctx.step("r2:bucket", "global", "reading", None)
    out: list[Found] = []
    denied = []
    for jurisdiction in _JURISDICTIONS:
        header = {} if jurisdiction == "default" else {"cf-r2-jurisdiction": jurisdiction}
        try:
            out += await _jurisdiction(ctx, account, jurisdiction, header)
        except CloudError as exc:
            # an account without EU or FedRAMP is refused in several ways: never fail the sync
            skip = (401, 403) if jurisdiction == "default" else (400, 401, 403, 404)
            if exc.status not in skip:
                raise
            unread.add(("r2", jurisdiction))  # its earlier rows are kept, the others are not
            denied.append(jurisdiction)
    if denied:
        where = "" if "default" in denied else f" for the {' and '.join(denied)} jurisdiction"
        covered("r2:bucket", len(out), "denied", f"a token with {READ_R2}{where}")
    else:
        covered("r2:bucket", len(out))
    return out


async def _jurisdiction(ctx: Ctx, account: str, jurisdiction: str, header: dict) -> list[Found]:
    listed, cursor = [], ""
    for _ in range(PAGES):
        path = f"accounts/{account}/r2/buckets?per_page=1000{cursor}"
        reply = await _get(ctx, path, "R2 buckets", READ_R2, header)
        listed += (reply.get("result") or {}).get("buckets") or []
        after = (reply.get("result_info") or {}).get("cursor")
        if not after:
            break
        cursor = f"&cursor={after}"
    return [await _bucket(ctx, account, b, jurisdiction, header) for b in listed]


async def _bucket(ctx: Ctx, account: str, doc: dict, jurisdiction: str, header: dict) -> Found:
    name = doc["name"]
    base = f"accounts/{account}/r2/buckets/{name}/domains"
    reply = await _get(ctx, f"{base}/managed", "R2 bucket access", READ_R2, header)
    managed = reply.get("result") or {}
    reply = await _get(ctx, f"{base}/custom", "R2 bucket access", READ_R2, header)
    custom = reply.get("result") or {}
    public = bool(managed.get("enabled")) or bool(custom.get("domains"))
    return Found(
        native_id=f"buckets/{account}/{name}/{jurisdiction}",
        name=name,
        type="r2:bucket",
        kind="bucket",
        scope=account,
        region=(doc.get("location") or "global").lower(),
        tags={},
        created_at=parse_time(doc.get("creation_date")),
        facts={"public": public, "jurisdiction": jurisdiction},
        props={
            "name": name,
            "public": public,
            "storage_class": doc.get("storage_class"),
            "jurisdiction": jurisdiction,
        },
        cells={"public": "Yes" if public else "No", "jurisdiction": jurisdiction},
    )


async def detail(ctx: Ctx, found: Stored) -> Detail:
    parts = found.native_id.split("/")
    if not (found.type == "cf:zone" and len(parts) == 2):  # the list facts are all there is
        return Detail([], rich=False)
    ctx.phase(f"Reading {found.name}")
    raw = (await _get(ctx, found.native_id, found.name, READ_ZONES)).get("result") or {}
    return Detail(
        fields_from(
            raw,
            [
                ("Status", "status"),
                ("Plan", "plan.name"),
                ("Type", "type"),
                ("Name servers", "name_servers"),
                ("Paused", "paused"),
                ("Created", "created_on"),
            ],
        )
    )
