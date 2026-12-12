"""Clouds on the user's own network: the typed address, the private-host list, trust in the
server's own certificate and nothing secret left behind."""

import asyncio
import logging
from pathlib import Path

import httpx
import pytest

from omnikrux import main
from omnikrux.cloud.http import CloudError
from omnikrux.cloud.onprem import check_host, normalize_endpoint
from omnikrux.infra.engine.creds import cloud_env
from omnikrux.infra.providers.proxmox import _job_covers
from tests.infra import vc_estate
from tests.infra.pve_estate import TOKEN, TOKEN_ID, TOKEN_SECRET, authority, serve


@pytest.mark.parametrize(
    ("typed", "kept"),
    [
        ("https://PVE.lan", "https://pve.lan:8006"),
        (" https://192.168.1.2:443/ ", "https://192.168.1.2:443"),
        ("https://[fd00::2]:8006", "https://[fd00::2]:8006"),
    ],
)
def test_endpoint_has_one_spelling(typed, kept):
    assert normalize_endpoint(typed, 8006) == kept


@pytest.mark.parametrize(
    "typed",
    ["http://pve.lan", "pve.lan", "https://u:p@pve.lan", "https://pve.lan/api", "https://a_b c"],
)
def test_other_addresses_are_refused(typed):
    with pytest.raises(CloudError):
        normalize_endpoint(typed, 8006)


async def test_private_host_needs_the_setting_and_metadata_never_passes(monkeypatch):
    async def private(host, port, **_):
        return [(None, None, None, "", ("192.168.1.2", 0))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", private)
    with pytest.raises(CloudError, match="OMNIKRUX_ONPREM_HOSTS"):
        await check_host("https://pve.lan:8006", [])
    await check_host("https://pve.lan:8006", ["PVE.lan"])
    with pytest.raises(CloudError):
        await check_host("https://169.254.169.254:8006", ["169.254.169.254"])


async def test_connect_checks_the_certificate_and_stores_no_plain_secret(
    tmp_path, tmp_settings, caplog
):
    caplog.set_level(logging.DEBUG)
    async with serve(tmp_path) as pve:
        body = {
            "provider": "proxmox",
            "source": "entered",
            "endpoint": pve.url,
            "token_id": TOKEN_ID,
            "token": TOKEN_SECRET,
            "ca_cert": authority("Another CA")[0],
        }
        settings = tmp_settings.model_copy(update={"data_dir": tmp_path / "app"})
        for allowed, status in (([], 422), (["127.0.0.1"], 201)):
            app = main.create_app(settings.model_copy(update={"onprem_hosts": allowed}))
            async with app.router.lifespan_context(app):
                transport = httpx.ASGITransport(app=app)
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://testserver"
                ) as client:
                    wrong = await client.post("/api/cloud/accounts", json=body)
                    assert wrong.status_code == 422, wrong.text
                    if not allowed:
                        assert "OMNIKRUX_ONPREM_HOSTS" in wrong.text
                        continue
                    assert "certificate" in wrong.text
                    assert not pve.requests  # never sent the token to an untrusted server
                    right = await client.post(
                        "/api/cloud/accounts", json=body | {"ca_cert": pve.ca}
                    )
                    assert right.status_code == status, right.text
                    listed = await client.get("/api/cloud/accounts")
                    assert TOKEN_SECRET not in wrong.text + right.text + listed.text
    stored = b"".join(p.read_bytes() for p in (tmp_path / "app").rglob("*") if p.is_file())
    assert TOKEN_SECRET.encode() not in stored
    assert TOKEN_SECRET not in caplog.text


async def test_vcenter_login_is_checked_and_never_stored_plain(tmp_path, tmp_settings, caplog):
    caplog.set_level(logging.DEBUG)
    async with vc_estate.serve(tmp_path) as vc:
        body = {
            "provider": "vsphere",
            "source": "entered",
            "endpoint": vc.url,
            "username": vc_estate.USER,
            "password": vc_estate.PASSWORD,
            "ca_cert": authority("Another CA")[0],
        }
        settings = tmp_settings.model_copy(
            update={"data_dir": tmp_path / "app", "onprem_hosts": ["127.0.0.1"]}
        )
        app = main.create_app(settings)
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as http:
                wrong_ca = await http.post("/api/cloud/accounts", json=body)
                assert wrong_ca.status_code == 422 and "certificate" in wrong_ca.text
                assert not vc.requests  # the password never left
                body |= {"ca_cert": vc.ca}
                bad = await http.post("/api/cloud/accounts", json=body | {"password": "nope"})
                assert bad.status_code == 422, bad.text
                right = await http.post("/api/cloud/accounts", json=body)
                assert right.status_code == 201, right.text
                listed = await http.get("/api/cloud/accounts")
                said = wrong_ca.text + bad.text + right.text + listed.text
                assert vc_estate.PASSWORD not in said
        assert vc.requests[-1].endswith("/Logout")
    stored = b"".join(p.read_bytes() for p in (tmp_path / "app").rglob("*") if p.is_file())
    assert vc_estate.PASSWORD.encode() not in stored
    assert vc_estate.PASSWORD not in caplog.text and vc_estate.SESSION not in caplog.text


async def test_vsphere_run_gets_the_login_and_only_the_account_ca(tmp_path, monkeypatch):
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    ca = authority()[0]
    lent = {"endpoint": "https://vc.lan", "username": "a@vsphere.local", "password": "p",
            "ca_cert": ca}  # fmt: skip
    env = await cloud_env(_Hub(lent), {"v1": "vsphere"}, tmp_path)
    assert env["VSPHERE_SERVER"] == "vc.lan" and env["VSPHERE_PASSWORD"] == "p"
    assert Path(env["SSL_CERT_FILE"]).parent == tmp_path  # deleted with the run folder
    assert "VSPHERE_ALLOW_UNVERIFIED_SSL" not in env


class _Hub:
    def __init__(self, lent: dict) -> None:
        self.lent = lent

    def drop(self, account_id: str) -> None:
        pass

    async def creds(self, account_id: str) -> dict:
        return self.lent


async def test_run_trusts_only_the_account_ca(tmp_path, monkeypatch):
    monkeypatch.delenv("SSL_CERT_FILE", raising=False)
    ca = authority()[0]
    lent = {"endpoint": "https://pve.lan:8006", "token": TOKEN, "ca_cert": ca}
    env = await cloud_env(_Hub(lent), {"p1": "proxmox"}, tmp_path)
    assert env["PROXMOX_VE_API_TOKEN"] == TOKEN and env["OMNIKRUX_ONLY_CA"]
    assert Path(env["SSL_CERT_FILE"]).parent == tmp_path  # deleted with the run folder
    assert Path(env["SSL_CERT_FILE"]).read_text().strip() == ca.strip()
    assert "PROXMOX_VE_INSECURE" not in env


async def test_init_trusts_the_operator_ca_too_and_plan_does_not(tmp_path, monkeypatch):
    operator = authority("Office proxy")[0]
    (tmp_path / "operator.pem").write_text(operator)
    monkeypatch.setenv("SSL_CERT_FILE", str(tmp_path / "operator.pem"))
    ca = authority()[0]
    lent = {"endpoint": "https://pve.lan:8006", "token": TOKEN, "ca_cert": ca}
    env = await cloud_env(_Hub(lent), {"p1": "proxmox"}, tmp_path)
    assert operator.strip() in Path(env["SSL_CERT_FILE"]).read_text()
    assert Path(env["OMNIKRUX_ONLY_CA"]).read_text().strip() == ca.strip()


async def test_a_nat64_address_is_judged_by_the_address_inside(monkeypatch):
    async def resolve(*args, **kwargs):
        return [(0, 0, 0, "", ("64:ff9b::a00:1", 8006, 0, 0))]

    monkeypatch.setattr(asyncio.get_running_loop(), "getaddrinfo", resolve)
    with pytest.raises(CloudError):
        await check_host("https://pve.example.com:8006", [])


def test_a_backup_job_of_one_node_does_not_cover_another():
    covered = _job_covers([{"all": 1, "node": "pve1"}])
    assert covered(100, None, "pve1") and not covered(100, None, "pve2")
