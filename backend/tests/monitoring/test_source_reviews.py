"""What a review names besides projects: a source delete review lists the dashboards and alert
rules that stop getting data, and rules of the same name can be told apart. Also: names are
unique whatever their case, certificates are read before a source is saved, and a plan for a
cluster that can't be reached says so in plain words."""

import json

from fastapi import HTTPException

from omnikrux.monitoring.install import api as install_api
from omnikrux.monitoring.sources.rules import CA_UNREADABLE, CLIENT_UNREADABLE
from tests.monitoring.test_panel_alerts import ALERT, board, create, panel, save
from tests.monitoring.test_rules_api import add_group, add_rule, rule_body

API = "/api/monitoring"
SOURCES = f"{API}/sources"


def loki_panel() -> dict:
    query = {"ref": "A", "source": {"type": "loki", "id": None}, "expr": '{app="x"}'}
    return panel("p-9", "Logs", queries=[query])


async def test_source_delete_review_names_dashboards_and_rules(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid, sid = linked_project.project_id, linked_project.source_id
    reads = await create(http, pid, board(title="Latency"))
    await create(http, pid, board(loki_panel(), title="Logs only"))
    group = await add_group(http, "Ops", [pid])
    await create(http, group, board(title="Fleet"), kind="group")
    rule = (await add_rule(http, rule_body(pid, name="Slow")))["rule"]

    review = (await http.get(f"{SOURCES}/{sid}/delete-review")).json()
    assert review["dashboards"] == [
        {"id": review["dashboards"][0]["id"], "name": "Fleet", "owner": "Ops"},
        {"id": reads["id"], "name": "Latency", "owner": "Shop"},
    ]
    assert review["alert_rules"] == [{"id": rule["id"], "name": "Slow", "owner": "Shop"}]
    gone = await http.delete(f"{SOURCES}/{sid}", params={"token": review["token"]})
    assert gone.status_code == 204, gone.text


async def test_source_delete_review_skips_what_another_source_still_feeds(
    monitoring_app, linked_project
):
    """A query that names no source reads the project's other Prometheus once this one goes."""
    http, _ = monitoring_app
    pid, sid = linked_project.project_id, linked_project.source_id
    other = await http.post(
        SOURCES, json={"type": "prometheus", "reach": "url", "url": "http://p2.example"}
    )
    linked = await http.put(
        f"{API}/projects/{pid}/sources/{other.json()['id']}", json={"filter": ""}
    )
    assert linked.status_code == 200, linked.text
    await create(http, pid, board(title="Latency"))
    # A rule that names this source moves to the other one too (AlertSync.source_for).
    await add_rule(http, rule_body(pid, name="Slow", source={"type": "prometheus", "id": sid}))
    review = (await http.get(f"{SOURCES}/{sid}/delete-review")).json()
    assert review["dashboards"] == [] and review["alert_rules"] == []


async def test_same_named_rules_are_told_apart(monitoring_app, linked_project):
    http, _ = monitoring_app
    pid = linked_project.project_id
    await add_rule(http, rule_body(pid, name="API latency high"))
    made = await create(http, pid, board())
    await save(http, made, board(panel(alert=ALERT)))
    review = (await http.get(f"{API}/projects/{pid}/delete-review")).json()
    rules = review["alert_rules"]
    assert [r["name"] for r in rules] == ["API latency high"] * 2
    assert sorted(str(r.get("dashboard")) for r in rules) == ["Latency", "None"]
    assert all(r["created_at"] for r in rules)


async def test_source_names_are_unique_whatever_their_case(monitoring_app):
    http, _ = monitoring_app
    body = {"type": "loki", "reach": "url", "url": "http://loki.example"}
    first = await http.post(SOURCES, json=body | {"name": "M9 A loki"})
    assert first.status_code == 201
    taken = await http.post(SOURCES, json=body | {"name": " m9 a LOKI "})
    assert taken.status_code == 409
    assert taken.json()["detail"] == 'A source named "M9 A loki" already exists. Pick another name.'
    own = await http.patch(f"{SOURCES}/{first.json()['id']}", json={"name": "M9 A LOKI"})
    assert own.status_code == 200
    await http.post(SOURCES, json=body | {"name": "alpha"})
    assert [s["name"] for s in (await http.get(SOURCES)).json()] == ["alpha", "M9 A LOKI"]


async def test_unreadable_certificates_are_refused_at_save(monitoring_app):
    http, _ = monitoring_app
    body = {"type": "loki", "reach": "url", "url": "https://loki.example"}
    bad_ca = await http.post(SOURCES, json=body | {"ca_pem": "not a pem"})
    assert (bad_ca.status_code, bad_ca.json()["detail"]) == (422, CA_UNREADABLE)
    mtls = {"type": "mtls", "client_cert_pem": "junk cert", "client_key_pem": "junk key"}
    bad_cert = await http.post(SOURCES, json=body | {"auth": mtls})
    assert (bad_cert.status_code, bad_cert.json()["detail"]) == (422, CLIENT_UNREADABLE)
    assert (await http.get(SOURCES)).json() == []
    # Test connection still answers in its own words, without saving.
    tested = await http.post(f"{SOURCES}/test", json=body | {"ca_pem": "not a pem"})
    assert tested.status_code == 200 and tested.json()["ok"] is False

    saved = (await http.post(SOURCES, json=body)).json()
    patched = await http.patch(f"{SOURCES}/{saved['id']}", json={"ca_pem": "still not"})
    assert (patched.status_code, patched.json()["detail"]) == (422, CA_UNREADABLE)
    patched = await http.patch(f"{SOURCES}/{saved['id']}", json={"auth": mtls})
    assert (patched.status_code, patched.json()["detail"]) == (422, CLIENT_UNREADABLE)


async def test_a_plan_for_an_unreachable_cluster_says_so_plainly(
    monitoring_app, kube_cluster, monkeypatch
):
    http, app = monitoring_app
    name = (await app.state.registry.get(kube_cluster)).name

    async def refused(state, **_):
        cause = ConnectionRefusedError(111, "Connect call failed ('10.0.0.1', 6443)")
        raise HTTPException(status_code=502, detail=f"Can't reach the cluster: {cause}") from cause

    monkeypatch.setattr(install_api, "_make_plan", refused)

    class Installed:
        namespace = "monitoring"

    async def get(cluster_id, **_):
        return Installed()

    monkeypatch.setattr(app.state.monitoring.installs, "get", get)
    plan = await http.post(f"{API}/install/clusters/{kube_cluster}/uninstall/plan", json={})
    assert plan.status_code == 502
    assert plan.json()["detail"] == install_api.messages.PLAN_UNREACHABLE.format(cluster=name)
    assert "Errno" not in plan.text


async def test_other_plan_failures_keep_their_own_words(monitoring_app, kube_cluster, monkeypatch):
    http, app = monitoring_app

    async def refused(state, **_):
        cause = FileNotFoundError(2, "No such file: aws")
        raise HTTPException(
            status_code=502, detail="Couldn't connect: the aws plugin is missing."
        ) from cause

    monkeypatch.setattr(install_api, "_make_plan", refused)

    class Installed:
        namespace = "monitoring"

    async def get(cluster_id, **_):
        return Installed()

    monkeypatch.setattr(app.state.monitoring.installs, "get", get)
    plan = await http.post(f"{API}/install/clusters/{kube_cluster}/uninstall/plan", json={})
    assert plan.status_code == 502
    assert plan.json()["detail"] == "Couldn't connect: the aws plugin is missing."


def _cert_and_key() -> tuple[str, str]:
    """A self-signed client certificate and its key, in PEM."""
    from datetime import UTC, datetime, timedelta

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "m12")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    key_pem = key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    return cert.public_bytes(serialization.Encoding.PEM).decode(), key_pem.decode()


async def test_an_mtls_change_reads_the_new_certificate_with_the_stored_key(monitoring_app):
    http, _ = monitoring_app
    cert, key = _cert_and_key()
    body = {"type": "loki", "reach": "url", "url": "https://loki.example"}
    mtls = {"type": "mtls", "client_cert_pem": cert, "client_key_pem": key}
    saved = await http.post(SOURCES, json=body | {"auth": mtls})
    assert saved.status_code == 201, saved.text
    sid = saved.json()["id"]
    # Only the certificate: the stored key is kept and must belong to it.
    same = await http.patch(
        f"{SOURCES}/{sid}", json={"auth": {"type": "mtls", "client_cert_pem": cert}}
    )
    assert same.status_code == 200, same.text
    other, _ = _cert_and_key()
    wrong = await http.patch(
        f"{SOURCES}/{sid}", json={"auth": {"type": "mtls", "client_cert_pem": other}}
    )
    assert (wrong.status_code, wrong.json()["detail"]) == (422, CLIENT_UNREADABLE)


async def test_source_delete_review_parses_only_dashboards_that_can_name_the_source(
    monitoring_app, linked_project, monkeypatch
):
    http, _ = monitoring_app
    pid, sid = linked_project.project_id, linked_project.source_id
    await create(http, pid, board(title="Latency"))
    await create(http, pid, board(loki_panel(), title="Logs only"))
    parsed: list[str] = []
    real = json.loads

    def counting(text, *a, **k):
        if isinstance(text, str) and '"panels"' in text:
            parsed.append(text)
        return real(text, *a, **k)

    monkeypatch.setattr(json, "loads", counting)
    review = (await http.get(f"{SOURCES}/{sid}/delete-review")).json()
    assert [d["name"] for d in review["dashboards"]] == ["Latency"]
    assert len(parsed) == 1
