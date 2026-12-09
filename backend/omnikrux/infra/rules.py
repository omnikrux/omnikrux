"""Plain rules over one resource: its suggested service and environment, what needs a look,
and the lower-case text search matches. No I/O."""

import hashlib
from datetime import datetime, timedelta

from omnikrux.infra.models import utc

SERVICE_TAGS = ("service", "app", "application", "project")
ENV_TAGS = ("env", "environment", "stage")
OWNER_TAGS = ("owner", "team", "contact")
TEAM_TAGS = ("team",)
PROTECTED = ("prod", "production")
PLACEHOLDERS = ("unknown", "none", "tbd", "n/a")  # a tag value that says nothing
DEV_ORDER = ("dev", "development", "test", "testing", "qa", "staging", "stage", "uat", "preprod")
STOPPED = ("stopped", "deallocated")
CERT_DAYS = 30

LOOK_TEXT = {
    "open_admin_ports": ("resource is open to the internet on admin ports",
                         "resources are open to the internet on admin ports"),
    "public_buckets": ("bucket is open to the internet", "buckets are open to the internet"),
    "stopped_vms": ("stopped VM still holds disks", "stopped VMs still hold disks"),
    "unattached_disks": ("disk is attached to nothing", "disks are attached to nothing"),
    "waste": ("thing to clean up", "things to clean up"),
    "no_owner": ("resource has no owner tag", "resources have no owner tag"),
    "certs_expiring": ("certificate expires within 30 days", "certificates expire within 30 days"),
    "accounts_failing": ("cloud account failed its last sync", "cloud accounts failed their last sync"),
    "search_off": ("cloud account has its search API off", "cloud accounts have their search API off"),
}  # fmt: skip


def resource_id(account_id: str, native_id: str) -> str:
    return hashlib.sha256(f"{account_id}\n{native_id}".encode()).hexdigest()[:24]


def tag(tags: dict[str, str], keys: tuple[str, ...]) -> str | None:
    """The first value among `keys` that says something, keys compared without case; lower-cased."""
    lowered = {str(k).lower(): str(v).strip() for k, v in tags.items()}
    for key in keys:
        value = lowered.get(key, "").lower()
        if value and value not in PLACEHOLDERS:
            return value
    return None


def protected(environment: str) -> bool:
    """prod, production, and their regional names (prod-euw)."""
    name = environment.lower()
    return name in PROTECTED or name.startswith(tuple(f"{p}-" for p in PROTECTED))


def looks(
    kind: str | None,
    state: str | None,
    tags: dict,
    facts: dict,
    now: datetime,
    type_: str = "",
    made: bool = False,
) -> str:
    """The needs-a-look codes of one resource, as " code code " for a LIKE match."""
    found = []
    if facts.get("open_ports"):  # SSH, RDP or a database port open to 0.0.0.0/0 or ::/0
        found.append("open_admin_ports")
    if kind == "bucket" and facts.get("public") is True:
        found.append("public_buckets")
    if kind == "vm" and state in STOPPED and facts.get("disks", 1) > 0:
        found.append("stopped_vms")
    # "available" means unattached only on EC2; Azure says "unattached" itself
    if kind == "disk" and (
        state == "unattached" or (state == "available" and type_ == "ec2:volume")
    ):
        found.append("unattached_disks")
    if not made and kind is not None and tag(tags, OWNER_TAGS) is None:  # nobody owns defaults
        found.append("no_owner")
    expires = facts.get("expires")
    if kind == "certificate" and isinstance(expires, str):
        try:
            when = utc(datetime.fromisoformat(expires))
        except ValueError:
            when = None
        if when is not None and when <= now + timedelta(days=CERT_DAYS):
            found.append("certs_expiring")
    return " " + " ".join(found) + " " if found else " "


LOOK_ONE = {
    "open_admin_ports": "Open to the internet on admin ports",
    "public_buckets": "Open to the internet",
    "stopped_vms": "Stopped, still holds disks",
    "unattached_disks": "Attached to nothing",
    "no_owner": "No owner tag",
    "certs_expiring": "Expires within 30 days",
}


BAD = ("open_admin_ports",)  # looks shown red; the rest are amber


def look_list(codes: str) -> list[dict]:
    """One resource's looks as the screens show them."""
    return [{"code": c, "text": LOOK_ONE.get(c, c),
             "tone": "bad" if c in BAD else "warn"} for c in codes.split()]  # fmt: skip


def look_text(code: str, count: int) -> str:
    one, many = LOOK_TEXT[code]
    return f"{count} {one if count == 1 else many}"


def tags_text(tags: dict) -> str:
    return "".join(f"\n{str(k).lower()}={str(v).lower()}" for k, v in tags.items())


def search_text(parts: list, tags: dict, ips: list) -> str:
    words = [str(p) for p in parts if p] + [str(ip) for ip in ips]
    words += [f"{k}={v}" for k, v in tags.items()]
    return " ".join(words).lower()


def env_order(environments: set[str]) -> list[str]:
    """dev-like first, then the others by name, prod-like last."""

    def rank(env: str) -> tuple:
        if protected(env):
            return (2, 0, env)
        if env in DEV_ORDER:
            return (0, DEV_ORDER.index(env), env)
        return (1, 0, env)

    return sorted(environments, key=rank)
