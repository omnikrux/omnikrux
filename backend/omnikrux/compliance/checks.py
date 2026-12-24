"""The checks of "Get ready for ISO 27001 and SOC 2". Each reads the facts the hub
gives (GET /internal/compliance) and passes, fails or could not be read; a fact the hub does not
share yet, or gave as unknown, is never a pass. Pure functions: `scan.py` reads the facts and keeps
the results. The ids follow the G0 gap report (H: the hub, K: clusters)."""

import re
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal

from omnikrux.security.identity import Identity, can

Status = Literal["pass", "fail", "unread"]
Severity = Literal["blocker", "warning", "task"]

SWITCH = "Turning compliance mode on sets this."
ATTEST_DAYS = 365  # an attestation counts for a year, then it is asked again


class Unread(Exception):
    """A fact the hub did not give, or gave as unknown."""

    def __init__(self, said: str, anon: str | None = None) -> None:
        super().__init__(said)
        self.anon = anon or said  # the same without people's names


def _value(facts: dict, part: str, key: str) -> Any:
    for item in facts.get(part) or []:
        if item.get("id") == key:
            if item.get("value") == "unknown":
                raise Unread(f"OmniKrux could not tell {key.replace('_', ' ')}.")
            return item.get("value")
    raise Unread(f"The hub does not share {key.replace('_', ' ')} yet.")


def setting(facts: dict, key: str) -> Any:
    return _value(facts, "settings", key)


def fact(facts: dict, key: str) -> Any:
    return _value(facts, "checks", key)


def number(facts: dict, key: str) -> int:
    """A setting that counts: a whole number, never a bool (False == 0 would read as for ever)."""
    value = setting(facts, key)
    if type(value) is not int:
        raise TypeError(key)
    return value


@dataclass(frozen=True)
class Check:
    id: str
    title: str
    severity: Severity
    controls: tuple[str, ...]
    fix: dict
    test: Callable[..., tuple[bool, str]]  # (facts) or (summary, now): passes, and in words
    attest: bool = False  # OmniKrux can't see it: a person confirms it


def _sso(f: dict) -> tuple[bool, str]:
    on = fact(f, "sso") is True
    return on, "Single sign-on is set up." if on else "No single sign-on is set up."


def _totp(f: dict) -> tuple[bool, str]:
    if fact(f, "totp") is True:
        return True, "The break-glass account has an authenticator."
    if setting(f, "totp") == "required":
        return True, "Required: the break-glass account enrols one at its next sign-in."
    return False, "The break-glass account has no authenticator, and one is optional."


def _timeouts(f: dict) -> tuple[bool, str]:
    idle, hours = number(f, "idle_timeout"), number(f, "session_length")
    return idle <= 30 and hours <= 12, f"Idle timeout {idle} minutes, sessions last {hours} hours."


def _tokens(f: dict) -> tuple[bool, str]:
    days = number(f, "token_days")
    return days <= 90, f"Service tokens may last up to {days} days."


def _retention(f: dict) -> tuple[bool, str]:
    days = number(f, "audit_retention")
    if days == 0:
        return True, "Audit records are kept for ever."
    return days >= 400, f"Audit records are kept {days} days."


def _chain(f: dict) -> tuple[bool, str]:
    chain = fact(f, "chain")
    return chain == "intact", f"The audit chain is {chain}."


def _stream(f: dict) -> tuple[bool, str]:
    words = {
        "audit_stream": "audit events to the hub's output",
        "chain_watch": "the daily chain check",
        "security_events": "security events to the default channel",
    }
    off = [said for key, said in words.items() if setting(f, key) is not True]
    return not off, f"Off: {', '.join(off)}." if off else "Audit events are streamed and watched."


def _https(f: dict) -> tuple[bool, str]:
    address = fact(f, "public_address")
    if not isinstance(address, str) or not address:
        raise Unread("The hub does not share its public address yet.")
    return address.startswith("https://"), f"The public address is {address}."  # as the hub asks


def _key(f: dict) -> tuple[bool, str]:
    where = fact(f, "key_source")
    if where == "environment":
        return True, "The secret key comes from the environment."
    return False, "The secret key is a file in the data folder, next to the data it protects."


def _backups(f: dict) -> tuple[bool, str]:
    recent = fact(f, "backup_recent") is True and fact(f, "restore_test_recent") is True
    said = (
        f"Last backup: {fact(f, 'last_backup')}. Last restore test: {fact(f, 'last_restore_test')}."
    )
    return recent, said


def _hardening(f: dict) -> tuple[bool, str]:
    parts: dict[str, Callable[[Any], bool]] = {
        "uid": lambda v: type(v) is int and v != 0,
        "capabilities": lambda v: v == "none",
        "read_only_root": lambda v: v is True,
    }
    seen, unknown = {}, None
    for key, ok in parts.items():
        try:
            seen[key] = ok(fact(f, key))
        except Unread as exc:
            unknown = exc
    said = ", ".join(
        f"{key.replace('_', ' ')} {'ok' if ok else 'not ok'}" for key, ok in seen.items()
    )
    if all(seen.values()) and unknown is not None:
        raise unknown
    return all(seen.values()), f"Container: {said}."


def _plain(f: dict) -> tuple[bool, str]:
    if "plain_connections" not in f:
        raise Unread("The hub does not share which connections are unencrypted yet.")
    found = len([c["name"] for c in f["plain_connections"]])  # no names: every Viewer reads this
    return (
        not found,
        f"Unencrypted connections: {found}." if found else "No unencrypted connections.",
    )


def _access(f: dict, key: str) -> Any:
    access = f.get("access")
    if not isinstance(access, dict) or key not in access:
        raise Unread("The hub does not share who holds what yet.")
    return access[key]


def _names(f: dict, ids) -> str:
    named = {p.get("id"): p.get("name") or p.get("id") for p in _access(f, "people")}
    return ", ".join(sorted(str(named.get(i, i)) for i in ids))


def _admins(f: dict) -> tuple[bool, str]:
    groups = {
        g.get("subject")
        for g in _access(f, "grants")
        if g.get("subject_kind") == "group" and (g.get("app"), g.get("role")) == ("omnikrux", "admin")
        and not g.get("scope")
    }  # fmt: skip
    admins = [
        p for p in _access(f, "people")
        if p.get("kind") != "break_glass" and groups & set(p.get("groups") or [])
    ]  # fmt: skip
    return len(admins) >= 2, f"{len(admins)} SSO people hold Admin on OmniKrux through a group."


def _direct(f: dict) -> tuple[bool, str]:
    glass = {p.get("id") for p in _access(f, "people") if p.get("kind") == "break_glass"}
    direct = {
        g.get("subject")
        for g in _access(f, "grants")
        if g.get("subject_kind") == "user" and g.get("subject") not in glass
    }
    if not direct:
        return True, "Every grant goes to a group, besides the break-glass account."
    said = f"Granted to one person: {_names(f, direct)}."
    return False, said, f"Granted to one person: {len(direct)}."


def _unseen(f: dict) -> tuple[bool, str]:
    unseen = _access(f, "not_seen_90_days")
    if not unseen:
        return True, "Everyone who holds a grant signed in within 90 days."
    words = "Not seen for 90 days but still granted: "
    return False, f"{words}{_names(f, unseen)}.", f"{words}{len(unseen)}."


def _channel(f: dict) -> tuple[bool, str]:
    if _access(f, "default_channel_set") is True:
        return True, "A notification channel beyond the bell takes security events."
    return False, "Security events reach only the bell in OmniKrux."


def _idp_mfa(_: dict) -> tuple[bool, str]:
    return (
        False,
        "OmniKrux can't see this: confirm your identity provider asks for a second factor.",
    )


def _task(*steps: str) -> dict:
    return {"kind": "task", "steps": list(steps)}


def _switch(*more: str) -> dict:
    return {"kind": "switch", "steps": [SWITCH, *more]}


CHECKS: tuple[Check, ...] = (
    Check("H1", "People sign in through your identity provider", "blocker", ("ACC-2", "ACC-8"),
          _task("In Settings, connect your company's identity provider for single sign-on.",
                "Give roles to groups from it, so leavers lose access when they leave the group."),
          _sso),
    Check("H2", "The break-glass account has a second factor", "blocker", ("ACC-5", "ACC-8"),
          _switch("The account enrols an authenticator at its next sign-in."), _totp),
    Check("H5", "Idle sessions end within 30 minutes, every session within 12 hours", "blocker",
          ("ACC-8",), _switch(), _timeouts),
    Check("H6", "Service tokens last 90 days at most", "warning", ("ACC-3",),
          _switch("Longer tokens are cut to 90 days."), _tokens),
    Check("H8", "Audit records are kept at least 400 days", "blocker", ("OPS-9", "GOV-10"),
          {"kind": "apply", "label": "Keep audit records 400 days", "method": "PUT",
           "path": "/api/audit/keep", "body": {"days": 400},
           "steps": ["Sets the audit retention to 400 days.",
                     ("If OMNIKRUX_AUDIT_KEEP_DAYS is set, change it there to 400 or more "
                      "and restart instead.")]},
          _retention),
    Check("H9", "The audit chain is unbroken", "blocker", ("OPS-9", "INC-5"),
          _task("Never edit or delete audit records to repair the chain.",
                "Export the audit log as evidence and find what changed the database outside "
                "OmniKrux.",
                "Record it as a security incident."),
          _chain),
    Check("H10", "Audit events leave OmniKrux and are watched", "task", ("OPS-9", "OPS-10"),
          _switch("Send the hub's output to a log store your company keeps at least as long as "
                  "the audit retention."),
          _stream),
    Check("H11", "OmniKrux is reached over HTTPS", "blocker", ("OPS-16", "ACC-8"),
          _task("Put OmniKrux behind HTTPS: a certificate at a reverse proxy listed in "
                "OMNIKRUX_TRUSTED_PROXIES, or HTTPS here.",
                "Set the public address in Settings to the https:// address."),
          _https),
    Check("H12", "The secret key is kept apart from the data", "blocker", ("OPS-16", "ACC-3"),
          _task("Copy the file secret.key from the data folder into your secret store.",
                "Pass it to the hub and every app as OMNIKRUX_SECRET_KEY and restart.",
                "Delete secret.key from the data folder and from the backups made after this."),
          _key),
    Check("H13", "A backup in the last 7 days and a restore test in the last 12 months",
          "blocker", ("OPS-7", "BCP-2"),
          _task("Back up the hub and every app.",
                "Restore one backup into a spare install and check it opens: that records a "
                "restore test."),
          _backups),
    Check("H15", "The container runs as a non-root user, without capabilities, read-only",
          "warning", ("OPS-4",),
          _task("Run each container as a non-root user with all capabilities dropped and a "
                "read-only root filesystem, as the Helm chart and the compose file do."),
          _hardening),
    Check("H16", "Every connection to mail and clusters is encrypted", "blocker",
          ("OPS-13", "OPS-16"),
          _task("Settings, Compliance, Plain connections lists them. Switch each to TLS, or remove it."),
          _plain),
    Check("H19", "Your identity provider asks for a second factor", "blocker", ("ACC-8",),
          _task("Check that your identity provider asks everyone who can sign in to OmniKrux "
                "for a second factor.",
                "Attest it here; the attestation counts for a year."),
          _idp_mfa, attest=True),
    Check("H3", "At least two people from your identity provider hold Admin, through a group",
          "warning", ("ACC-5",),
          _task("Give Admin on OmniKrux to a group from your identity provider, with at least two "
                "people in it, so access never rests on one person or on the break-glass account."),
          _admins),
    Check("H4", "Roles go to groups, not to single people", "warning", ("ACC-1", "ACC-2"),
          _task("In Settings, People and roles, give each listed person's roles to a group instead, then "
                "remove the grant to the person."),
          _direct),
    Check("H7", "Nobody keeps a role after 90 days without signing in", "warning",
          ("ACC-4", "ACC-2"),
          _task("Check each listed person with their manager.",
                "Remove the grants of anyone who left or no longer needs them, in Settings, "
                "Access."),
          _unseen),
    Check("H14", "Security events reach a notification channel", "warning", ("INC-2", "OPS-10"),
          _task("In Settings, Channels, add a channel your team watches and make it the "
                "default."),
          _channel),
)  # fmt: skip

# Results of their own, with no test: the hub's facts could not be read, and each cluster.
HUB = Check(
    "HUB",
    "OmniKrux's own settings could be read",
    "blocker",
    ("OPS-4",),
    _task("Run the scan again once the hub answers."),
    _idp_mfa,
)
K0 = Check("K0", "The cluster's security summary could be read", "warning", ("OPS-3", "OPS-4"),
           _task("Check the cluster is connected and answers in the Kubernetes app.",
                 "Run the scan again."), _idp_mfa)  # fmt: skip

# The cluster checks read the summary the Kubernetes app gives through the hub relay, as the
# scan keeps it (compliance/security.py). OmniKrux only reads: it never installs, patches,
# rotates or deletes anything in a cluster for these checks.
FRESH_DAYS = 2  # a Trivy report older than this is not current
FIX_DAYS = 30  # a critical vulnerability with a fix gets this long to be patched
CERT_DAYS = 30  # a certificate expiring sooner is a warning
SECRET_DAYS = 365  # a credential older than this is due to be rotated
SHOWN = 5  # names in a result's words, then "and N more"
NO_TRIVY = "Trivy Operator is not installed in this cluster, so this is not checked."


def _when(stamp: Any) -> datetime:
    """A timestamp the Kubernetes app gave; a missing or odd one raises (never a pass)."""
    if not isinstance(stamp, str):
        raise TypeError(stamp)
    when = datetime.fromisoformat(stamp)
    return when if when.tzinfo else when.replace(tzinfo=UTC)


def _part(part: Any, what: str) -> dict:
    if part is None:
        raise Unread(f"This cluster does not serve {what}.")
    if "error" in part:
        raise Unread(part["error"])
    return part


def _trivy_part(s: dict, key: str, what: str, now: datetime) -> dict:
    """A Trivy part, only while its reports are current: empty or old ones never pass."""
    trivy = s["trivy"]
    if "error" in trivy:
        raise Unread(trivy["error"])
    if not trivy["installed"]:
        raise Unread(NO_TRIVY)
    part = _part(trivy[key], what)
    if part.get("newest") is None:
        raise Unread(f"Trivy Operator has not written {what} yet, so this is not checked.")
    if now - _when(part["newest"]) > timedelta(days=FRESH_DAYS):
        raise Unread(f"The newest {what} are more than two days old, so this is not checked.")
    if part.get("truncated"):
        raise Unread(f"There are more {what} than one read holds, so this is not checked.")
    return part


def _some(names: list[str]) -> str:
    shown = ", ".join(names[:SHOWN])
    return shown if len(names) <= SHOWN else f"{shown} and {len(names) - SHOWN} more"


def _more(part: dict) -> str:
    return " Only the first page was read." if part.get("truncated") else ""


def _scanning(s: dict, now: datetime) -> tuple[bool, str]:
    trivy = s["trivy"]
    if "error" in trivy:
        raise Unread(trivy["error"])
    if not trivy["installed"]:
        return False, "Trivy Operator is not installed: images and settings are not scanned."
    if trivy["newest"] is None:
        return False, "Trivy Operator is installed but has not written a report yet."
    newest = _when(trivy["newest"])
    day = f"{newest:%Y-%m-%d}"
    if now - newest > timedelta(days=FRESH_DAYS):
        return False, f"The newest Trivy report is from {day}, more than two days old."
    return True, f"Trivy Operator scans this cluster; its newest report is from {day}."


def _late_fixes(s: dict, now: datetime) -> tuple[bool, str]:
    part = _trivy_part(s, "vulnerabilities", "vulnerability reports", now)
    late = {
        f"{r['image'] or r['workload']} ({v['id']})"
        for r in part["items"]
        for v in r["top"]
        if v["severity"] == "CRITICAL" and v["fixed"]
        and (v["published"] is None or now - _when(v["published"]) > timedelta(days=FIX_DAYS))
    }  # fmt: skip
    if late:
        return (
            False,
            f"A critical vulnerability with a fix, out over 30 days: {_some(sorted(late))}.",
        )
    return True, "No critical vulnerability has waited 30 days for its fix."


def _audits(s: dict, now: datetime) -> tuple[bool, str]:
    part = _trivy_part(s, "config", "configuration audit reports", now)
    failed = [
        f"{r['namespace']}/{r['workload']} ({', '.join(c['id'] for c in r['failed'])})"
        for r in part["items"]
    ]
    if failed:
        return False, f"Critical or high configuration checks fail in: {_some(failed)}."
    return True, "No critical or high configuration check fails."


def _exposed(s: dict, now: datetime) -> tuple[bool, str]:
    part = _trivy_part(s, "secrets", "exposed secret reports", now)
    found = [f"{r['image'] or r['workload']} ({len(r['secrets'])})" for r in part["items"]]
    if found:
        return False, f"Images with a secret inside: {_some(found)}."
    return True, "No image holds a secret Trivy can find."


def _certificates(s: dict) -> list[tuple[str, datetime]]:
    """Each certificate once: a TLS Secret, then a cert-manager Certificate whose Secret was
    not listed."""
    tls = _part(s["certificates"]["tls"], "TLS secrets")
    managed = s["certificates"]["cert_manager"]
    if tls["truncated"] or managed.get("truncated"):  # one more page could hold an expired one
        raise Unread("There are more certificates than one read holds, so this is not checked.")
    bad = [f"{c['namespace']}/{c['name']}" for c in tls["items"] if "error" in c]
    if bad:
        raise Unread(f"Certificates that could not be read: {_some(bad)}.")
    if "error" in managed:
        raise Unread(managed["error"])
    listed = {(c["namespace"], c["name"]) for c in tls["items"]}
    found = [(f"{c['namespace']}/{c['name']}", _when(c["not_after"])) for c in tls["items"]]
    if managed.get("installed"):
        found += [
            (f"{c['namespace']}/{c['name']}", _when(c["not_after"]))
            for c in managed["items"]
            if (c["namespace"], c["secret"]) not in listed and c["not_after"]
        ]
    return found


def _expired(s: dict, now: datetime) -> tuple[bool, str]:
    gone = [name for name, end in _certificates(s) if end <= now]
    if gone:
        return False, f"Expired certificates: {_some(gone)}."
    return True, "No certificate has expired."


def _expiring(s: dict, now: datetime) -> tuple[bool, str]:
    soon = [
        f"{name} ({end:%Y-%m-%d})"
        for name, end in _certificates(s)
        if now < end <= now + timedelta(days=CERT_DAYS)
    ]
    if soon:
        return False, f"Certificates expiring within 30 days: {_some(soon)}."
    return True, "No certificate expires within 30 days."


def _old_secrets(s: dict, now: datetime) -> tuple[bool, str]:
    part = _part(s["secrets"], "secrets")
    old = [
        f"{x['namespace']}/{x['name']}"
        for x in part["items"]
        if now - _when(x["created"]) > timedelta(days=SECRET_DAYS)
    ]
    if old:
        cut = " Not every Secret was read." if part.get("truncated") else ""
        return False, f"Credentials not changed for over a year: {_some(old)}.{cut}"
    # shortcut: a list cut to the relay limit (thousands of Secrets) keeps the oldest yet reads
    # as cut here, tell that cut apart from an unread page once a cluster reaches it
    if part.get("truncated"):
        raise Unread("Only part of the Secrets was read, so this is not checked.")
    return True, "No credential Secret is older than a year."


CLUSTER_CHECKS: tuple[Check, ...] = (
    Check("K1", "Trivy Operator scans the cluster, reports under two days old", "warning",
          ("OPS-3",),
          _task("Install Trivy Operator in this cluster with its Helm chart "
                "(aquasecurity/trivy-operator), the way your team installs cluster tools.",
                "Check its reports appear: kubectl get vulnerabilityreports -A.",
                "If reports are old, check the trivy-operator pod runs and its scan jobs finish.",
                "OmniKrux only reads the reports; it never installs anything in the cluster."),
          _scanning),
    Check("K2", "No critical vulnerability with a fix older than 30 days", "warning",
          ("OPS-3",),
          _task("Update each listed image to a version with the fix, or rebuild it on a "
                "patched base image, and roll it out.",
                "Trivy Operator scans the new image; the next scan closes this.",
                "The age is the vulnerability's published date, so a fix published later still "
                "counts from then.",
                "If a fix can't go in yet, accept the risk with a reason and an end date."),
          _late_fixes),
    Check("K3", "No failed critical or high configuration check", "warning", ("OPS-4",),
          _task("Fix each listed setting in the workload's manifest, as Trivy's check id "
                "describes.",
                "Apply it the way the workload is deployed (Git, Argo CD, Helm)."),
          _audits),
    Check("K4", "No secret inside an image", "warning", ("ACC-3", "OPS-3"),
          _task("Treat each found secret as leaked: rotate it where it is issued.",
                "Rebuild the image without it and pass the secret at runtime from a Secret "
                "or a secret store."),
          _exposed),
    Check("K5", "No expired certificate", "blocker", ("OPS-16",),
          _task("Renew each listed certificate, or fix cert-manager so it renews it.",
                "Check the service now presents the new certificate."),
          _expired),
    Check("K6", "No certificate expiring within 30 days", "warning", ("OPS-16",),
          _task("Renew each listed certificate before it expires, or check cert-manager renews "
                "it in time."),
          _expiring),
    Check("K7", "No credential older than 365 days", "warning", ("ACC-3",),
          _task("Rotate each listed credential where it is issued and update its Secret.",
                "Delete the Secret if nothing uses it any more."),
          _old_secrets),
)  # fmt: skip
BY_ID = {c.id: c for c in (*CHECKS, HUB, K0, *CLUSTER_CHECKS)}


# The checks whose words can name a person. Such words come with `anon`, the same without names.
NAMING = frozenset(["H4", "H7", "H16", "A1", "A2", "M2", "M3", "M4", "M5", "C1", "C2", "C3", "C4"])
HIDDEN = "Names are in this result: an Auditor or Admin of Compliance sees them."


_USER = re.compile(r'User "[^"]*"')  # a Kubernetes refusal quotes who asked


def no_names(value: Any) -> Any:
    """A kept read without what names a person: users an error quotes, a certificate subject that is no DNS name of it."""
    if isinstance(value, str):
        return _USER.sub('User "someone"', value)
    if isinstance(value, dict):
        return {
            k: no_names(v)
            for k, v in value.items()
            if k != "subject" or v in (value.get("dns") or [])
        }
    return [no_names(v) for v in value] if isinstance(value, list) else value


def shown(results: list[dict], identity: Identity | None) -> list[dict]:
    """The results as this person may read them: people's names and mail addresses are for an
    Auditor or Admin of Compliance. A result kept before it had `anon` shows no words at all."""
    full = can(identity, "compliance", "auditor")
    out = []
    for r in results:
        r = dict(r)
        anon = r.pop("anon", None)
        # A2 passes by naming the reviewer
        named = r["check"] in NAMING and (r["status"] != "pass" or r["check"] == "A2")
        if not full:
            r["found"] = no_names(anon or (HIDDEN if named else r["found"]))
        out.append(r)
    return out


def _result(
    check: Check,
    status: Status,
    found: str,
    target: str | None = None,
    title=None,
    anon: str | None = None,
):
    return ({"anon": anon} if anon else {}) | {
        "check": check.id,
        "target": target,
        "title": title or check.title,
        "severity": check.severity,
        "status": status,
        "found": found,
        "fix": check.fix,
        "controls": list(check.controls),
        "attest": check.attest,
    }


def _cluster(cluster: dict, read: dict | None, now: datetime) -> list[dict]:
    target, name = cluster["id"], cluster.get("name") or cluster["id"]
    if read is None or "error" in read:
        why = read["error"] if read else "This cluster was not read."
        return [_result(K0, "unread", why, target, f"{name}: {K0.title.lower()}")]
    out = []
    for check in CLUSTER_CHECKS:
        title = f"{name}: {check.title}"
        try:
            ok, found = check.test(read, now)
            out.append(_result(check, "pass" if ok else "fail", found, target, title))
        except Unread as exc:
            out.append(_result(check, "unread", str(exc), target, title))
        except (TypeError, ValueError, AttributeError, KeyError):  # a wrong shape never passes
            found = "The Kubernetes app gave a value this can't read."
            out.append(_result(check, "unread", found, target, title))
    return out


def evaluate(
    facts: dict | str,
    clusters: list[dict] | str,
    attested: set[str],
    security: dict | None = None,
    now: datetime | None = None,
) -> list[dict]:
    """Every result of one scan. `facts` and `clusters` are a string when they could not be read
    (why, in words); `attested` holds the checks someone attested in the last year; `security`
    is each cluster's kept summary by id."""
    now = now or datetime.now(UTC)
    results = []
    for check in CHECKS:
        if check.attest and check.id in attested:
            results.append(_result(check, "pass", "Attested in the last year."))
        elif isinstance(facts, str):
            if check.attest:
                results.append(_result(check, "fail", check.test({})[1]))
        else:
            try:
                ok, found, *anon = check.test(facts)
                status = "pass" if ok else "fail"
                results.append(_result(check, status, found, anon=anon[0] if anon else found))
            except Unread as exc:
                results.append(_result(check, "unread", str(exc), anon=str(exc)))
            except (TypeError, ValueError, AttributeError, KeyError):  # a wrong shape never passes
                words = "OmniKrux gave a value this can't read."
                results.append(_result(check, "unread", words, anon=words))
    if isinstance(facts, str):
        results.insert(0, _result(HUB, "unread", facts))
    if isinstance(clusters, str):
        results.append(_result(K0, "unread", f"The cluster list could not be read: {clusters}"))
    for cluster in clusters if isinstance(clusters, list) else ():
        if not isinstance(cluster, dict) or not isinstance(cluster.get("id"), str):
            continue
        results += _cluster(cluster, (security or {}).get(cluster["id"]), now)
    return results


def blocks(result: dict, accepted: set[tuple[str, str | None]]) -> bool:
    """An open blocker: not passed, not fixed by turning on, not accepted as a risk."""
    return (
        result["severity"] == "blocker"
        and result["status"] != "pass"
        and result["fix"]["kind"] != "switch"
        and (result["check"], result["target"]) not in accepted
    )
