"""Cloudflare: a DNS zone with its records and a certificate pack as cloudflare/cloudflare
resources. The API token reaches the provider in `CLOUDFLARE_API_TOKEN`, so no block names it, and
the account id is a scope variable."""

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.infra.codegen.base import Broken, One, ident
from omnikrux.infra.codegen.hcl import Ref

SOURCE, VERSION = "cloudflare/cloudflare", "5.29.0"


def provider(region: str, scope) -> dict:
    return {}  # the token and the API address come from the environment


def _zone_of(o: One, domain: str) -> dict:
    """The zone of this environment the name belongs to: the longest matching domain."""
    zones = [
        d for d in o.doc.defs.values()
        if d.get("type") == "dns_zone" and d.get("provider") == "cloudflare"
    ]  # fmt: skip
    own = [z for z in zones if domain == z["core"].get("domain")
           or domain.endswith("." + str(z["core"].get("domain")))]  # fmt: skip
    if not own:
        raise Broken(f"{o.key}: add a DNS zone for {domain} to this environment first")
    return max(own, key=lambda z: len(z["core"]["domain"]))


def dns_zone(o: One) -> None:
    domain = o.core.get("domain")
    ref = o.resource("cloudflare_zone", {
        "name": domain,
        "account": o.new({"id": o.d["_account"]}),
    }, extras=True, keep=("account",))  # fmt: skip
    if o.adopted:  # its records are in Cloudflare already
        return
    for r in o.core.get("records") or []:
        name = r.get("name") or "@"
        full = domain if name == "@" else f"{name}.{domain}"
        for index, value in enumerate(r.get("values") or []):
            priority = None
            if r["type"] == "MX" and " " in str(value):
                priority, value = str(value).split(" ", 1)
                if not priority.isdigit():
                    raise Broken(f"{o.key}: an MX value is a priority and a host, as 10 mx.")
                priority = int(priority)
            o.resource("cloudflare_dns_record", {
                "zone_id": Ref(f"{ref}.id"),
                "name": full,
                "type": r["type"],
                "content": value,
                "ttl": r.get("ttl") or 1,  # 1 is Cloudflare's own "automatic"
                "priority": priority,
            }, suffix=o.record_suffix(f"{name}_{r['type']}_{index}"))  # fmt: skip


def certificate(o: One) -> None:
    domains = o.core.get("domains") or []
    zone = _zone_of(o, domains[0]) if domains else None
    zone_ref = Ref(f"cloudflare_zone.{ident(zone['key'])}.id") if zone else None
    o.resource("cloudflare_certificate_pack", {
        "zone_id": zone_ref,
        "type": o.new("advanced"),
        "certificate_authority": o.new("lets_encrypt"),
        "validation_method": o.new("txt"),
        "validity_days": o.new(90),
        "hosts": domains,
    }, extras=True, keep=("type", "certificate_authority", "validation_method",
                          "validity_days"))  # fmt: skip


TYPES = {f.__name__: f for f in (dns_zone, certificate)}


def import_id(type_: str, native: str) -> str:
    """The scan's `zones/<zone>/records/<id>` as the provider imports it: two parts joined by a
    slash; a zone alone by its id; a bucket by account, name and jurisdiction."""
    parts = native.split("/")
    if parts[0] == "buckets":
        return "/".join(parts[1:4])
    if len(parts) == 4:
        return f"{parts[1]}/{parts[3]}"
    return parts[1]


def local_env(endpoints: CloudEndpoints) -> dict[str, str]:
    """Where a fake API is; nothing for the real one."""
    if endpoints.cloudflare_api == CloudEndpoints.cloudflare_api:
        return {}
    return {"CLOUDFLARE_BASE_URL": endpoints.cloudflare_api}
