"""The Security area's reads: each cluster's security summary from the Kubernetes app and the
Cloud app's security findings, both through the hub relay and read only. Compliance holds no
cluster or cloud credentials. A scan keeps counts and ids, never whole reports; the Kubernetes
app never sends a Secret's value."""

import asyncio
import re
from typing import Any

from omnikrux.appkit import HubAnswered, HubUnreachable

KEEP_REPORTS = 50  # reports per kind; vulnerability ones with a critical or high, most first
KEEP_TOP = 10, 5  # named criticals and highs kept per report
KEEP_SECRETS = 100  # credential Secrets, oldest first
KEEP_FINDINGS = 50  # Cloud findings per account
CREDENTIAL_TYPES = {
    "kubernetes.io/service-account-token",
    "kubernetes.io/basic-auth",
    "kubernetes.io/ssh-auth",
    "kubernetes.io/dockerconfigjson",
    "kubernetes.io/dockercfg",
    "bootstrap.kubernetes.io/token",
}
CREDENTIAL_NAME = re.compile(r"pass|token|key|cred|secret|auth|api", re.IGNORECASE)
_RELAYABLE = re.compile(r"[A-Za-z0-9_-]+")  # what the hub relay carries in one path segment


def relayable(cluster_id: str) -> bool:
    return bool(_RELAYABLE.fullmatch(cluster_id))


def _words(exc: HubUnreachable | HubAnswered, app: str) -> str:
    if isinstance(exc, HubUnreachable):
        return "The hub can't be reached."
    detail = exc.detail if isinstance(exc.detail, dict) else {}
    if detail.get("code") == "app_not_installed":
        return f"The {app} app is not installed."
    if isinstance(detail.get("message"), str):
        return detail["message"]
    return f"The hub answered HTTP {exc.status}."


def credential(secret: dict) -> bool:
    kind = secret.get("type")
    if kind in CREDENTIAL_TYPES:
        return True
    return kind == "Opaque" and bool(CREDENTIAL_NAME.search(secret.get("name") or ""))


def _vulnerabilities(part: dict | None) -> dict | None:
    if not part or "error" in part:
        return part
    items = part["items"]
    counts = [r["counts"] for r in items]
    found = [r for r in items if r["counts"]["critical"] or r["counts"]["high"]]
    found.sort(key=lambda r: (-r["counts"]["critical"], -r["counts"]["high"]))
    return {
        "reports": len(items),
        "critical": sum(c["critical"] for c in counts),
        "high": sum(c["high"] for c in counts),
        "newest": part.get("newest"),
        "items": [_top(r) for r in found[:KEEP_REPORTS]],
        "truncated": part["truncated"] or len(found) > KEEP_REPORTS,
    }


def _top(report: dict) -> dict:
    critical = [v for v in report["top"] if v["severity"] == "CRITICAL"][: KEEP_TOP[0]]
    high = [v for v in report["top"] if v["severity"] == "HIGH"][: KEEP_TOP[1]]
    return report | {"top": critical + high}


def _capped(part: dict | None) -> dict | None:
    if not part or "error" in part:
        return part
    items = part["items"]
    return part | {
        "items": items[:KEEP_REPORTS],
        "truncated": part["truncated"] or len(items) > KEEP_REPORTS,
    }


def _newest(trivy: dict) -> str | None:
    stamps = [
        part["newest"]
        for part in (trivy.get(k) for k in ("vulnerabilities", "config", "secrets"))
        if isinstance(part, dict) and isinstance(part.get("newest"), str)
    ]
    return max(stamps, default=None)


def _secrets(part: dict | None) -> dict | None:
    if not part or "error" in part:
        return part
    found = [s for s in part["items"] if credential(s)]
    return {
        "count": len(part["items"]),
        "credentials": len(found),
        "items": found[:KEEP_SECRETS],  # the Kubernetes app sends them oldest first
        "truncated": part["truncated"],
    }


def _whole(summary: dict, kept: dict) -> dict:
    """What the checks decide on: the Trivy reports as the Kubernetes app sent them, before the
    caps, so a report past a cap never makes a check pass."""
    trivy = summary["trivy"]
    if not trivy.get("installed"):
        return kept
    return kept | {"trivy": trivy | {"newest": _newest(trivy)}}


def kept(summary: dict) -> dict:
    """What a scan keeps of one cluster's summary."""
    trivy = summary["trivy"]
    if trivy.get("installed"):
        trivy = trivy | {
            "newest": _newest(trivy),
            "vulnerabilities": _vulnerabilities(trivy["vulnerabilities"]),
            "config": _capped(trivy["config"]),
            "secrets": _capped(trivy["secrets"]),
        }
    return {
        "read_at": summary["read_at"],
        "trivy": trivy,
        "certificates": summary["certificates"],
        "secrets": _secrets(summary["secrets"]),
    }


# shortcut: every Viewer on Compliance sees every cluster read, not only their Kubernetes
# scopes; filter by the person's scopes once the Security pages need per-cluster access.
async def _cluster(state: Any, cluster: dict) -> dict:
    name = cluster.get("name") or cluster["id"]
    if not relayable(cluster["id"]):
        return {"name": name, "error": "This cluster's id can't be sent through the hub."}
    try:
        got = await state.hub.call("GET", f"/internal/relay/kubernetes/security/{cluster['id']}")
    except (HubUnreachable, HubAnswered) as exc:
        return {"name": name, "error": _words(exc, "Kubernetes")}
    if isinstance(got, dict) and isinstance(got.get("error"), str):
        return {"name": name, "error": got["error"]}
    try:
        parts = (got["trivy"], got["certificates"]["tls"], got["secrets"])
        if all(isinstance(p, dict) and "error" in p for p in parts):
            return {"name": name, "error": parts[0]["error"]}  # nothing read: it did not answer
        keep = {"name": name, **kept(got)}
        return keep | {"checked": _whole(got, keep)}
    except (AttributeError, TypeError, KeyError):
        return {"name": name, "error": "The Kubernetes app gave an answer this can't read."}


async def _cloud(state: Any) -> dict | None:
    """Each account's security score and findings as the Cloud app graded them; None: no
    Cloud app."""
    try:
        got = await state.hub.call("GET", "/internal/relay/infra/security")
    except HubAnswered as exc:
        if isinstance(exc.detail, dict) and exc.detail.get("code") == "app_not_installed":
            return None
        return {"error": _words(exc, "Cloud")}
    except HubUnreachable as exc:
        return {"error": _words(exc, "Cloud")}
    try:
        accounts = [
            a | {"open": len(a["findings"]), "findings": a["findings"][:KEEP_FINDINGS]}
            for a in got["accounts"]
        ]
    except (AttributeError, TypeError, KeyError):
        return {"error": "The Cloud app gave an answer this can't read."}
    return {"accounts": accounts, "truncated": bool(got.get("truncated"))}


async def read(state: Any, clusters: list[dict] | str) -> dict:
    """Every cluster at once (each relay call ends within the hub's 8 s), then the Cloud grade.
    `clusters` is what a scan keeps, `checked` what its checks decide on, never stored."""
    known = [
        c for c in (clusters if isinstance(clusters, list) else ())
        if isinstance(c, dict) and isinstance(c.get("id"), str)
    ]  # fmt: skip
    answers = await asyncio.gather(*(_cluster(state, c) for c in known), _cloud(state))
    keep = {c["id"]: a for c, a in zip(known, answers, strict=False)}
    checked = {i: a.pop("checked", a) for i, a in keep.items()}
    return {"clusters": keep, "checked": checked, "cloud": answers[-1]}
