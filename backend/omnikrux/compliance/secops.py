"""Security's counts as evidence (S8): the Security app's `evidence` read through the hub relay,
read only, and the six SEC checks that use it. A scan keeps the counts as they came, dated by
`generated_at`. With Security off or not answering every SEC check is "unread" (never failed),
and the Security area keeps its four pages. Wording: "helps you meet", never "compliant"."""

from typing import Any

from omnikrux.compliance.access import _relay
from omnikrux.compliance.checks import BY_ID, Check, Unread, _result, _task

NEEDS = "Needs the Security app."


async def read(state: Any) -> dict | None:
    """None: Security is not installed. {"error": words}: installed, not answering."""
    got = await _relay(state, "secops/evidence", "Security")
    if got is not None and "error" not in got and not isinstance(got.get("areas"), list):
        return {"error": "The Security app gave an answer this can't read."}
    return got


def _check(cid: str, title: str, controls: tuple[str, ...], *steps: str) -> Check:
    link = {"href": "#/secops", "label": "Open Security"}
    # a warning, so "Needs the Security app" never blocks turning compliance mode on
    return Check(cid, title, "warning", controls, _task(*steps) | {"link": link}, None)


CRITICAL = _check(
    "SEC1", "No critical finding is open past its due date", ("OPS-3",),
    "Open Security, Fix first, and fix each critical finding that is past its due date.",
    "If one can't be fixed now, accept it as a risk there with the reason.",
)  # fmt: skip
SECRETS = _check(
    "SEC2", "No committed secret is open", ("ACC-3", "DEV-4"),
    "Open Security, Code, and rotate each secret found in a file, then remove it.",
    "Move it to a secret store or a build secret so it is not committed again.",
)  # fmt: skip
SCANNED = _check(
    "SEC3", "Every connected code platform was scanned in the last 7 days", ("OPS-3", "OPS-10"),
    "Open Security, Connections, and connect a code platform if none is.",
    "Scan each platform that is listed, and check its token still works.",
)  # fmt: skip
REASONS = _check(
    "SEC4", "Every accepted risk has a reason", ("RSK-1",),
    "Open Security, find each accepted finding with no reason, and write why it is accepted.",
)  # fmt: skip
SIEM = _check(
    "SEC5", "Security events are sent to a SIEM, or Wazuh is linked", ("OPS-9", "OPS-10"),
    "Open Security, SIEM, and add a destination that receives its findings and OmniKrux's audit "
    "log, or link a Wazuh.",
)  # fmt: skip
DETECTIONS = _check(
    "SEC6", "Detection rules are on and no critical detection waits over 7 days",
    ("OPS-10", "INC-2"),
    "Open Security, Detections, and turn the rules back on that were switched off.",
    "Look at each critical detection and mark it looked at or dismissed with a reason.",
)  # fmt: skip
CHECKS = (CRITICAL, SECRETS, SCANNED, REASONS, SIEM, DETECTIONS)
BY_ID.update({c.id: c for c in CHECKS})


def _num(e: dict, key: str) -> int:
    value = e[key]
    if type(value) is not int:
        raise TypeError(key)
    return value


def _critical(e: dict) -> tuple[bool, str]:
    late = sum(_num(a, "overdue_critical") for a in e["areas"])
    return (not late, f"{late} critical findings are open past their due date." if late
            else "No critical finding is open past its due date.")  # fmt: skip


def _secrets(e: dict) -> tuple[bool, str]:
    n = _num(e, "secrets_open")
    return not n, f"{n} committed secrets are open." if n else "No committed secret is open."


def _scanned(e: dict) -> tuple[bool, str]:
    if not _num(e, "connections"):
        return False, "Not set up: no code platform is connected in Security."
    late = _num(e, "connections_stale")
    if late:
        return False, f"{late} of {e['connections']} connected code platforms were not scanned in the last 7 days."  # fmt: skip
    return True, f"All {e['connections']} connected code platforms were scanned in the last 7 days."


def _reasons(e: dict) -> tuple[bool, str]:
    n = _num(e, "accepted_without_reason")
    return not n, (f"{n} of {e['accepted']} accepted risks have no reason." if n
                   else f"All {e['accepted']} accepted risks have a reason.")  # fmt: skip


def _siem(e: dict) -> tuple[bool, str]:
    s = e["siem"]
    if not s:
        return False, "Not set up: no SIEM destination and no Wazuh link in Security."
    if s["sending"] and s["destinations"] >= 1:
        return True, f"Security sends to {s['destinations']} SIEM destinations."
    if s["wazuh_linked"]:
        return True, "Wazuh is linked in Security."
    return False, "Security has no SIEM destination that is on, and no Wazuh link."


def _detections(e: dict) -> tuple[bool, str]:
    d = e["detections"]
    if not d:
        return False, "Not set up: Security reads no detection source yet."
    off, waiting = _num(d, "rules_total") - _num(d, "rules_on"), _num(d, "critical_new_over_7_days")
    if off or waiting:
        return False, f"{off} detection rules are off and {waiting} critical detections have waited over 7 days."  # fmt: skip
    return True, f"All {d['rules_total']} detection rules are on, no critical detection waits over 7 days."  # fmt: skip


TESTS = ((CRITICAL, _critical), (SECRETS, _secrets), (SCANNED, _scanned), (REASONS, _reasons),
         (SIEM, _siem), (DETECTIONS, _detections))  # fmt: skip


def results(read: dict | None) -> list[dict]:
    if read is None or "error" in read:
        why = NEEDS if read is None else f"{NEEDS} {read['error']}"
        return [_result(c, "unread", why) for c in CHECKS]
    out = []
    for check, test in TESTS:
        try:
            ok, found = test(read)
            out.append(_result(check, "pass" if ok else "fail", found))
        except Unread as exc:
            out.append(_result(check, "unread", str(exc)))
        except (TypeError, ValueError, AttributeError, KeyError):  # a wrong shape never passes
            out.append(_result(check, "unread", "The Security app gave a value this can't read."))
    return out
