"""DigitalOcean reader: one list per kind, with the team's personal access token. Buckets
(Spaces) speak the S3 protocol and take their own key pair, which is optional. Both are lent by
the hub per read and only ever go into request headers."""

import asyncio
import dataclasses

from omnikrux.cloud.aws import AwsKeys
from omnikrux.cloud.http import CloudError
from omnikrux.infra.providers.aws import ADMIN_PORTS
from omnikrux.infra.providers.base import (
    Collected,
    Ctx,
    Detail,
    Found,
    Stored,
    backoff,
    fields_from,
    firewall_section,
    owned_elsewhere,
    parse_time,
    rule_row,
)

_CLOUD = "DigitalOcean"
_ANYWHERE = {"0.0.0.0/0", "::/0"}
SPACES_REGIONS = ("nyc3", "sfo2", "sfo3", "ams3", "fra1", "sgp1", "lon1", "tor1", "blr1",
                  "syd1", "atl1")  # fmt: skip
NO_SPACES_KEY = "a Spaces access key (add one in Settings)"
# the list's path -> (its key in the reply, type, kind, the token scope that reads it)
LISTS: dict[str, tuple[str, str, str | None, str]] = {
    "droplets": ("droplets", "do:droplet", "vm", "droplet:read"),
    "volumes": ("volumes", "do:volume", "disk", "block_storage:read"),
    "vpcs": ("vpcs", "do:vpc", "network", "vpc:read"),
    "firewalls": ("firewalls", "do:firewall", "firewall", "firewall:read"),
    "databases": ("databases", "do:database", "database", "database:read"),
    "domains": ("domains", "do:domain", "dns_zone", "domain:read"),
    "load_balancers": ("load_balancers", "do:load_balancer", "lb", "load_balancer:read"),
    "certificates": ("certificates", "do:certificate", "certificate", "certificate:read"),
    "kubernetes/clusters": (
        "kubernetes_clusters",
        "do:kubernetes",
        "kubernetes",
        "kubernetes:read",
    ),
    "account/keys": ("ssh_keys", "do:ssh_key", None, "ssh_key:read"),
    "reserved_ips": ("reserved_ips", "do:reserved_ip", None, "reserved_ip:read"),
    "snapshots": ("snapshots", "do:snapshot", None, "snapshot:read"),
}


async def _get(ctx: Ctx, path: str, what: str, scope: str) -> dict:
    async def go():
        creds = await ctx.creds()
        return await ctx.http.json(
            "GET",
            f"{ctx.endpoints.url('digitalocean_api')}/{path}",
            cloud=_CLOUD,
            action=f"read {what} (token scope {scope})",
            headers={"Authorization": f"Bearer {creds['token']}"},
        )

    return await backoff(ctx, go)


async def _list(ctx: Ctx, path: str, key: str, what: str, scope: str) -> list[dict]:
    out, page = [], 1
    while True:
        reply = await _get(ctx, f"{path}?per_page=200&page={page}", what, scope)
        out += reply.get(key) or []
        if not ((reply.get("links") or {}).get("pages") or {}).get("next"):
            return [_clean(d) for d in out]
        page += 1


def _clean(doc: dict) -> dict:
    """A database cluster's reply carries its passwords in connection and user blocks."""
    return {k: v for k, v in doc.items() if not k.endswith("connection") and k != "users"}


def _region(doc: dict) -> str | None:
    region = doc.get("region")
    return region.get("slug") if isinstance(region, dict) else region


def tags_of(doc: dict) -> dict[str, str]:
    """DigitalOcean tags are plain words; `service:shop` is how a pair is written."""
    out: dict[str, str] = {}
    for tag in map(str, doc.get("tags") or []):
        key, _, value = tag.partition(":")
        # `role:web` beside `role:api`: the second stays whole, so no tag is lost when written back
        out[tag if key in out else key] = "" if key in out else value
    return out


def _span(ports: object) -> tuple[int, int]:
    port = str(ports or "all")
    if port in ("all", "0"):
        return 1, 65535
    low, _, high = port.partition("-")
    return int(low), int(high or low)


def open_ports(doc: dict) -> list[int]:
    """The admin ports an inbound rule opens to the whole internet."""
    spans = [
        _span(r.get("ports"))
        for r in doc.get("inbound_rules") or []
        if r.get("protocol") == "tcp"
        and _ANYWHERE & set((r.get("sources") or {}).get("addresses") or [])
    ]
    return [p for p in ADMIN_PORTS if any(low <= p <= high for low, high in spans)]


def _peers(side: dict) -> list[str]:
    return [
        *(side.get("addresses") or []),
        *(f"droplet {i}" for i in side.get("droplet_ids") or []),
        *(f"tag {t}" for t in side.get("tags") or []),
        *(f"load balancer {i}" for i in side.get("load_balancer_uids") or []),
    ]


def _rules(doc: dict) -> list[list[str]]:
    rows = []
    for out, key, side in ((False, "inbound_rules", "sources"),
                           (True, "outbound_rules", "destinations")):  # fmt: skip
        for r in doc.get(key) or []:
            port = None if str(r.get("ports") or "0") in ("all", "0") else str(r["ports"])
            rows.append(rule_row(out, True, r.get("protocol"), port, _peers(r.get(side) or {})))
    return rows


def _on(doc: dict, droplets: dict[int, dict]) -> list[int]:
    """The droplets a firewall or load balancer names, by number or by tag."""
    named = set(doc.get("droplet_ids") or [])
    tags = set(doc.get("tags") or []) | ({doc["tag"]} if doc.get("tag") else set())
    named |= {i for i, d in droplets.items() if tags & set(d.get("tags") or [])}
    return sorted(i for i in named if i in droplets)


def _uses(path, doc: dict, droplets: dict, walls: dict, certificates: dict) -> list[str]:
    """The native ids an entry names: how the split sees what belongs together."""
    ids = []
    if vpc := doc.get("vpc_uuid") or doc.get("private_network_uuid"):
        ids.append(f"vpcs/{vpc}")
    if path == "droplets":
        ids += [f"firewalls/{w}" for w in walls.get(doc["id"], [])]
    if path == "volumes":
        ids += [f"droplets/{i}" for i in doc.get("droplet_ids") or []]
    if path == "load_balancers":
        ids += [f"droplets/{i}" for i in _on(doc, droplets)]
        ids += [
            f"certificates/{certificates[r['certificate_id']]}"
            for r in doc.get("forwarding_rules") or []
            if r.get("certificate_id") in certificates
        ]
    return ids


def _public_ips(doc: dict) -> tuple[list[str], list[str]]:
    nets = doc.get("networks") or {}
    all_ = [*(nets.get("v4") or []), *(nets.get("v6") or [])]
    return (
        [n["ip_address"] for n in all_ if n.get("type") == "public"],
        [n["ip_address"] for n in all_ if n.get("type") == "private"],
    )


def _found(path: str, doc: dict, team: str, droplets, named, walls, names, certs) -> Found:
    _, type_, kind, _ = LISTS[path]
    if path == "certificates" and doc.get("type") != "lets_encrypt":
        type_ = "do:uploaded_certificate"  # its private key is never given back
    # the provider knows domains and certificates by name
    named_by = path in ("domains", "certificates")
    ident = doc.get("name") if named_by else doc.get("id", doc.get("ip"))
    tags = tags_of(doc)
    status = doc.get("status")
    if isinstance(status, dict):
        status = status.get("state")
    used = _uses(path, doc, droplets, walls, certs)
    found = Found(
        native_id=f"{path}/{ident}",
        name=doc.get("name") or doc.get("ip") or str(ident),
        type=type_,
        kind=kind,
        scope=team,
        region=_region(doc),
        state=status or doc.get("state"),
        tags=tags,
        created_at=parse_time(doc.get("created_at")),
        props=doc | ({"uses": used} if used else {}),
        cells={},
    )
    facts, cells = found.facts, found.cells
    if path == "droplets":
        public, private = _public_ips(doc)
        found.ips = public + private
        facts["public"] = bool(public)
        facts["disks"] = 1 + len(doc.get("volume_ids") or [])
        cells |= {
            "instance_type": doc.get("size_slug"),
            "zone": found.region,
            "private_ip": ", ".join(private) or None,
            "public_ip": ", ".join(public) or None,
            "security_groups": ", ".join(names(f"firewalls/{w}") for w in walls.get(ident, []))
            or None,
        }
    elif path == "volumes":
        on = doc.get("droplet_ids") or []
        if on:
            found.parent, found.state = f"droplets/{on[0]}", "attached"
        else:
            found.state = "unattached"
        cells |= {
            "size": doc.get("size_gigabytes"),
            "volume_type": doc.get("filesystem_type"),
            "zone": found.region,
            "attached_to": ", ".join(names(f"droplets/{i}") for i in on) or "nothing",
        }
    elif path == "vpcs":
        if doc.get("default"):
            found.ownership = "cloud_made"
            found.reason = "The default VPC DigitalOcean makes in each region."
    elif path == "firewalls":
        facts["open_ports"] = open_ports(doc)
        inbound = [row[1] for row in _rules(doc) if row[0] == "In"]
        more = f"; {len(inbound) - 5} more" if len(inbound) > 5 else ""
        cells |= {
            "inbound": "; ".join(inbound[:5]) + more or "none",
            "open_to_internet": ", ".join(map(str, facts["open_ports"])),
            "attached_to": ", ".join(names(f"droplets/{i}") for i in _on(doc, droplets))
            or "nothing",
        }
    elif path == "databases":
        size = doc.get("storage_size_mib")
        cells |= {
            "engine": " ".join(filter(None, (doc.get("engine"), str(doc.get("version") or "")))),
            "class": doc.get("size"),
            "storage": round(size / 1024) if size else None,
        }
    elif path == "load_balancers":
        public = doc.get("network") != "INTERNAL"
        facts["public"] = public
        found.ips = [doc["ip"]] if doc.get("ip") else []
        rules = doc.get("forwarding_rules") or []
        cells |= {
            "scheme": "internet-facing" if public else "internal",
            "dns": ", ".join(found.ips) or None,
            "listeners": ", ".join(
                f"{r.get('entry_protocol')} {r.get('entry_port')}" for r in rules
            )
            or None,
            "targets": len(_on(doc, droplets)),
        }
    elif path == "certificates":
        facts["expires"] = doc.get("not_after")
        cells |= {"subject": ", ".join(doc.get("dns_names") or []) or None}
    elif path == "reserved_ips":
        found.ips = [doc["ip"]]
        on = (doc.get("droplet") or {}).get("id")
        found.state = "unattached" if on is None else "assigned"
        cells |= {"attached_to": names(f"droplets/{on}") if on else "nothing"}
    elif path == "snapshots":
        found.region = next(iter(doc.get("regions") or []), None)
        found.ownership = "cloud_made"
        found.reason = "A snapshot is a point in time copy, so it is not written as code."
    found.cells = {k: v for k, v in cells.items() if v is not None}
    # DOKS tags everything it makes with k8s:<cluster id>
    cluster = next(
        (t[4:] for t in doc.get("tags") or [] if f"kubernetes/clusters/{t[4:]}" in named), None
    )
    if found.ownership is None and cluster and path != "kubernetes/clusters":
        found.ownership, found.parent = "cloud_made", f"kubernetes/clusters/{cluster}"
        found.reason = f"Made by the Kubernetes cluster {names(found.parent)}."
    if found.ownership is None and (why := owned_elsewhere(tags)):
        found.ownership, found.reason = "elsewhere", why
    return found


def _child(parent: Found, path: str, name: str, type_: str, props: dict) -> Found:
    return Found(
        native_id=f"{parent.native_id}/{path}",
        name=name,
        type=type_,
        kind=None,
        scope=parent.scope,
        region=parent.region,
        tags={},
        props=props | {"uses": [parent.native_id]},
        parent=parent.native_id,
        ownership=parent.ownership,
        reason=parent.reason,
    )


async def collect(ctx: Ctx) -> Collected:
    team = ctx.account["scope"]
    docs: dict[str, list[dict]] = {}
    coverage: list[dict] = []
    unread: set = set()

    def covered(service: str, count: int, status: str = "read", action: str | None = None):
        ctx.step(service, "global", "done" if status == "read" else status, count)
        coverage.append({"service": service, "region": "global", "status": status,
                         "count": count, "action": action, "message": None})  # fmt: skip

    for path, (key, type_, _, scope) in LISTS.items():
        what = key.replace("_", " ")
        ctx.phase(f"Reading {what}")
        ctx.step(type_, "global", "reading", None)
        docs[path] = await _list(ctx, path, key, what, scope)
        covered(type_, len(docs[path]))
    droplets = {d["id"]: d for d in docs["droplets"]}
    walls: dict[int, list[str]] = {}
    for wall in docs["firewalls"]:
        for droplet in _on(wall, droplets):
            walls.setdefault(droplet, []).append(wall["id"])
    named = {
        f"{path}/{d.get('id')}": d.get("name") for path, listed in docs.items() for d in listed
    }

    def names(native_id: str) -> str:
        return named.get(native_id) or native_id.rsplit("/", 1)[-1]

    certs = {d["id"]: d["name"] for d in docs["certificates"]}
    out: list[Found] = []
    for path, listed in docs.items():
        for doc in listed:
            found = _found(path, doc, team, droplets, named, walls, names, certs)
            out.append(found)
            if path == "domains":
                records = await _list(ctx, f"domains/{doc['name']}/records", "domain_records",
                                      f"records of {doc['name']}", "domain:read")  # fmt: skip
                out += [
                    _child(found, f"records/{r['id']}", f"{r['type']} {r['name']}", "do:record", r)
                    for r in records
                    # the zone's own name servers come and go with the zone
                    if not (r["type"] == "SOA" or (r["type"] == "NS" and r["name"] == "@"))
                ]
    ctx.phase("Reading Spaces buckets")
    buckets = await _buckets(ctx, team, covered, unread)
    return Collected(out + buckets, 1, coverage=coverage, unread=unread)


async def _spaces(ctx: Ctx, keys: AwsKeys, op: str, region: str, **params) -> dict:
    url = ctx.endpoints.url("digitalocean_spaces", region)
    endpoints = dataclasses.replace(ctx.endpoints, aws_s3=url)
    try:
        return await backoff(
            ctx,
            lambda: asyncio.to_thread(
                # Spaces signs as us-east-1; the host picks the region
                ctx.aws_call,
                "s3",
                op,
                "read Spaces buckets",
                "us-east-1",
                endpoints,
                keys,
                **params,
            ),
        )
    except CloudError as exc:  # the S3 helper speaks of AWS
        message = exc.message.replace("AWS", "DigitalOcean Spaces")
        raise CloudError(message, status=exc.status, code=exc.code) from None


async def _buckets(ctx: Ctx, team: str, covered, unread: set) -> list[Found]:
    creds = await ctx.creds()
    ctx.step("spaces:bucket", "global", "reading", None)
    if not creds.get("spaces_access_key"):
        unread.add(("spaces", None))
        covered("spaces:bucket", 0, "denied", NO_SPACES_KEY)
        return []
    keys = AwsKeys(creds["spaces_access_key"], creds["spaces_secret_key"])
    out: dict[str, Found] = {}
    try:
        for region in SPACES_REGIONS:
            for bucket in (await _spaces(ctx, keys, "list_buckets", region)).get("Buckets") or []:
                name = bucket["Name"]
                if name in out:
                    continue
                at = (await _spaces(ctx, keys, "get_bucket_location", region, Bucket=name)).get(
                    "LocationConstraint"
                ) or region
                acl = await _spaces(ctx, keys, "get_bucket_acl", at, Bucket=name)
                versions = await _spaces(ctx, keys, "get_bucket_versioning", at, Bucket=name)
                public = any(
                    str((g.get("Grantee") or {}).get("URI", "")).endswith("/AllUsers")
                    for g in acl.get("Grants") or []
                )
                versioning = versions.get("Status") == "Enabled"
                out[name] = Found(
                    native_id=f"buckets/{at}/{name}",
                    name=name,
                    type="spaces:bucket",
                    kind="bucket",
                    scope=team,
                    region=at,
                    tags={},
                    created_at=parse_time(bucket.get("CreationDate")),
                    facts={"public": public, "versioning": versioning},
                    props={
                        "name": name,
                        "region": at,
                        "public": public,
                        "versioning": versioning,
                    },
                    cells={"public": "Yes" if public else "No"},
                )
    except CloudError as exc:
        if exc.status != 403:
            raise
        unread.add(("spaces", None))
        covered("spaces:bucket", 0, "denied", "a Spaces access key with read access")
        return []
    covered("spaces:bucket", len(out))
    return list(out.values())


async def detail(ctx: Ctx, found: Stored) -> Detail:
    path, _, ident = found.native_id.rpartition("/")
    if path not in LISTS:  # a record or a bucket: the list facts are all there is
        return Detail([], rich=False)
    ctx.phase(f"Reading {found.name}")
    key, scope = LISTS[path][0], LISTS[path][3]
    if path == "certificates":  # the API reads one by id, the scan keeps its name
        listed = await _list(ctx, path, key, found.name, scope)
        raw = next((d for d in listed if d.get("name") == ident), {})
    else:
        reply = await _get(ctx, found.native_id, found.name, scope)
        raw = _clean(next(iter(reply.values()), {}) or {})
    sections, facts = [], {}
    if path == "firewalls":
        sections = firewall_section(_rules(raw))
    elif path == "load_balancers":
        rows = [
            [
                f"{r.get('entry_protocol')} {r.get('entry_port')}",
                f"{r.get('target_protocol')} {r.get('target_port')}",
            ]
            for r in raw.get("forwarding_rules") or []
        ]
        if rows:
            sections = [{"title": "Services", "columns": ["Listens on", "Sends to"], "rows": rows}]
    elif path == "certificates":
        facts["expires"] = raw.get("not_after")
    return Detail(
        fields_from(
            raw,
            [
                ("Size", "size_slug"),
                ("Plan", "size"),
                ("Nodes", "num_nodes"),
                ("Region", "region.slug"),
                ("Image", "image.slug"),
                ("Engine", "engine"),
                ("Version", "version"),
                ("Size (GiB)", "size_gigabytes"),
                ("Storage (MiB)", "storage_size_mib"),
                ("Format", "filesystem_type"),
                ("Address range", "ip_range"),
                ("IP", "ip"),
                ("Fingerprint", "fingerprint"),
                ("Domains", "dns_names"),
                ("Expires", "not_after"),
                ("Created", "created_at"),
            ],
        ),
        sections,
        facts,
    )
