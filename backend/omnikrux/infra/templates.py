"""Templates and starters: neutral definitions made ready for a new environment. Pure functions,
no network. A saved template keeps an environment's definitions (secrets are never in them: the
plan makes new ones) and the fields that become parameters; starters are built here for the four
clouds that have every neutral type. Using one goes through `replicate.convert`, then the
parameters, then the name prefix."""

import copy

from omnikrux.infra import replicate
from omnikrux.infra.replicate import _get, _paths, _set

CLOUDS = ("aws", "azure", "gcp", "oci")
# per cloud: region, vm size, vm image (None: no public one, the user picks), database size,
# engine, version, node size, Kubernetes version
_C = {
    "aws": ("eu-central-1", "t3.small", None, "db.t3.micro", "postgres", "16", "t3.medium", "1.33"),
    "azure": ("westeurope", "Standard_B1ms", "Canonical:ubuntu-24_04-lts:server:latest",
              "B_Standard_B1ms", "postgres", "16", "Standard_B2s", "1.33"),
    "gcp": ("europe-west3", "e2-small", "debian-cloud/debian-12", "db-f1-micro", "postgres",
            "16", "e2-medium", "1.33"),
    "oci": ("eu-frankfurt-1", "VM.Standard.E4.Flex", None, "MySQL.VM.Standard.E4.1.8GB",
            "mysql", "8.4", "VM.Standard.E4.Flex", "v1.33.1"),
}  # fmt: skip
# what a cloud needs that has no neutral field: asked at use, written into the extras
_ASKS = {
    ("azure", "certificate"): [("extras.key_vault_id", "Key Vault id")],
    ("oci", "certificate"): [("extras.issuer_certificate_authority_id", "Certificate authority id")],
    ("azure", "database"): [("extras.delegated_subnet_id", "Subnet delegated to the database"),
                            ("extras.private_dns_zone_id", "Private DNS zone id")],
    ("oci", "kubernetes"): [("extras.node_image_id", "Node image id")],
}  # fmt: skip
_FIXED = {("azure", "certificate"): {"issuer_name": "Self"}}


def _d(cloud: str, key: str, type_: str, core: dict, *links: tuple[str, str]) -> dict:
    return {"key": key, "type": type_, "provider": cloud, "account_id": "",
            "region": _C[cloud][0], "core": core,
            "extras": dict(_FIXED.get((cloud, type_), {})),
            "links": [{"to": to, "kind": kind} for to, kind in links],
            "adopted_from": None}  # fmt: skip


def _net(cloud: str, zones: int = 1) -> dict:
    subnets = [{"name": n, "cidr": f"10.0.{i + 1}.0/24"} for i, n in enumerate(("a", "b")[:zones])]
    return _d(cloud, "net", "network", {"cidr": "10.0.0.0/16", "subnets": subnets})


def _rule(port: str, peer: str) -> dict:
    return {"direction": "in", "protocol": "tcp", "ports": port, "peer": peer, "action": "allow"}


def _web(cloud: str) -> list[dict]:
    _region, size, image, *_ = _C[cloud]
    # Azure's load balancer passes TCP through; the others route web traffic
    web_lb = {"scheme": "tcp", "listeners": [{"port": 80, "protocol": "tcp"}]} if cloud == "azure" \
        else {"scheme": "http", "listeners": [{"port": 80, "protocol": "http"}]}  # fmt: skip
    guard = [("web-fw", "firewall")] if cloud in ("aws", "oci") else []
    return [
        _net(cloud),
        _d(cloud, "web-fw", "firewall", {"rules": [_rule("80", "0.0.0.0/0")]}, ("net", "network")),
        _d(
            cloud,
            "web",
            "vm",
            {"size": size, "image": image, "disk_gb": 30, "public_ip": True},
            ("net", "network"),
            ("web-fw", "firewall"),
        ),
        _d(cloud, "front", "load_balancer", web_lb, ("net", "network"), *guard, ("web", "target")),
        _d(
            cloud,
            "zone",
            "dns_zone",
            {
                "domain": "example.com",
                "records": [{"name": "www", "type": "A", "ttl": 300, "values": ["192.0.2.10"]}],
            },
            ("front", "record"),
        ),
    ]


def _site(cloud: str) -> list[dict]:
    return [
        _d(cloud, "site", "bucket", {"public": True, "versioning": False, "encryption": True}),
        _d(cloud, "cert", "certificate", {"domains": ["www.example.com"], "validation": "dns"}),
        _d(cloud, "zone", "dns_zone", {"domain": "example.com", "records": []}),
    ]


def _postgres(cloud: str) -> list[dict]:
    _, _, _, size, engine, version, *_ = _C[cloud]
    guard = [("db-fw", "firewall")] if cloud == "aws" else []
    return [
        _net(cloud, 2),
        _d(
            cloud,
            "db-fw",
            "firewall",
            {"rules": [_rule("5432", "10.0.0.0/16")]},
            ("net", "network"),
        ),
        _d(
            cloud,
            "db",
            "database",
            {
                "engine": engine,
                "version": version,
                "size": size,
                "storage_gb": 20,
                "backups_days": 7,
                "public": False,
            },
            ("net", "network"),
            *guard,
        ),
    ]


def _cluster(cloud: str) -> list[dict]:
    *_, node, version = _C[cloud]
    return [
        _net(cloud),
        _d(
            cloud,
            "cluster",
            "kubernetes",
            {
                "version": version,
                "node_pools": [{"name": "main", "size": node, "min": 1, "max": 3}],
            },
            ("net", "network"),
        ),
    ]


def _p(key: str, path: str, label: str) -> dict:
    return {"key": key, "path": path, "label": label}


STARTERS = {
    "web-service": {
        "name": "Web service",
        "description": "A server behind a load balancer, with a firewall and a DNS zone.",
        "build": _web,
        "params": [
            _p("web", "core.size", "Server size"),
            _p("web", "core.disk_gb", "System disk (GB)"),
            _p("zone", "core.domain", "Domain"),
        ],
    },
    "static-site": {
        "name": "Static site",
        "description": "A bucket for the files, a certificate and a DNS zone.",
        "build": _site,
        "params": [
            _p("cert", "core.domains", "Certificate domains"),
            _p("zone", "core.domain", "Domain"),
        ],
    },
    "postgres": {
        "name": "Postgres with backups",
        "description": "A private database with a week of backups, in its own network "
        "(MySQL on Oracle Cloud, which has no Postgres here).",
        "build": _postgres,
        "params": [
            _p("db", "core.size", "Size"),
            _p("db", "core.storage_gb", "Storage (GB)"),
            _p("db", "core.backups_days", "Backups (days)"),
        ],
    },
    "kubernetes": {
        "name": "Kubernetes cluster",
        "description": "A managed cluster with one node pool, in its own network.",
        "build": _cluster,
        "params": [
            _p("cluster", "core.version", "Version"),
            _p("cluster", "core.node_pools.0.size", "Node size"),
            _p("cluster", "core.node_pools.0.min", "Fewest nodes"),
            _p("cluster", "core.node_pools.0.max", "Most nodes"),
        ],
    },
}


def starters() -> list[dict]:
    return [{"id": f"{sid}/{cloud}", "starter": sid, "cloud": cloud, "name": s["name"],
             "description": s["description"], "params": s["params"], "prefix": False}
            for sid, s in STARTERS.items() for cloud in CLOUDS]  # fmt: skip


def starter(template_id: str) -> tuple[list[dict], list[dict], bool] | None:
    """Definitions, parameters and whether it asks for a prefix, for an id like web-service/aws."""
    sid, _, cloud = template_id.partition("/")
    if sid not in STARTERS or cloud not in CLOUDS:
        return None
    return STARTERS[sid]["build"](cloud), STARTERS[sid]["params"], False


def asks(definitions: list[dict]) -> list[dict]:
    """What a cloud needs from the user that no neutral field holds."""
    return [_p(d["key"], path, label)
            for d in definitions for path, label in _ASKS.get((d["provider"], d["type"]), [])
            if not (d.get("extras") or {}).get(path.removeprefix("extras."))]  # fmt: skip


def candidates(definitions: list[dict]) -> list[dict]:
    """The values a saved template may turn into parameters."""
    out = []
    for d in definitions:
        found = [(f"core.{p}", label) for p, label in _paths(d)]
        found += {"dns_zone": [("core.domain", "Domain")],
                  "certificate": [("core.domains", "Domains")]}.get(d["type"], [])  # fmt: skip
        out += [_p(d["key"], path, label) | {"type": d["type"], "value": _show(_get(d, path))}
                for path, label in found if _get(d, path) is not None]  # fmt: skip
    return out


def _show(value):
    return ", ".join(value) if isinstance(value, list) else value


def _typed(old, new):
    """A list of names is typed as text with commas; a number stays a number."""
    if isinstance(old, list):
        return [x.strip() for x in str(new).split(",") if x.strip()]
    if isinstance(old, bool) or not isinstance(old, int) or isinstance(new, bool):
        return new
    return int(new) if str(new).strip().lstrip("-").isdigit() else new


def instantiate(definitions: list[dict], params: list[dict], target: dict,
                values: dict[str, object], prefix: str | None = None):  # fmt: skip
    """The definitions for `target`, the form (one row per parameter and per value still
    missing), and `replicate.convert`'s notes. Values are keyed `key:path`; only the form's
    rows take one. Returns (clone, rows)."""
    made = replicate.convert([copy.deepcopy(d) for d in definitions], target)
    by_key = {d["key"]: d for d in made.definitions}
    wanted = [(p["key"], p["path"], p["label"]) for p in [*params, *asks(made.definitions)]]
    wanted += [(f["key"], f"core.{f['path']}", f["label"]) for f in made.unresolved]
    rows, seen = [], set()
    for key, path, label in wanted:
        d = by_key.get(key)
        if d is None or (key, path) in seen:
            continue  # its part did not travel
        seen.add((key, path))
        old = _get(d, path)
        if f"{key}:{path}" in values:
            _set(d, path, _typed(old, values[f"{key}:{path}"]))
        shown = _get(d, path)
        options = next((f["options"] for f in made.fields
                        if f["key"] == key and f"core.{f['path']}" == path), [])  # fmt: skip
        rows.append({"key": key, "path": path, "label": label, "value": _show(shown),
                     "options": options, "missing": shown in (None, "", [])})  # fmt: skip
    if prefix:
        _prefix(made.definitions, prefix)
    return made, rows


def _prefix(definitions: list[dict], prefix: str) -> None:
    """Every name starts with `prefix-`, and what points at a name follows it."""
    names = {d["key"] for d in definitions}
    new = lambda key: f"{prefix}-{key}"[:40].rstrip("-")
    for d in definitions:
        d["key"] = new(d["key"])
        for link in d["links"]:
            link["to"] = new(link["to"]) if link["to"] in names else link["to"]
        for rule in d["core"].get("rules") or []:
            if rule.get("peer") in names:
                rule["peer"] = new(rule["peer"])
        for listener in d["core"].get("listeners") or []:
            if listener.get("certificate_key") in names:
                listener["certificate_key"] = new(listener["certificate_key"])
