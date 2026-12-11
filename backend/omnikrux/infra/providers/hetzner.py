"""Hetzner Cloud reader: one list per kind, with the project's API token. A project has no
inventory of its own, so what these lists name is what there is. The token is lent by the hub
per read and only ever goes into the Authorization header."""

from collections.abc import Callable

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

_CLOUD = "Hetzner"
_ANYWHERE = {"0.0.0.0/0", "::/0"}
# the list's key -> (type, kind)
_LISTS: dict[str, tuple[str, str | None]] = {
    "servers": ("hcloud:server", "vm"),
    "volumes": ("hcloud:volume", "disk"),
    "networks": ("hcloud:network", "network"),
    "firewalls": ("hcloud:firewall", "firewall"),
    "load_balancers": ("hcloud:load_balancer", "lb"),
    "certificates": ("hcloud:certificate", "certificate"),
    "ssh_keys": ("hcloud:ssh_key", None),
    "floating_ips": ("hcloud:floating_ip", None),
    "primary_ips": ("hcloud:primary_ip", None),
    "placement_groups": ("hcloud:placement_group", None),
    "images": ("hcloud:image", None),
}
# shortcut: the system images Hetzner offers are not listed, only the project's own
_QUERY = {"images": "type=snapshot&type=backup&"}


async def _get(ctx: Ctx, path: str, action: str) -> dict:
    async def go():
        creds = await ctx.creds()
        return await ctx.http.json(
            "GET",
            f"{ctx.endpoints.url('hetzner_api')}/{path}",
            cloud=_CLOUD,
            action=action,
            headers={"Authorization": f"Bearer {creds['token']}"},
        )

    return await backoff(ctx, go)


async def _list(ctx: Ctx, what: str) -> list[dict]:
    out, page = [], 1
    while page:
        query = f"{_QUERY.get(what, '')}per_page=50&page={int(page)}"
        reply = await _get(ctx, f"{what}?{query}", f"read {what.replace('_', ' ')}")
        out += reply.get(what) or []
        page = ((reply.get("meta") or {}).get("pagination") or {}).get("next_page")
    return out


def _location(doc: dict) -> str | None:
    """Servers and primary IPs used to carry a datacenter, now a location."""
    at = doc.get("location") or doc.get("home_location")
    at = at or (doc.get("datacenter") or {}).get("location")
    return (at or {}).get("name")


def _ports(rule: dict) -> tuple[int, int]:
    port = str(rule.get("port") or "any")
    if port == "any":
        return 1, 65535
    low, _, high = port.partition("-")
    return int(low), int(high or low)


def open_ports(doc: dict) -> list[int]:
    """The admin ports an inbound rule opens to the whole internet."""
    spans = [
        _ports(r)
        for r in doc.get("rules") or []
        if r.get("direction") == "in"
        and r.get("protocol") == "tcp"
        and _ANYWHERE & set(r.get("source_ips") or [])
    ]
    return [p for p in ADMIN_PORTS if any(low <= p <= high for low, high in spans)]


def _rules(doc: dict) -> list[list[str]]:
    rows = []
    for r in doc.get("rules") or []:
        out = r.get("direction") == "out"
        peers = r.get("destination_ips" if out else "source_ips")
        port = None if r.get("port") == "any" else r.get("port")
        rows.append(rule_row(out, True, r.get("protocol"), port, peers))
    return rows


def _server_ips(doc: dict) -> tuple[list[str], list[str]]:
    public_net = doc.get("public_net") or {}
    public = [ip for key in ("ipv4", "ipv6") if (ip := (public_net.get(key) or {}).get("ip"))]
    private = [n["ip"] for n in doc.get("private_net") or [] if n.get("ip")]
    return public, private


def _uses(what: str, doc: dict) -> list[str]:
    """The native ids a list's entry names by number: how the split sees what belongs together."""
    ids = []
    if what == "servers":
        walls = (doc.get("public_net") or {}).get("firewalls") or []
        ids += [("firewalls", f.get("id")) for f in walls]
    if what in ("servers", "load_balancers"):
        ids += [("networks", n.get("network")) for n in doc.get("private_net") or []]
    if what == "volumes":
        ids.append(("servers", doc.get("server")))
    for service in doc.get("services") or []:
        certificates = (service.get("http") or {}).get("certificates") or []
        ids += [("certificates", c) for c in certificates]
    ids += [("servers", (t.get("server") or {}).get("id")) for t in doc.get("targets") or []]
    return [f"{kind}/{ident}" for kind, ident in ids if ident is not None]


def _found(doc: dict, what: str, project: str, name_of: Callable[[str, object], str]) -> Found:
    type_, kind = _LISTS[what]
    if what == "certificates" and doc.get("type") == "uploaded":
        type_ = "hcloud:uploaded_certificate"  # its private key is never given back
    ident = doc["id"]
    tags = {str(k): str(v) for k, v in (doc.get("labels") or {}).items()}
    found = Found(
        native_id=f"{what}/{ident}",
        name=doc.get("name") or doc.get("description") or doc.get("ip") or str(ident),
        type=type_,
        kind=kind,
        scope=project,
        region=_location(doc),
        state=doc.get("status"),
        tags=tags,
        created_at=parse_time(doc.get("created")),
        props=doc | ({"uses": used} if (used := _uses(what, doc)) else {}),
        cells={},
    )
    facts, cells = found.facts, found.cells
    if what == "servers":
        public, private = _server_ips(doc)
        found.ips = public + private
        facts["public"] = bool(public)
        facts["disks"] = 1 + len(doc.get("volumes") or [])
        walls = [name_of("firewalls", f.get("id")) for f in
                 (doc.get("public_net") or {}).get("firewalls") or []]  # fmt: skip
        cells |= {
            "instance_type": (doc.get("server_type") or {}).get("name"),
            "zone": found.region,
            "private_ip": ", ".join(private) or None,
            "public_ip": ", ".join(public) or None,
            "security_groups": ", ".join(walls) or None,
        }
    elif what == "volumes":
        server = doc.get("server")
        if server is None:
            found.state = "unattached"
        else:
            found.parent = f"servers/{server}"
        cells |= {
            "size": doc.get("size"),
            "volume_type": doc.get("format"),
            "zone": found.region,
            "attached_to": name_of("servers", server) if server else "nothing",
        }
    elif what == "firewalls":
        facts["open_ports"] = open_ports(doc)
        inbound = [row[1] for row in _rules(doc) if row[0] == "In"]
        more = f"; {len(inbound) - 5} more" if len(inbound) > 5 else ""
        used = [
            name_of("servers", t["server"]["id"])
            if t.get("type") == "server"
            else f"label {(t.get('label_selector') or {}).get('selector')}"
            for t in doc.get("applied_to") or []
        ]
        cells |= {
            "inbound": "; ".join(inbound[:5]) + more or "none",
            "open_to_internet": ", ".join(map(str, facts["open_ports"])),
            "attached_to": ", ".join(used) or "nothing",
        }
    elif what == "load_balancers":
        net = doc.get("public_net") or {}
        public = bool(net.get("enabled"))
        facts["public"] = public
        ip = (net.get("ipv4") or {}).get("ip")
        found.ips = [ip] if public and ip else []
        cells |= {
            "scheme": "internet-facing" if public else "internal",
            "dns": ", ".join(found.ips) or None,
            "listeners": ", ".join(
                f"{s.get('protocol')} {s.get('listen_port')}" for s in doc.get("services") or []
            )
            or None,
            "targets": len(doc.get("targets") or []),
        }
    elif what == "certificates":
        facts["expires"] = doc.get("not_valid_after")
        cells |= {"subject": ", ".join(doc.get("domain_names") or []) or None}
    elif what in ("floating_ips", "primary_ips"):
        found.ips = [doc["ip"]] if doc.get("ip") else []
        server = doc.get("server") if what == "floating_ips" else doc.get("assignee_id")
        found.state = "unattached" if server is None else "assigned"
        cells |= {"attached_to": name_of("servers", server) if server else "nothing"}
        if what == "primary_ips" and server and doc.get("auto_delete"):
            found.ownership, found.parent = "cloud_made", f"servers/{server}"
            found.reason = f"Primary IP Hetzner made with server {name_of('servers', server)}."
    elif what == "images":
        found.ownership = "cloud_made"
        found.reason = "A snapshot or backup is a point in time copy, so it is not written as code."
    found.cells = {k: v for k, v in cells.items() if v is not None}
    if found.ownership is None and (why := owned_elsewhere(tags)):
        found.ownership, found.reason = "elsewhere", why
    return found


def _children(parent: Found, doc: dict, name_of) -> list[Found]:
    """Subnets, balancer services and balancer targets are resources of their own in code."""

    def child(path: str, name: str, type_: str, kind: str | None, props: dict) -> Found:
        return Found(
            native_id=f"{parent.native_id}/{path}",
            name=name,
            type=type_,
            kind=kind,
            scope=parent.scope,
            region=parent.region,
            tags={},
            props=props | {"uses": [parent.native_id, *_uses("", {"targets": [props]})]},
            parent=parent.native_id,
            ownership=parent.ownership,
            reason=parent.reason,
        )

    out = [
        child(f"subnets/{s['ip_range']}", s["ip_range"], "hcloud:subnet", "network", s)
        for s in doc.get("subnets") or []
    ]
    out += [
        child(
            f"services/{s['listen_port']}",
            f"{parent.name} {s.get('protocol')} {s['listen_port']}",
            "hcloud:lb_service",
            None,
            s,
        )
        for s in doc.get("services") or []
    ]
    for t in doc.get("targets") or []:
        if t.get("type") == "server":
            key = (t.get("server") or {}).get("id")
            name = name_of("servers", key)
        elif t.get("type") == "label_selector":
            key = (t.get("label_selector") or {}).get("selector")
            name = f"label {key}"
        else:
            key = name = (t.get("ip") or {}).get("ip")
        out.append(child(f"targets/{t.get('type')}/{key}", f"{parent.name} to {name}",
                         "hcloud:lb_target", None, t))  # fmt: skip
    return out


async def collect(ctx: Ctx) -> Collected:
    project = ctx.account["scope"]
    docs: dict[str, list[dict]] = {}
    coverage: list[dict] = []
    for what, (type_, _) in _LISTS.items():
        ctx.phase(f"Reading {what.replace('_', ' ')}")
        ctx.step(type_, "global", "reading", None)
        docs[what] = await _list(ctx, what)
        ctx.step(type_, "global", "done", len(docs[what]))
        coverage.append({"service": type_, "region": "global", "status": "read",
                         "count": len(docs[what]), "action": None, "message": None})  # fmt: skip
    names = {(what, d["id"]): d.get("name") for what in docs for d in docs[what]}

    def name_of(what: str, ident: object) -> str:
        return names.get((what, ident)) or str(ident)

    out: list[Found] = []
    for what, listed in docs.items():
        for doc in listed:
            out.append(_found(doc, what, project, name_of))
            out += _children(out[-1], doc, name_of)
    return Collected(out, 1, coverage=coverage)


async def detail(ctx: Ctx, found: Stored) -> Detail:
    what, _, ident = found.native_id.partition("/")
    if "/" in ident:  # a subnet, service or target: the list facts are all there is
        return Detail([], rich=False)
    ctx.phase(f"Reading {found.name}")
    reply = await _get(ctx, found.native_id, f"read {found.name}")
    raw = reply.get(what[:-1]) or {}
    sections, facts = [], {}
    if what == "firewalls":
        sections = firewall_section(_rules(raw))
    elif what == "load_balancers":
        rows = [
            [f"{s.get('protocol')} {s.get('listen_port')}", str(s.get("destination_port"))]
            for s in raw.get("services") or []
        ]
        if rows:
            sections = [{"title": "Services", "columns": ["Listens on", "Sends to"], "rows": rows}]
    elif what == "certificates":
        facts["expires"] = raw.get("not_valid_after")
    return Detail(
        fields_from(
            raw,
            [
                ("Type", "server_type.name"),
                ("Location", "location.name"),
                ("Format", "format"),
                ("Balancer type", "load_balancer_type.name"),
                ("Image", "image.name"),
                ("Size (GiB)", "size"),
                ("Address range", "ip_range"),
                ("IP", "ip"),
                ("Fingerprint", "fingerprint"),
                ("Domains", "domain_names"),
                ("Expires", "not_valid_after"),
                ("Created", "created"),
            ],
        ),
        sections,
        facts,
    )
