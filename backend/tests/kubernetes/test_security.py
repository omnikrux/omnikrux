"""The Kubernetes app's read-only security summary of one cluster, for the Compliance app:
Trivy Operator's reports, certificates and secret ages. No Secret value and no private key ever
leaves it."""

import json
import logging
from base64 import b64encode
from datetime import UTC, datetime, timedelta

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec
from cryptography.x509.oid import NameOID

from omnikrux.hub.internal import RELAY_MAX_BODY
from omnikrux.kube.client import make_api_client
from omnikrux.kubernetes import security
from omnikrux.kubernetes.security import summary
from tests.fakekube import FakeResource, kubeconfig_for

NOW = datetime(2026, 12, 14, 9, 0, tzinfo=UTC)
TRIVY = "aquasecurity.github.io"
KEY_VALUE = "c3VwZXItc2VjcmV0LXZhbHVl"  # a Secret value: must never come out
MATCH = "AKIAIOSFODNN7EXAMPLE"  # what Trivy matched in an image: must never come out


def b64(text: str | bytes) -> str:
    return b64encode(text if isinstance(text, bytes) else text.encode()).decode()


def certificate(cn: str, not_after: datetime) -> tuple[bytes, bytes]:
    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "Demo CA")]))
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(not_after - timedelta(days=90))
        .not_valid_after(not_after)
        .add_extension(x509.SubjectAlternativeName([x509.DNSName(cn)]), critical=False)
        .sign(key, hashes.SHA256())
    )
    pem_key = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return cert.public_bytes(serialization.Encoding.PEM), pem_key


def secret(ns: str, name: str, kind: str, created: datetime, data: dict, **annotations) -> dict:
    return {
        "apiVersion": "v1",
        "kind": "Secret",
        "type": kind,
        "metadata": {
            "name": name,
            "namespace": ns,
            "uid": f"u-{ns}-{name}",
            "creationTimestamp": created.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "annotations": annotations,
        },
        "data": data,
    }


def trivy_labels(kind: str, name: str, ns: str, container: str | None = None) -> dict:
    labels = {
        "trivy-operator.resource.kind": kind,
        "trivy-operator.resource.name": name,
        "trivy-operator.resource.namespace": ns,
    }
    if container:
        labels["trivy-operator.container.name"] = container
    return labels


def trivy(server, *, updated: datetime = NOW - timedelta(hours=3)) -> None:
    R = FakeResource
    server.resources += [
        R(TRIVY, "v1alpha1", "vulnerabilityreports", "VulnerabilityReport", True),
        R(TRIVY, "v1alpha1", "configauditreports", "ConfigAuditReport", True),
        R(TRIVY, "v1alpha1", "exposedsecretreports", "ExposedSecretReport", True),
    ]
    stamp = updated.strftime("%Y-%m-%dT%H:%M:%SZ")
    image = {"artifact": {"repository": "library/shop", "tag": "1.2"},
             "registry": {"server": "index.docker.io"}}  # fmt: skip
    vulns = [
        {"vulnerabilityID": f"CVE-2026-{i}", "resource": "openssl", "installedVersion": "3.0.1",
         "fixedVersion": "3.0.9", "severity": "CRITICAL", "publishedDate": "2026-01-02T00:00:00Z",
         "title": "Overflow", "primaryLink": "https://avd.aquasec.com/x"}
        for i in range(58)
    ] + [
        {"vulnerabilityID": "CVE-2020-1", "resource": "glibc", "installedVersion": "2.1",
         "fixedVersion": "", "severity": "CRITICAL", "publishedDate": "2020-01-01T00:00:00Z"},
        {"vulnerabilityID": "CVE-2025-1", "resource": "curl", "installedVersion": "8.0",
         "fixedVersion": "8.1", "severity": "CRITICAL", "publishedDate": "2025-06-01T00:00:00Z"},
    ] + [
        {"vulnerabilityID": "CVE-2026-900", "resource": "zlib", "installedVersion": "1.2",
         "fixedVersion": "", "severity": "HIGH", "publishedDate": "2026-11-30T00:00:00Z"},
        {"vulnerabilityID": "CVE-2026-901", "resource": "zlib", "installedVersion": "1.2",
         "fixedVersion": "1.3", "severity": "LOW"},
    ]  # fmt: skip
    server.objects[f"vulnerabilityreports.{TRIVY}"][("shop", "replicaset-web-app")] = {
        "metadata": {"name": "replicaset-web-app", "namespace": "shop",
                     "labels": trivy_labels("ReplicaSet", "web", "shop", "app")},
        "report": {**image, "updateTimestamp": stamp, "vulnerabilities": vulns,
                   "summary": {"criticalCount": 60, "highCount": 1, "mediumCount": 0,
                               "lowCount": 1, "unknownCount": 0}},
    }  # fmt: skip
    server.objects[f"configauditreports.{TRIVY}"][("shop", "replicaset-web")] = {
        "metadata": {"name": "replicaset-web", "namespace": "shop",
                     "labels": trivy_labels("ReplicaSet", "web", "shop")},
        "report": {"updateTimestamp": stamp, "checks": [
            {"checkID": "KSV017", "title": "Privileged container", "severity": "HIGH",
             "success": False, "messages": ["Container 'app' should set privileged to false"]},
            {"checkID": "KSV003", "title": "Default capabilities", "severity": "LOW",
             "success": False},
            {"checkID": "KSV001", "title": "Escalation", "severity": "CRITICAL", "success": True},
        ]},
    }  # fmt: skip
    server.objects[f"exposedsecretreports.{TRIVY}"][("shop", "replicaset-web-app")] = {
        "metadata": {"name": "replicaset-web-app", "namespace": "shop",
                     "labels": trivy_labels("ReplicaSet", "web", "shop", "app")},
        "report": {**image, "updateTimestamp": stamp, "secrets": [
            {"ruleID": "aws-access-key-id", "title": "AWS Access Key ID", "severity": "CRITICAL",
             "category": "AWS", "target": "/app/.env", "match": f"AWS_KEY={MATCH}"},
        ]},
    }  # fmt: skip


def cert_manager(server) -> None:
    server.resources.append(
        FakeResource("cert-manager.io", "v1", "certificates", "Certificate", True)
    )
    server.objects["certificates.cert-manager.io"][("shop", "web")] = {
        "metadata": {"name": "web", "namespace": "shop"},
        "spec": {"secretName": "web-tls", "dnsNames": ["shop.example.com"]},
        "status": {"notAfter": "2026-12-20T00:00:00Z", "renewalTime": "2026-12-01T00:00:00Z",
                   "conditions": [{"type": "Ready", "status": "False", "reason": "Failed"}]},
    }  # fmt: skip


def seed_secrets(server) -> bytes:
    """Secrets of each kind, with values and a private key that must stay in the cluster."""
    cert, key = certificate("shop.example.com", NOW + timedelta(days=6))
    old, _ = certificate("old.example.com", NOW - timedelta(days=2))
    store = server.objects["secrets"]
    store[("shop", "web-tls")] = secret(
        "shop", "web-tls", "kubernetes.io/tls", NOW - timedelta(days=80),
        {"tls.crt": b64(cert), "tls.key": b64(key)},
        **{"cert-manager.io/certificate-name": "web"},
    )  # fmt: skip
    store[("shop", "old-tls")] = secret(
        "shop", "old-tls", "kubernetes.io/tls", NOW - timedelta(days=400),
        {"tls.crt": b64(old), "tls.key": b64(key)},
    )  # fmt: skip
    store[("shop", "bad-tls")] = secret(
        "shop", "bad-tls", "kubernetes.io/tls", NOW, {"tls.crt": b64("nope"), "tls.key": KEY_VALUE}
    )
    applied = json.dumps({"data": {"password": KEY_VALUE}})
    store[("shop", "db")] = secret(
        "shop", "db", "Opaque", NOW - timedelta(days=500), {"password": KEY_VALUE},
        **{"kubectl.kubernetes.io/last-applied-configuration": applied},
    )  # fmt: skip
    store[("ci", "builder-token")] = secret(
        "ci", "builder-token", "kubernetes.io/service-account-token", NOW - timedelta(days=30),
        {"token": KEY_VALUE}, **{"kubernetes.io/service-account.name": "builder"},
    )  # fmt: skip
    return key


async def read(server) -> dict:
    api = await make_api_client(kubeconfig_for(server))
    try:
        return await summary(api, NOW)
    finally:
        await api.close()


async def test_summary_reads_trivy_certificates_and_secret_ages(fake_api, caplog):
    caplog.set_level(logging.DEBUG)
    trivy(fake_api)
    cert_manager(fake_api)
    key = seed_secrets(fake_api)
    got = await read(fake_api)

    assert got["read_at"] == NOW.isoformat()
    t = got["trivy"]
    assert t["installed"] is True
    [report] = t["vulnerabilities"]["items"]
    assert report | {"top": None} == {
        "namespace": "shop", "workload": "ReplicaSet/web", "container": "app",
        "image": "index.docker.io/library/shop:1.2", "updated": "2026-12-14T06:00:00Z",
        "counts": {"critical": 60, "high": 1, "medium": 0, "low": 1}, "top": None,
    }  # fmt: skip
    assert len(report["top"]) == 21  # 20 critical at most, then the high ones
    assert report["top"][0] == {  # the oldest with a fix comes first
        "id": "CVE-2025-1", "severity": "CRITICAL", "package": "curl", "installed": "8.0",
        "fixed": "8.1", "published": "2025-06-01T00:00:00Z",
    }  # fmt: skip
    assert "CVE-2020-1" not in {v["id"] for v in report["top"]}  # no fix: after the fixable 58
    assert report["top"][-1]["fixed"] is None  # no fix yet
    [audit] = t["config"]["items"]
    assert audit["workload"] == "ReplicaSet/web"
    assert audit["failed"] == [
        {"id": "KSV017", "title": "Privileged container", "severity": "HIGH"}
    ]
    [found] = t["secrets"]["items"]
    assert found["secrets"] == [
        {"rule": "aws-access-key-id", "title": "AWS Access Key ID", "severity": "CRITICAL",
         "target": "/app/.env"},
    ]  # fmt: skip

    tls = {c["name"]: c for c in got["certificates"]["tls"]["items"]}
    assert tls["web-tls"] | {"not_after": None} == {
        "namespace": "shop", "name": "web-tls", "subject": "shop.example.com",
        "issuer": "Demo CA", "dns": ["shop.example.com"], "certificate": "web", "not_after": None,
    }  # fmt: skip
    assert tls["web-tls"]["not_after"].startswith("2026-12-20")
    assert tls["old-tls"]["not_after"].startswith("2026-12-12")
    assert tls["bad-tls"] == {"namespace": "shop", "name": "bad-tls", "certificate": None,
                              "error": "The certificate in tls.crt can't be read."}  # fmt: skip
    assert got["certificates"]["cert_manager"] == {"installed": True, "truncated": False, "items": [
        {"namespace": "shop", "name": "web", "secret": "web-tls", "ready": False,
         "not_after": "2026-12-20T00:00:00Z", "renewal": "2026-12-01T00:00:00Z",
         "dns": ["shop.example.com"]},
    ]}  # fmt: skip

    rows = got["secrets"]["items"]
    assert [(r["namespace"], r["name"]) for r in rows] == [
        ("shop", "db"),
        ("shop", "old-tls"),
        ("shop", "web-tls"),
        ("ci", "builder-token"),
        ("shop", "bad-tls"),
    ]  # oldest first
    assert rows[0] == {"namespace": "shop", "name": "db", "type": "Opaque",
                       "created": f"{(NOW - timedelta(days=500)):%Y-%m-%dT%H:%M:%SZ}",
                       "service_account": None}  # fmt: skip
    assert rows[3]["service_account"] == "builder"

    out = json.dumps(got)
    for kept in (KEY_VALUE, MATCH, b64(key), key.decode().splitlines()[1], "last-applied"):
        assert kept not in out
        assert kept not in caplog.text


async def test_summary_without_trivy_or_cert_manager(fake_api):
    got = await read(fake_api)
    assert got["trivy"] == {"installed": False}
    assert got["certificates"]["cert_manager"] == {"installed": False}
    assert got["certificates"]["tls"] == {"items": [], "truncated": False}
    assert got["secrets"] == {"items": [], "truncated": False}


async def test_each_part_says_in_words_what_could_not_be_read(fake_api):
    trivy(fake_api)
    fake_api.forbidden_kinds.add("secrets")
    fake_api.broken_groups.add(TRIVY)
    got = await read(fake_api)
    assert set(got["trivy"]) == {"error"}
    assert "list" in got["trivy"]["error"]
    assert got["secrets"]["error"].startswith("Not allowed to list secrets")
    assert got["certificates"]["tls"]["error"].startswith("Not allowed to list TLS secrets")
    assert got["certificates"]["cert_manager"] == {"installed": False}


@pytest.mark.parametrize("label", ["trivy", "cert"])
async def test_a_report_with_an_odd_shape_never_breaks_the_summary(fake_api, label):
    trivy(fake_api)
    cert_manager(fake_api)
    key = f"vulnerabilityreports.{TRIVY}" if label == "trivy" else "certificates.cert-manager.io"
    fake_api.objects[key][("x", "odd")] = {
        "metadata": {"name": "odd", "namespace": "x"},
        "report": "nope",
        "status": 3,
        "spec": None,
    }
    got = await read(fake_api)
    assert got["trivy"]["installed"] is True
    assert len(got["certificates"]["cert_manager"]["items"]) == (2 if label == "cert" else 1)


async def test_secrets_not_answered_as_a_table_are_an_error_never_an_empty_list(
    fake_api, monkeypatch
):
    # A proxy that drops the Table request answers a plain SecretList: no rows to count.
    monkeypatch.setattr("omnikrux.kubernetes.security.TABLE", "application/json")
    got = await read(fake_api)
    assert got["secrets"] == {
        "error": "Couldn't list secrets: the cluster did not answer as a table."
    }


def test_the_answer_stays_under_the_relay_limit():
    def part(n: int, extra: int) -> dict:
        return {"items": [{"n": i, "pad": "é" * extra} for i in range(n)], "truncated": False}

    vulns = {"items": [{"top": ["x" * 1000] * 30} for _ in range(100)], "truncated": False}
    body = {
        "trivy": {"installed": True, "vulnerabilities": vulns, "config": part(10, 10)},
        "certificates": {"tls": part(5, 10), "cert_manager": {"installed": False}},
        "secrets": part(8, 10),
    }
    cut = security._fit(body)
    # The named vulnerabilities go first, and that is enough here.
    assert security._size(cut) <= security.BUDGET < RELAY_MAX_BODY
    assert cut["trivy"]["vulnerabilities"]["truncated"]
    assert len(cut["trivy"]["vulnerabilities"]["items"]) == 100
    assert not cut["secrets"]["truncated"] and not cut["trivy"]["config"]["truncated"]

    body["secrets"] = part(3000, 500)  # still too big: the biggest list is halved
    cut = security._fit(body)
    assert security._size(cut) <= security.BUDGET
    assert cut["secrets"]["truncated"] and cut["secrets"]["items"][0]["n"] == 0
    assert not cut["trivy"]["config"]["truncated"]


def _page(names, more=None):
    return {"kind": "Table", "columnDefinitions": [{"name": "Name"}, {"name": "Type"}],
            "rows": [{"cells": [n, "Opaque"], "object": {"metadata": {"namespace": "shop", "name": n}}}
                     for n in names], "metadata": {"continue": more}}  # fmt: skip


async def test_every_page_of_secrets_is_read_and_a_cut_read_says_so(monkeypatch):
    from kubernetes_asyncio.client.exceptions import ApiException

    pages, asked = {None: _page(["a"], "p2"), "p2": _page(["b"], "p3"), "p3": _page(["c"])}, []

    async def answer(api, method, path, *, timeout, query, accept):
        more = dict(query).get("continue")
        asked.append(more)
        if more == "boom":
            raise ApiException(status=500, reason="broken")
        return pages[more]

    monkeypatch.setattr(security, "call_json", answer)
    every = {"table": True, "every": True}
    got = await security._read(
        None, "/api/v1/secrets", "list secrets", security._secret_row, **every
    )
    assert [s["name"] for s in got["items"]] == ["a", "b", "c"] and not got["truncated"]
    assert asked == [None, "p2", "p3"]
    one = await security._read(
        None, "/api/v1/secrets", "list secrets", security._secret_row, table=True
    )
    assert [s["name"] for s in one["items"]] == ["a"] and one[
        "truncated"
    ]  # the other kinds: one page
    pages["p2"] = _page(["b"], "boom")
    got = await security._read(
        None, "/api/v1/secrets", "list secrets", security._secret_row, **every
    )
    # a later page failed: the pages read are kept, marked as a cut read
    assert [s["name"] for s in got["items"]] == ["a", "b"] and got["truncated"]
    pages["p2"] = _page(["b"], "p3")
    monkeypatch.setattr(security, "SECONDS", 0.0)  # out of time after the first page
    got = await security._read(
        None, "/api/v1/secrets", "list secrets", security._secret_row, **every
    )
    assert [s["name"] for s in got["items"]] == ["a"] and got["truncated"]
