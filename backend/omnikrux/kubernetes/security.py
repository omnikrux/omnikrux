"""A read-only security summary of one cluster for the Compliance app, asked through the hub
relay: Trivy Operator's reports, TLS certificates and cert-manager Certificates, and how old
each Secret is. Nothing here changes the cluster. Secret values and private keys stay in this
app's memory: a TLS Secret is read only to parse its tls.crt, every other Secret is listed as
metadata only, and no value is returned, logged or kept."""

import asyncio
import json
from base64 import b64decode
from collections.abc import Callable
from datetime import datetime

from cryptography import x509
from cryptography.x509.oid import NameOID
from kubernetes_asyncio.client import ApiClient
from kubernetes_asyncio.client.exceptions import ApiException

from omnikrux.kube.client import CloudApiClient
from omnikrux.kube.connections import cloud_kube_error, kube_error_message
from omnikrux.kube.http import KUBE_ERRORS, call_json

TRIVY = "/apis/aquasecurity.github.io/v1alpha1"
SECONDS = 6.0  # under the relay's 8 s
# shortcut: one page of each kind but Secrets (every page), flagged `truncated`; page through
# the others once a cluster needs more
LIMIT = 500
TOP_CRITICAL, TOP_HIGH, TOP_FAILED, TOP_DNS = 20, 10, 20, 10
JSON = "application/json"
BUDGET = 1_400_000  # bytes of the answer: under the hub relay's RELAY_MAX_BODY (1,500,000)
# Metadata only: the API server never sends a Secret's data in this form.
TABLE = "application/json;as=Table;g=meta.k8s.io;v=v1"
SKIPPED_TYPES = {"helm.sh/release.v1"}  # Helm's release history, not a credential
ODD = (AttributeError, TypeError, ValueError, KeyError, IndexError)


def words(exc: Exception, action: str, *, cloud: bool) -> str:
    """What failed, in words; never a cloud cluster's response text (R49)."""
    return cloud_kube_error(action, exc=exc).message if cloud else kube_error_message(exc, action)


def _d(value) -> dict:
    return value if isinstance(value, dict) else {}


def _list(value) -> list:
    return value if isinstance(value, list) else []


async def _read(
    api: ApiClient, path: str, action: str, shape: Callable, *, table=False, query=(), every=False
):
    """One page of a list, each item shaped by `shape` (an odd item is left out); None when the
    kind is not served. `every`: each page in turn, all within SECONDS; out of time is `truncated`,
    an error on any page is the error."""
    loop = asyncio.get_running_loop()
    end, items, more = loop.time() + SECONDS, [], None
    while True:
        try:
            body = await call_json(
                api,
                "GET",
                path,
                timeout=end - loop.time(),
                query=[("limit", str(LIMIT)), *query, *([("continue", more)] if more else [])],
                accept=TABLE if table else JSON,
            )
        except KUBE_ERRORS as exc:
            if more:  # a later page failed: keep what was read and say the read was cut
                return {"items": items, "truncated": True}
            if isinstance(exc, ApiException) and exc.status == 404:
                return None
            return {"error": words(exc, action, cloud=isinstance(api, CloudApiClient))}
        except ValueError:  # a 2xx that is not JSON, such as a proxy's page
            body = None
        if not isinstance(body, dict):
            return {"error": f"Couldn't {action}: the cluster did not answer with a list."}
        columns = [_d(c).get("name") for c in _list(body.get("columnDefinitions"))]
        if table and (body.get("kind") != "Table" or "Type" not in columns):
            return {"error": f"Couldn't {action}: the cluster did not answer as a table."}
        for raw in _list(body.get("rows" if table else "items")):
            try:
                item = shape(raw, body) if table else shape(raw)
            except ODD:
                continue
            if item is not None:
                items.append(item)
        more = _d(body.get("metadata")).get("continue")
        if not (every and more) or loop.time() >= end - 0.5:  # too little time for one more page
            return {"items": items, "truncated": bool(more)}


def _workload(item: dict) -> dict:
    meta = _d(item.get("metadata"))
    labels = _d(meta.get("labels"))
    return {
        "namespace": labels.get("trivy-operator.resource.namespace") or meta.get("namespace"),
        "workload": f"{labels.get('trivy-operator.resource.kind')}/"
        f"{labels.get('trivy-operator.resource.name')}",
        "container": labels.get("trivy-operator.container.name"),
    }


def _image(report: dict) -> str | None:
    artifact, server = _d(report.get("artifact")), _d(report.get("registry")).get("server")
    if not artifact.get("repository"):
        return None
    image = f"{server}/{artifact['repository']}" if server else artifact["repository"]
    return f"{image}:{artifact['tag']}" if artifact.get("tag") else image


def _vulnerability(v: dict) -> dict:
    return {
        "id": v.get("vulnerabilityID"),
        "severity": v.get("severity"),
        "package": v.get("resource"),
        "installed": v.get("installedVersion"),
        "fixed": v.get("fixedVersion") or None,
        "published": v.get("publishedDate"),
    }


def _vulnerability_report(item: dict) -> dict:
    report = _d(item.get("report"))
    found = [_d(v) for v in _list(report.get("vulnerabilities"))]
    summary = _d(report.get("summary"))
    # The oldest with a fix first: the ones a 30-day patch rule asks about. No date sorts first.
    by = lambda severity: sorted(
        (_vulnerability(v) for v in found if v.get("severity") == severity),
        key=lambda v: (v["fixed"] is None, v["published"] or ""),
    )
    return {
        **_workload(item),
        "image": _image(report),
        "updated": report.get("updateTimestamp"),
        "counts": {k: summary.get(f"{k}Count") or 0 for k in ("critical", "high", "medium", "low")},
        "top": by("CRITICAL")[:TOP_CRITICAL] + by("HIGH")[:TOP_HIGH],
    }


def _config_report(item: dict) -> dict:
    report = _d(item.get("report"))
    failed = [
        {"id": c.get("checkID"), "title": c.get("title"), "severity": c.get("severity")}
        for c in map(_d, _list(report.get("checks")))
        if c.get("success") is False and c.get("severity") in ("CRITICAL", "HIGH")
    ]
    return {
        **_workload(item),
        "updated": report.get("updateTimestamp"),
        "failed": failed[:TOP_FAILED],
    }


def _secret_report(item: dict) -> dict:
    report = _d(item.get("report"))
    # never `match`: it holds the secret Trivy found
    secrets = [
        {"rule": s.get("ruleID"), "title": s.get("title"), "severity": s.get("severity"),
         "target": s.get("target")}
        for s in map(_d, _list(report.get("secrets")))
    ]  # fmt: skip
    return {**_workload(item), "image": _image(report), "updated": report.get("updateTimestamp"),
            "secrets": secrets}  # fmt: skip


async def _trivy(api: ApiClient) -> dict:
    vulns, config, exposed = await asyncio.gather(
        _read(api, f"{TRIVY}/vulnerabilityreports", "list vulnerability reports",
              _vulnerability_report),
        _read(api, f"{TRIVY}/configauditreports", "list configuration audit reports",
              _config_report),
        _read(api, f"{TRIVY}/exposedsecretreports", "list exposed secret reports", _secret_report),
    )  # fmt: skip
    if vulns is None:
        return {"installed": False}
    if "error" in vulns:
        return vulns
    for part in (vulns, config, exposed):  # each kind's own age, before the lists are cut
        if part is not None and "items" in part:
            stamps = [r["updated"] for r in part["items"] if isinstance(r["updated"], str)]
            part["newest"] = max(stamps, default=None)
    if config is not None and "items" in config:  # only what failed, the rest is a count
        config["scanned"] = len(config["items"])
        config["items"] = [r for r in config["items"] if r["failed"]]
    if exposed is not None and "items" in exposed:
        exposed["scanned"] = len(exposed["items"])
        exposed["items"] = [r for r in exposed["items"] if r["secrets"]]
    return {"installed": True, "vulnerabilities": vulns, "config": config, "secrets": exposed}


def _cn(name: x509.Name) -> str | None:
    found = name.get_attributes_for_oid(NameOID.COMMON_NAME)
    return str(found[0].value) if found else None


def _tls(item: dict) -> dict:
    meta = _d(item.get("metadata"))
    out = {
        "namespace": meta.get("namespace"),
        "name": meta.get("name"),
        "certificate": _d(meta.get("annotations")).get("cert-manager.io/certificate-name"),
    }
    try:  # tls.crt only: the first certificate of the chain is the one served
        cert = x509.load_pem_x509_certificate(b64decode(_d(item.get("data"))["tls.crt"]))
    except ODD:  # not base64, not PEM, or no tls.crt
        return out | {"error": "The certificate in tls.crt can't be read."}
    try:  # cryptography parses lazily: a bad extension or name raises here, never drops it
        try:
            dns = cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
            names = dns.get_values_for_type(x509.DNSName)[:TOP_DNS]
        except x509.ExtensionNotFound:
            names = []
        return out | {
            "subject": _cn(cert.subject),
            "issuer": _cn(cert.issuer),
            "dns": names,
            "not_after": cert.not_valid_after_utc.isoformat(),
        }
    except ODD:
        return out | {"error": "The certificate in tls.crt can't be read."}


def _ready(status: dict) -> bool:
    return any(
        c.get("type") == "Ready" and c.get("status") == "True"
        for c in map(_d, _list(status.get("conditions")))
    )


def _cert_manager(item: dict) -> dict:
    meta, spec, status = (_d(item.get(k)) for k in ("metadata", "spec", "status"))
    return {
        "namespace": meta.get("namespace"),
        "name": meta.get("name"),
        "secret": spec.get("secretName"),
        "ready": _ready(status),
        "not_after": status.get("notAfter"),
        "renewal": status.get("renewalTime"),
        "dns": _list(spec.get("dnsNames"))[:TOP_DNS],
    }


def _secret_row(row: dict, table: dict) -> dict | None:
    """Name, type and age from a metadata-only row. Of the annotations only the service
    account is read: last-applied-configuration can hold the Secret's data."""
    columns = [_d(c).get("name") for c in _list(table.get("columnDefinitions"))]
    kind = _list(row.get("cells"))[columns.index("Type")]
    if kind in SKIPPED_TYPES:
        return None
    meta = _d(_d(row.get("object")).get("metadata"))
    return {
        "namespace": meta.get("namespace"),
        "name": meta.get("name"),
        "type": kind,
        "created": meta.get("creationTimestamp"),
        "service_account": _d(meta.get("annotations")).get("kubernetes.io/service-account.name"),
    }


def _size(value) -> int:
    """Bytes as the answer is written."""
    return len(json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode())


def _fit(body: dict) -> dict:
    """The answer under BUDGET, whatever the cluster holds: first without the named
    vulnerabilities, then the biggest list halved. What is cut is flagged `truncated`."""
    if _size(body) <= BUDGET:
        return body
    trivy = body["trivy"]
    vulns = trivy.get("vulnerabilities")
    if vulns and vulns.get("items"):
        for report in vulns["items"]:
            report["top"] = []
        vulns["truncated"] = True
    parts = (
        vulns,
        trivy.get("config"),
        trivy.get("secrets"),
        body["secrets"],  # oldest first, so the oldest stay
        body["certificates"]["tls"],
        body["certificates"]["cert_manager"],
    )
    lists = [p for p in parts if p and p.get("items")]
    while lists and _size(body) > BUDGET:
        part = max(lists, key=lambda p: _size(p["items"]))
        part["items"] = part["items"][: len(part["items"]) // 2]
        part["truncated"] = True
        lists = [p for p in lists if p["items"]]
    return body


async def summary(api: ApiClient, now: datetime) -> dict:
    trivy, tls, managed, secrets = await asyncio.gather(
        _trivy(api),
        _read(api, "/api/v1/secrets", "list TLS secrets", _tls,
              query=[("fieldSelector", "type=kubernetes.io/tls")]),
        _read(api, "/apis/cert-manager.io/v1/certificates", "list cert-manager certificates",
              _cert_manager),
        _read(api, "/api/v1/secrets", "list secrets", _secret_row, table=True,
              query=[("includeObject", "Metadata")], every=True),  # K7 needs them all
    )  # fmt: skip
    if secrets and "items" in secrets:
        secrets["items"].sort(key=lambda s: s["created"] or "")
    body = {
        "read_at": now.isoformat(),
        "trivy": trivy,
        "certificates": {
            "tls": tls,
            "cert_manager": {"installed": False}
            if managed is None
            else {"installed": True, **managed},
        },
        "secrets": secrets,
    }
    return _fit(body)
