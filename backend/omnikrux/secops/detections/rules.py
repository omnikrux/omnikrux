"""The built-in detection rules (S7c) and their matchers. Pure: no network, no database.

A matcher looks at one event and returns the first rule it matches (or None). Who may see the
actor is decided by the API, not here. Wording helps people find and check; it promises nothing."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from urllib.parse import urlsplit

from omnikrux.secops.rules.base import mask, register

NIGHT = {"from": "22:00", "to": "06:00"}
SAYS_RAW = 1500  # characters of an event's own parameters kept for the raw view


@dataclass(frozen=True)
class Rule:
    id: str
    title: str
    source: str  # omnikrux, cloud, events, falco, k8saudit
    severity: str
    why: str
    check: str
    night: bool = False  # the rule has the night window and production only settings


@dataclass
class Match:
    rule_id: str
    severity: str
    actor: str | None
    actor_kind: str  # user, service, root, role, unknown
    place: dict
    place_key: str
    fields: dict


@dataclass
class Ctx:
    """What a matcher needs besides the event: rule settings, production clusters, connected registries."""

    settings: dict[str, dict] = field(default_factory=dict)
    prod: set[str] = field(default_factory=set)  # ids of clusters whose environment is production
    registries: set[str] = field(default_factory=set)

    def night_prod(self, rule_id: str, when: datetime, cluster: str) -> bool:
        s = {**DEFAULTS, **self.settings.get(rule_id, {})}
        if s["production_only"] and cluster not in self.prod:
            return False
        return is_night(when, s["night"]["from"], s["night"]["to"])


SECRET_KEY = re.compile(r"pass|secret|token|key|credential", re.IGNORECASE)
DEFAULTS = {"night": NIGHT, "production_only": True}
# The Trivy operator writes reports all day; its own API calls would bury every real alert.
OTHER_DEFAULTS = {"leave_out_trivy": True}


def defaults(rule: "Rule") -> dict:
    if rule.night:
        return DEFAULTS
    return OTHER_DEFAULTS if rule.id == "det.falco-other" else {}


def _r(id, title, source, severity, why, check, night=False):
    return Rule(f"det.{id}", title, source, severity, why, check, night)


RULES: dict[str, Rule] = {r.id: r for r in [
    _r("cloud-root-signin", "Cloud root account signed in", "cloud", "critical",
       "The root account can do anything and cannot be limited. Nobody should use it day to day.",
       "Was this you? If not, change the root password and MFA now and check what it did."),
    _r("cloud-root-key", "Access key made for the root account", "cloud", "critical",
       "A root key works without MFA and cannot be limited, so a leak is the worst case.",
       "Delete the key unless you really need it, and look at who made it."),
    _r("cloud-logging-off", "Cloud audit logging turned off or deleted", "cloud", "critical",
       "Without the audit log, what happens next in this account leaves no trace.",
       "Turn it back on, then ask who stopped it and why."),
    _r("cloud-new-key", "New access key made for a user", "cloud", "medium",
       "A long-lived key is a way in that does not need a sign-in.",
       "Check the key was expected, and that its owner needs one."),
    _r("cloud-mfa-removed", "MFA removed from a user", "cloud", "high",
       "Without a second step, a stolen password is enough to sign in.",
       "Ask the user and put the MFA back."),
    _r("cloud-public-storage", "Bucket, container or storage made public", "cloud", "high",
       "Anyone on the internet may read what is in it.",
       "Check what it holds. If it is not meant to be public, close it."),
    _r("cloud-admin-port", "Firewall opened to the internet on an admin port", "cloud", "high",
       "Open SSH or RDP ports are tried by bots within minutes.",
       "Limit the rule to your own addresses or use a bastion or VPN."),
    _r("cloud-admin-policy", "Admin policy attached to a user or role", "cloud", "high",
       "Full rights make any stolen login a full takeover.",
       "Check who got it and give less if you can."),
    _r("omnikrux-exec-night", "Exec or node shell into a production cluster at night", "omnikrux", "high",
       "A shell in production at night is rare and leaves no change request.",
       "Ask who it was and what they did. The audit log has the record.", night=True),
    _r("omnikrux-compliance-off", "Compliance mode turned off", "omnikrux", "high",
       "Second approvers and the stricter rules stop applying.",
       "Check who did it and whether it was agreed."),
    _r("omnikrux-break-glass", "Break-glass approval used", "omnikrux", "high",
       "A break-glass sign-in skips the second person.",
       "Check the reason and that the account's password was reset."),
    _r("omnikrux-new-admin", "New Admin grant or service token made", "omnikrux", "medium",
       "New power in OmniKrux should be expected and have an owner.",
       "Check who made it and that it is needed."),
    _r("omnikrux-retention", "Audit retention shortened", "omnikrux", "medium",
       "A shorter audit log forgets sooner what happened.",
       "Check it was agreed and that you still keep what your rules need."),
    _r("events-registry", "Pods pulling images from a registry not connected in Security", "events", "medium",
       "Security does not scan images from a registry it does not know.",
       "Connect the registry in Security, or check why the pod uses it."),
    _r("falco-shell", "Falco: shell in a container", "falco", "high",
       "A shell inside a container is how people explore after a break-in. It is also what debugging looks like.",
       "Check who opened it. If it was not you or a teammate, look at the pod."),
    _r("falco-write-sensitive", "Falco: write below a system folder, or a sensitive file read", "falco", "high",
       "Programs rarely change system folders or read password files at run time.",
       "Look at the process in the alert and what the image should be doing."),
    _r("falco-miner", "Falco: crypto miner or known mining pool", "falco", "critical",
       "Miners use your servers and money, and usually mean someone else got in.",
       "Stop the pod and look at how the miner got there."),
    _r("falco-other", "Falco: any other alert, Warning and up", "falco", "medium",
       "Falco judged this behavior unusual for a container.",
       "Read the alert's text and check the pod."),
    _r("k8saudit-cluster-admin", "API audit: ClusterRoleBinding to cluster-admin made", "k8saudit", "high",
       "cluster-admin can do everything in the cluster.",
       "Check who was bound and who made it."),
    _r("k8saudit-exec-night", "API audit: exec into a production pod at night", "k8saudit", "high",
       "A shell in a production pod at night is rare. This one did not go through OmniKrux.",
       "Ask who it was and what they did.", night=True),
]}  # fmt: skip

register("any", [(r.id, r.severity, r.title) for r in RULES.values()], area="detections")  # type: ignore[arg-type]
PRIORITY = {"emergency": "critical", "alert": "critical", "critical": "critical", "error": "high",
            "warning": "medium"}  # fmt: skip


def is_night(when: datetime, start: str, end: str) -> bool:
    now = when.astimezone(UTC).hour * 60 + when.minute
    a, b = (int(x[:2]) * 60 + int(x[3:]) for x in (start, end))
    return a <= now < b if a < b else (now >= a or now < b)


def parse_time(text) -> datetime:
    d = datetime.fromisoformat(str(text))
    return (d if d.tzinfo else d.replace(tzinfo=UTC)).astimezone(UTC)


def tidy(data: dict) -> dict:
    """Raw fields for the screen: masked, each value capped."""
    out = {}
    for k, v in data.items():
        if v in (None, "", [], {}):
            continue
        if SECRET_KEY.search(str(k)):
            out[k] = "[hidden]"
            continue
        text = v if isinstance(v, str) else json.dumps(v, default=str)
        out[k] = mask(text)[: SAYS_RAW if k == "detail" else 500]
    return out


def _blob(value) -> str:
    return json.dumps(value, default=str).lower().replace(" ", "")


def _m(rule_id, actor, kind, place, key, fields, severity=None) -> Match:
    return Match(
        rule_id, severity or RULES[rule_id].severity, actor, kind, place, key, tidy(fields)
    )


# --- OmniKrux's own audit log ---------------------------------------------------------------


def omnikrux(rec: dict, ctx: Ctx) -> Match | None:
    if rec.get("outcome") != "succeeded":
        return None
    action, actor = str(rec.get("action")), rec.get("actor")
    target = rec.get("target") or {}
    det = (rec.get("detail") or {}).get("details") or {}
    kind = "service" if str(actor).startswith(("token", "omnikrux")) else "user"
    fields = {"action": action, "app": rec.get("app"), "message": (rec.get("detail") or {}).get("message"),
              "details": det}  # fmt: skip
    here = {"kind": "omnikrux", "cluster": None, "namespace": None, "resource": None}

    def make(rule_id, place=here, key="omnikrux"):
        return _m(rule_id, actor, kind, place, key, fields)

    if action == "compliance_off":
        return make("det.omnikrux-compliance-off")
    if action in ("shell", "node_shell"):
        cid = str(target.get("cluster_id") or "")
        if ctx.night_prod("det.omnikrux-exec-night", parse_time(rec["at"]), cid):
            place = {"kind": "cluster", "cluster": target.get("cluster"),
                     "namespace": target.get("namespace"), "resource": target.get("name")}  # fmt: skip
            return make("det.omnikrux-exec-night", place, f"cluster:{cid}")
    if action == "token_create" or (action == "grant_add" and det.get("role") == "admin"):
        return make("det.omnikrux-new-admin")
    if action == "audit_keep_change" and isinstance(det.get("days"), int):
        was = det.get("was")
        if isinstance(was, int) and (det["days"] or float("inf")) < (
            was or float("inf")
        ):  # 0 is for ever
            return make("det.omnikrux-retention")
    blob = _blob(det)
    if (
        '"break_glass":true' in blob
        or "break-glass" in blob
        or '"approver_sign_in":"break_glass"' in blob
    ):
        return make("det.omnikrux-break-glass")
    return None


# --- cloud audit events -----------------------------------------------------------------------

_ADMIN_PORT = re.compile(r"(?<!\d)(22|3389)(?!\d)")
_OPEN = ("0.0.0.0/0", "::/0", '"internet"', 'sourceaddressprefix":"*"')
_PUBLIC = ("allusers", "allauthenticatedusers", "authenticatedusers", '"principal":"*"', '"aws":"*"',
           "allowblobpublicaccess\":true")  # fmt: skip


def _cloud_rule(ev: dict) -> str | None:
    a = str(ev.get("action") or "").lower()
    b = _blob(ev.get("detail"))
    root = ev.get("actor_type") == "root"
    if a == "consolelogin" and root:
        return "cloud-root-signin"
    if a == "createaccesskey" and root:
        return "cloud-root-key"
    if (
        a in ("stoplogging", "deletetrail")
        or "diagnosticsettings/delete" in a
        or a.endswith("deletesink")
    ):
        return "cloud-logging-off"
    if a in ("deactivatemfadevice", "deletevirtualmfadevice"):
        return "cloud-mfa-removed"
    if a == "deletepublicaccessblock" or (
        a in ("putbucketacl", "putbucketpolicy") or "setiampolicy" in a or "storageaccounts/write" in a
    ) and any(p in b for p in _PUBLIC):  # fmt: skip
        return "cloud-public-storage"
    if (a in ("authorizesecuritygroupingress",) or "firewalls." in a or "securityrules/write" in a) and (
        any(o in b for o in _OPEN) and (_ADMIN_PORT.search(b) or '"ipprotocol":"-1"' in b or 'destinationportrange":"*"' in b)
    ):  # fmt: skip
        return "cloud-admin-port"  # shortcut: port ranges such as 0-65535 are not read, add when a provider sends them
    if (
        a in ("attachuserpolicy", "attachrolepolicy", "attachgrouppolicy")
        and "administratoraccess" in b
    ):
        return "cloud-admin-policy"
    if "setiampolicy" in a and "roles/owner" in b:
        return "cloud-admin-policy"
    if "roleassignments/write" in a and (
        "owner" in b or "8e3af657-a8ff-443c-a75c-2fe8c4bcb635" in b
    ):
        return "cloud-admin-policy"
    if a in ("createaccesskey", "createserviceaccountkey") or a.endswith(
        "serviceaccounts.keys.create"
    ):
        return "cloud-new-key"
    return None


def cloud(ev: dict, ctx: Ctx) -> Match | None:
    if ev.get("outcome") != "success":
        return None
    short = _cloud_rule(ev)
    if short is None:
        return None
    detail = ev.get("detail")
    fields = {"provider": ev.get("provider"), "region": ev.get("region"), "action": ev.get("action"),
              "source_ip": ev.get("source_ip"), "detail": json.dumps(detail, default=str) if detail else None}  # fmt: skip
    place = {
        "kind": "cloud",
        "account": ev.get("account_name"),
        "namespace": None,
        "resource": ev.get("resource"),
    }
    kind = (
        ev.get("actor_type")
        if ev.get("actor_type") in ("root", "user", "role", "service")
        else "unknown"
    )
    return _m(f"det.{short}", ev.get("actor"), kind, place, f"cloud:{ev.get('account_id')}", fields)


# --- Kubernetes events and Falco --------------------------------------------------------------

_PULL = re.compile(r'^Pulling image "([^"]+)"')


def image_host(image: str) -> str:
    head = image.split("/", 1)[0]
    return (
        head.lower()
        if "/" in image and ("." in head or ":" in head or head == "localhost")
        else "docker.io"
    )


def kube_event(ev: dict, cluster: dict, ctx: Ctx) -> Match | None:
    m = _PULL.match(str(ev.get("message") or "")) if ev.get("reason") == "Pulling" else None
    if not m or not ctx.registries:  # with no registry connected the rule would match every pull
        return None
    host = image_host(m[1])
    if host in ctx.registries:
        return None
    place = {
        "kind": "cluster",
        "cluster": cluster["name"],
        "namespace": ev.get("namespace"),
        "resource": ev.get("name"),
    }
    return _m("det.events-registry", None, "service", place, f"cluster:{cluster['id']}:{ev.get('namespace')}",
              {"image": m[1], "registry": host, "event": ev.get("message")})  # fmt: skip


def falco(al: dict, cluster: dict, ctx: Ctx) -> Match | None:
    name = str(al.get("rule") or "").lower()
    f = al.get("fields") or {}
    out = str(al.get("output") or "")
    when = parse_time(al["time"])
    res = str(f.get("ka_resource") or "").lower()
    verb = str(f.get("ka_verb") or "").lower()
    rule = None
    if al.get("source") == "k8saudit":
        if (
            verb == "create"
            and res == "clusterrolebindings"
            and "cluster-admin" in (out + str(f.get("ka_name"))).lower()
        ):
            rule = "det.k8saudit-cluster-admin"
        elif ("exec" in res or "exec" in name) and "omnikrux" not in str(f.get("ka_user") or "").lower() and ctx.night_prod(
            "det.k8saudit-exec-night", when, cluster["id"]
        ):  # fmt: skip
            rule = "det.k8saudit-exec-night"
    severity = None
    if rule is None:
        if any(k in name for k in ("miner", "mining", "crypto")):
            rule = "det.falco-miner"
        elif "shell in container" in name or name.startswith("terminal shell"):
            rule = "det.falco-shell"
        elif any(k in name for k in ("write below", "sensitive file")):
            rule = "det.falco-write-sensitive"
        else:
            severity = PRIORITY.get(str(al.get("priority") or "").lower())
            if severity is None:
                return None
            rule = "det.falco-other"
            user = str(f.get("ka_user") or "")
            # shortcut: the operator's default service account name; a renamed one still shows
            if (
                {**OTHER_DEFAULTS, **ctx.settings.get(rule, {})}["leave_out_trivy"]
                and user.startswith("system:serviceaccount:")
                and user.endswith(":trivy-operator")
            ):
                return None
    actor = f.get("ka_user") or f.get("user")
    ns, pod = f.get("k8s_ns"), f.get("k8s_pod")
    place = {
        "kind": "cluster",
        "cluster": cluster["name"],
        "namespace": ns,
        "resource": pod or f.get("ka_name"),
    }
    fields = {"falco_rule": al.get("rule"), "priority": al.get("priority"), "output": out, **f}
    return _m(rule, actor, "user" if actor else "unknown", place, f"cluster:{cluster['id']}:{ns or ''}:{pod or ''}",
              fields, severity)  # fmt: skip


def hosts_of(registries: list[tuple[str, str | None]]) -> set[str]:
    """Registry hosts from (kind, base_url) rows."""
    out: set[str] = set()
    for kind, url in registries:
        if kind == "ghcr":
            out.add("ghcr.io")
        elif kind == "dockerhub":
            out |= {"docker.io", "index.docker.io", "registry-1.docker.io"}
        elif url and (host := urlsplit(url).netloc):
            out.add(host.lower())
    return out
