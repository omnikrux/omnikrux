"""What every cloud reader shares: what it finds, what it reports, and how it reaches the cloud.

A reader is a module with two coroutines:

    async def collect(ctx: Ctx) -> Collected       # the whole account, for the background sync
    async def detail(ctx: Ctx, found: Stored) -> Detail   # one resource, read live when opened

Readers only read. They never change a cloud account, never turn on an API, and never log what
the hub lends. A failure the user can fix becomes a `notice` or a `problem`, not an exception;
an exception (`CloudError`) means the whole account failed this time.
"""

import asyncio
import hashlib
import json
import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.cloud.http import CloudError, CloudHttp

KINDS = ("vm", "disk", "network", "firewall", "database", "bucket", "dns", "lb", "certificate",
         "kubernetes")  # fmt: skip
BACKOFF_SECONDS = (2.0, 5.0, 15.0)
RETRY_STATUSES = {429, 503}


@dataclass
class Found:
    """One resource as a cloud listed it. `type` is the cloud's own type name; `kind` is one of
    KINDS or None. `facts` holds what the needs-a-look rules read:
    public (bool), expires (ISO time), disks (int, VMs only; unknown means it holds its boot disk),
    owner (str)."""

    native_id: str
    name: str
    type: str
    kind: str | None
    scope: str  # the subscription, project, compartment or AWS account it lives in
    region: str | None = None
    state: str | None = None  # lower case: running, stopped, deallocated, available, ...
    tags: dict[str, str] = field(default_factory=dict)
    created_at: datetime | None = None
    ips: list[str] = field(default_factory=list)
    facts: dict[str, Any] = field(default_factory=dict)
    props: dict | None = None  # the describe document; redacted by the sync before it is kept
    cells: dict[str, Any] = field(default_factory=dict)  # typed columns (catalog.COLUMNS)
    parent: str | None = None  # native id of the resource it belongs to
    ownership: str | None = None  # cloud_made or elsewhere; None is codable
    reason: str | None = None  # one line on why, with ownership
    partial: bool = False  # listed but not read: the sync keeps what an earlier read saw


@dataclass
class Notice:
    code: str  # search_off, permission, ...
    message: str
    link: str | None = None


@dataclass
class Collected:
    resources: list[Found]
    scopes: int  # subscriptions, projects, compartments or AWS accounts reached
    notices: list[Notice] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)  # partial: the account still synced
    # {service, region, status, count, action, message}; status read, denied, not_enabled, failed
    coverage: list[dict] = field(default_factory=list)
    regions: list[dict] = field(default_factory=list)  # {region, enabled}
    # (type prefix, region or None) a read failed or was refused for: its old rows are kept
    unread: set[tuple[str, str | None]] = field(default_factory=set)
    unread_scopes: set[str] = field(default_factory=set)  # the same, for a whole subscription
    unread_regions: set[str] = field(default_factory=set)  # and for a whole region
    # set when a search over every type failed: rows of any other type are kept
    only_read: frozenset[str] | None = None


@dataclass
class Stored:
    """A resource as the app keeps it, handed to `detail`."""

    native_id: str
    name: str
    type: str
    kind: str | None
    scope: str
    region: str | None


@dataclass
class Detail:
    fields: list[tuple[str, str]]
    sections: list[dict] = field(default_factory=list)  # {title, columns, rows}
    facts: dict[str, Any] = field(default_factory=dict)  # written back to the resource
    rich: bool = True


@dataclass
class Ctx:
    """How a reader reaches its cloud. `creds()` is the hub's short-lived handover (cached by
    the app until shortly before it expires); `sign` asks the hub to sign one OCI read."""

    account: dict  # {id, provider, name, scope} as the hub lists it
    creds: Callable[[], Awaitable[dict]]
    http: CloudHttp
    endpoints: CloudEndpoints
    sign: Callable[[str, str, bytes], Awaitable[dict]]
    aws_call: Callable[..., Any]  # omnikrux.cloud.aws._call, run in a thread
    phase: Callable[[str], None] = lambda _text: None  # "Finding subscriptions", shown in the UI
    sleep: Callable[[float], Awaitable[None]] = asyncio.sleep
    # scan progress: (service, region, status, count); waiting, reading, done, denied, ...
    step: Callable[[str, str, str, int | None], None] = lambda *_args: None


async def backoff(ctx: Ctx, call: Callable[[], Awaitable[Any]]) -> Any:
    """Retries a call the cloud throttled (429, or 503 as EC2 says it), waiting longer each time."""
    for wait in (*BACKOFF_SECONDS, None):
        try:
            return await call()
        except CloudError as exc:
            if wait is None or exc.status not in RETRY_STATUSES:
                raise
            await ctx.sleep(wait)


def pick(data: Any, path: str) -> Any:
    """`pick(x, "a.b.0.c")`: the value at a dotted path, or None."""
    for part in path.split("."):
        if isinstance(data, dict):
            data = data.get(part)
        elif isinstance(data, list) and part.isdigit() and int(part) < len(data):
            data = data[int(part)]
        else:
            return None
    return data


def text(value: Any) -> str | None:
    """A field value as shown: None and empty stay out, lists are joined."""
    if value is None or value == "" or value == [] or value == {}:
        return None
    if isinstance(value, bool):
        return "Yes" if value else "No"
    if isinstance(value, list):
        return ", ".join(str(item) for item in value if item not in (None, ""))
    if isinstance(value, datetime):  # ISO, so the screens show it like their other dates
        return value.isoformat()
    return str(value)


def fields_from(raw: dict, wanted: list[tuple[str, str]]) -> list[tuple[str, str]]:
    """The labelled values present in `raw`, in order."""
    return [(label, shown) for label, path in wanted if (shown := text(pick(raw, path)))]


def parse_time(value: Any) -> datetime | None:
    if isinstance(value, datetime):
        return value
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value)
    except ValueError:
        return None


_PROTOCOLS = {"-1": "all", "*": "all", "ALL": "all", "6": "TCP", "17": "UDP", "1": "ICMP"}


def rule_row(out: bool, allow: bool, proto: Any, ports: Any, peers: Any) -> list[str]:
    """One firewall rule as a table row: ["In", "Allow TCP 443 from 0.0.0.0/0"]."""
    proto = _PROTOCOLS.get(str(proto).upper(), str(proto).upper())
    shown = text(ports)
    peer = text(peers) or "anywhere"
    rule = f"{'Allow' if allow else 'Deny'} {proto}{f' {shown}' if shown else ''}"
    return ["Out" if out else "In", f"{rule} {'to' if out else 'from'} {peer}"]


def firewall_section(rows: list[list[str]]) -> list[dict]:
    return (
        [{"title": "Firewall rules", "columns": ["Direction", "Rule"], "rows": rows}]
        if rows
        else []
    )


# ---------------------------------------------------------------- debug (L2)
#
# A cloud's debug reader is a module `providers/<cloud>_debug.py` with five coroutines, all
# read-only and free (describe, list, audit history, IAM reads; never metrics or analyzers):
#
#     async def endpoint(ctx, found: Stored) -> list[net.End]   # VM, database or load balancer
#     async def history(ctx, found: Stored, cursor: str | None) -> History
#     async def health(ctx, found: Stored) -> Health
#     async def access(ctx, found: Stored) -> Access            # who can act on it (identity)
#     async def canvas(ctx, network: Stored) -> Canvas          # one VPC, VNet, network or VCN
#
# A missing permission raises CloudError(status=403, code="no_permission") whose message names
# the exact grant ("Grant cloudtrail:LookupEvents to this AWS login."). A type a function does
# not cover raises `Unsupported` with plain words.


class Unsupported(Exception):
    """This check does not apply to this kind of resource; the message says so."""


@dataclass
class Event:
    at: datetime
    who: str | None  # user, role or service
    action: str  # plain words: "Stop instances"
    source_ip: str | None
    raw: dict  # the cloud's own event, `scrub`bed
    failed: bool = False


@dataclass
class History:
    events: list[Event]  # newest first
    next: str | None  # cursor for the next page
    window: str  # how far back the cloud keeps it: "90 days"


AUDIT_MAX_PAGES = (
    100  # pages one account read may take, kept or not; past it the read says more is left
)
DETAIL_BYTES = 4000  # a bigger request is left out, never cut in the middle


def audit_row(
    id: str | None,
    at: datetime,
    actor: str | None,
    actor_type: str,
    action: str,
    resource: str | None,
    ip: str | None,
    failed: bool,
    region: str | None,
    service: str | None,
    request: Any = None,
) -> dict:
    """One management event for Security, in the shape `/internal/audit-events` answers. The
    request is `scrub`bed (secret-sounding keys dropped); the cloud's reply is never kept."""
    detail: dict = {"service": service, "request": redact(request) if request else None}
    if len(json.dumps(detail, default=str)) > DETAIL_BYTES:
        detail = {"service": service, "request": None, "trimmed": True}
    key = id or hashlib.sha256(f"{at.isoformat()}|{actor}|{action}|{resource}".encode()).hexdigest()
    return {"id": str(key), "at": at, "actor": actor or "unknown", "actor_type": actor_type,
            "action": action, "resource": resource, "source_ip": ip,
            "outcome": "failure" if failed else "success", "region": region,
            "detail": json.loads(json.dumps(detail, default=str))}  # fmt: skip


@dataclass
class Check:
    name: str  # "System status check"
    status: str  # ok, bad, wait, unknown
    text: str  # "Passed", "Impaired since 10:02"


@dataclass
class Health:
    state: str | None  # lower case, as the cloud says it now
    checks: list[Check] = field(default_factory=list)


@dataclass
class Grant:
    who: str  # "Role deploy", "User alice@example.com", "Group ops"
    can: str  # "can delete and change it"
    via: str  # "bucket policy", "policy deploy-s3 attached to the role"
    native_id: str | None = None  # the role, policy or assignment, for a link
    unsure: str | None = None  # why OmniKrux is not sure ("a condition applies: aws:SourceIp")
    deny: bool = False  # a statement that takes the right away


@dataclass
class Access:
    grants: list[Grant]
    notes: list[str] = field(default_factory=list)  # what was not read ("inline policies")


@dataclass
class Block:
    id: str  # native id; matches the local copy where the resource is listed there
    name: str
    kind: str  # network, subnet, vm, database, lb, gateway, peer, other, or a loose type name
    parent: str | None = None  # the block it sits in


@dataclass
class Line:
    a: str
    b: str
    kind: str  # rule, route, peering, target, dns
    label: str = ""


@dataclass
class Canvas:
    blocks: list[Block]
    lines: list[Line]
    notes: list[str] = field(default_factory=list)  # what is not drawn, in plain words


_SECRET_WORDS = (
    "secret",
    "password",
    "passwd",
    "token",
    "credential",
    "privatekey",
    "accesskey",
    "sessionkey",
    "authorization",
    "cookie",
    "apikey",
    "connectionstring",
    "signature",
)
HIDDEN_VALUES = (
    "startup-script",
    "startupscript",
    "user-data",
    "userdata",
)  # metadata entries named for scripts


def scrub(raw: Any) -> Any:
    """An audit event as shown: every value under a key that sounds secret is dropped."""
    if isinstance(raw, dict):
        label = str(raw.get("name") or raw.get("key") or "").lower().replace("_", "")
        hide = label in HIDDEN_VALUES or any(w in label for w in _SECRET_WORDS)  # a {name, value}
        return {
            k: scrub(v)
            for k, v in raw.items()
            if not any(w in str(k).lower().replace("_", "") for w in _SECRET_WORDS)
            and not (hide and k == "value")
        }
    if isinstance(raw, list):
        return [scrub(v) for v in raw]
    return raw


_VARIABLES = {"environment", "environmentvariables", "variables"}  # names stay, values go
_SCRIPTS = {"userdata", "user-data", "headervalue"}  # CloudFront origin headers carry keys
_CONNECTION = re.compile(r"(?i)(://[^/\s:@]+:)[^@\s/]+@|((?:password|pwd)\s*=\s*)[^;\s]+")
HIDDEN = "(hidden)"


def redact(doc: Any) -> Any:
    """A properties document as it may be kept and shown: `scrub`, then environment values,
    user data and passwords inside connection strings are hidden. Times become ISO text and
    bytes are dropped, so the result is plain JSON."""
    return _redact(scrub(doc))


def _redact(doc: Any) -> Any:
    if isinstance(doc, dict):
        out = {}
        for key, value in doc.items():
            label = str(key).lower().replace("_", "")
            if label in _SCRIPTS:
                value = HIDDEN
            elif label in _VARIABLES and isinstance(value, dict):
                value = {k: v if isinstance(v, dict | list) else HIDDEN for k, v in value.items()}
            elif label in _VARIABLES and isinstance(value, list):
                value = [{"name": v.get("name"), "value": HIDDEN} if isinstance(v, dict) else HIDDEN
                         for v in value]  # fmt: skip
            out[str(key)] = _redact(value)
        return out
    if isinstance(doc, list | tuple):
        return [_redact(v) for v in doc]
    if isinstance(doc, datetime):
        return doc.isoformat()
    if isinstance(doc, bytes | bytearray):
        return None
    if isinstance(doc, str):
        return _CONNECTION.sub(
            lambda m: (m.group(1) or m.group(2)) + HIDDEN + ("@" if m.group(1) else ""), doc
        )
    if doc is None or isinstance(doc, bool | int | float):
        return doc
    return str(doc)  # Decimal and the like


_MANAGERS = ("managed-by", "managed_by", "managedby")


def owned_elsewhere(tags: dict[str, str]) -> str | None:
    """Why a resource belongs to another tool, from the tags those tools leave, or None.
    `managed-by: omnikrux` is OmniKrux's own tag, never elsewhere."""
    lowered = {str(k).lower(): str(v).strip() for k, v in tags.items()}
    if stack := lowered.get("aws:cloudformation:stack-name"):
        return f"Managed by CloudFormation stack {stack}."
    for key in _MANAGERS:
        tool = lowered.get(key)
        if tool and tool.lower() != "omnikrux":
            return f"Managed by {tool}."
    if lowered.get("terraform", "").lower() in ("true", "yes", "1"):
        return "Managed by Terraform."
    return None


def plain_action(name: str) -> str:
    """ "StopInstances" -> "Stop instances"; "v1.compute.instances.setLabels" -> "Set labels
    (instances)"; words stay words."""
    if not name or " " in name:
        return name or "Unknown action"
    parts = name.split(".")
    words = "".join(f" {c.lower()}" if c.isupper() else c for c in parts[-1]).strip()
    words = words[:1].upper() + words[1:]
    return f"{words} ({parts[-2]})" if len(parts) > 2 else words


def can_text(verbs: set[str]) -> str:
    """Neutral verbs (all, delete, change, read, use) as one phrase: "can delete and change it"."""
    if "all" in verbs:
        return "can do anything with it"
    shown = [w for w in ("delete", "change", "use", "read") if w in verbs]
    return f"can {' and '.join(shown)} it" if shown else "has some rights on it"


def verb_of(action: str) -> str:
    """One cloud action name ("s3:DeleteBucket", "Microsoft.Compute/virtualMachines/delete",
    "*") as a neutral verb."""
    tail = action.replace("/", ":").rsplit(":", 1)[-1].lower()
    if tail == "*" or action == "*":
        return "all"
    if tail.startswith(("delete", "terminate", "remove", "destroy")):
        return "delete"
    if tail.startswith(("get", "list", "describe", "read", "head", "lookup", "search", "view")):
        return "read"
    if tail.startswith(("action", "start", "stop", "reboot", "restart", "connect", "invoke")):
        return "use"
    return "change"
