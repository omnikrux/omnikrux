"""The code OmniKrux writes for Azure, Google Cloud and Oracle Cloud, checked by `tofu validate`
with the real providers (the versions the code pins): every type Interactive mode writes, Write
the code's output from the recordings, and that code after every grade Fix and a field edit.
Then the import ids those runs send: each must pass the provider's own id parsing and reach its
first read, which a dead proxy (Google Cloud, Azure) or a local listener (Oracle Cloud) answers,
with the login env the runs really get. No cloud is reached. Needs OpenTofu (OMNIKRUX_TOFU or
PATH), which fetches each provider once (OMNIKRUX_TOFU_CACHE keeps them between runs)."""

import asyncio
import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from types import SimpleNamespace

import pytest
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding, rsa
from sqlalchemy import select

from omnikrux.infra import code_edit, codegen, grade
from omnikrux.infra.codegen import imported
from omnikrux.infra.engine.creds import BIN, cloud_env
from omnikrux.infra.engine.tofu import run_env
from omnikrux.infra.models import Environment
from tests.infra import (
    pve_estate,
    test_codify_azure,
    test_codify_gcp,
    test_codify_hetzner,
    test_codify_oci,
    test_codify_proxmox,
    test_codify_vsphere,
)
from tests.infra.test_codegen import (
    CLOUDS,
    cloudflare_environment,
    digitalocean_environment,
    everything,
    hetzner_environment,
    proxmox_environment,
    vsphere_environment,
)
from tests.infra.test_environments import TOFU

pytestmark = pytest.mark.skipif(TOFU is None, reason="OpenTofu is not installed")

# Google types that take no labels: the grade never offers them the tag Fix (grade.NO_LABELS)
NO_LABELS = {"google_compute_firewall", "google_compute_network", "google_compute_subnetwork",
             "google_compute_ssl_certificate"}  # fmt: skip


DEAD = "http://127.0.0.1:9"  # nothing listens there: a provider's first read stops at it
STOPPED = re.compile(r"127\.0\.0\.1:9\b|non-existent remote object")
OCI_CLIENTS = ("oci_core.VirtualNetworkClient", "oci_core.ComputeClient",
               "oci_core.BlockstorageClient", "oci_database.DatabaseClient",
               "oci_mysql.DbSystemClient", "oci_object_storage.ObjectStorageClient",
               "oci_containerengine.ContainerEngineClient", "oci_dns.DnsClient")  # fmt: skip


def tofu_init(files: dict[str, str], folder: Path) -> dict[str, str]:
    """Writes the files and runs `tofu init` (no backend); returns the run's env."""
    folder.mkdir(parents=True)
    for name, text in files.items():
        (folder / name).write_text(text, encoding="utf-8")
    cache = Path(os.environ.get("OMNIKRUX_TOFU_CACHE") or folder.parent / "providers")
    cache.mkdir(parents=True, exist_ok=True)
    env = run_env(folder, cache)
    init = subprocess.run([TOFU, "init", "-backend=false", "-input=false", "-no-color"],
                          cwd=folder, env=env, capture_output=True, text=True, timeout=1200, check=False)  # fmt: skip
    assert init.returncode == 0, init.stdout + init.stderr
    return env


def drop_providers(folder: Path) -> None:
    """Deletes the provider copies `tofu init` made (the Windows cache copies, never links)."""
    shutil.rmtree(folder / ".terraform", ignore_errors=True)


def validate(files: dict[str, str], folder: Path) -> None:
    """`tofu init` then `tofu validate`: fails with the providers' own words."""
    try:
        _validate(files, folder)
    finally:
        drop_providers(folder)


def _validate(files: dict[str, str], folder: Path) -> None:
    env = tofu_init(files, folder)
    checked = subprocess.run([TOFU, "validate", "-json", "-no-color"], cwd=folder, env=env,
                             capture_output=True, text=True, timeout=600, check=False)  # fmt: skip
    result = json.loads(checked.stdout)
    said = [f"{d.get('summary')}: {d.get('detail')} ({(d.get('range') or {}).get('filename')}:"
            f"{((d.get('range') or {}).get('start') or {}).get('line')})"
            for d in result.get("diagnostics", []) if d.get("severity") == "error"]  # fmt: skip
    assert result["valid"], "\n".join(said) + "\n\n" + "\n".join(files.values())


def imports_reach_the_read(text: str, folder: Path, sign_in) -> None:
    """`tofu plan -generate-config-out` for the import blocks alone, as Write the code's first
    run: every id gets past the provider's own parsing to its first read. `sign_in(folder)` gives
    the run's login env, written into the run folder as a real run writes it."""
    head = re.sub(r'(?ms)^(resource|data) "\w+" "\w+" \{\n.*?^\}\n', "", text)
    try:
        _imports_reach_the_read(head, folder, sign_in)
    finally:
        drop_providers(folder)


def _imports_reach_the_read(head: str, folder: Path, sign_in) -> None:
    env = tofu_init({"main.tf": head}, folder)
    env |= asyncio.run(sign_in(folder)) | {"HTTPS_PROXY": DEAD, "HTTP_PROXY": DEAD}
    env |= {f"TF_VAR_{v}": "unused" for v in re.findall(r'(?m)^variable "(\w+)"', head)}
    plan = subprocess.run([TOFU, "plan", "-json", "-input=false", "-generate-config-out=gen.tf"],
                          cwd=folder, env=env, capture_output=True, text=True, timeout=1200, check=False)  # fmt: skip
    said = [f"{d['summary']}: {d.get('detail')}" for d in
            (json.loads(line).get("diagnostic") or {} for line in plan.stdout.splitlines())
            if d.get("severity") == "error"]  # fmt: skip
    # one stopped read per import (the read errors name no address), and no other error
    imports = re.findall(r"(?m)^  to = (\S+)$", head)
    assert imports and [bool(STOPPED.search(e)) for e in said] == [True] * len(imports), (
        imports,
        said,
        plan.stderr,
    )


def jwt(claims: dict) -> str:
    """A token shaped like the clouds' JWTs, signed by nobody."""
    part = lambda d: base64.urlsafe_b64encode(json.dumps(d).encode()).rstrip(b"=").decode()
    return f"{part({'alg': 'RS256'})}.{part(claims | {'exp': 4102444800})}.unsigned"


def login(provider: str, lent: dict):
    """The run's login env from `cloud_env`, with `lent` as the hub's answer."""

    async def lend(_account_id):
        return lent

    hub = SimpleNamespace(drop=lambda _account_id: None, creds=lend, session=lend)

    async def env(folder):
        got = await cloud_env(hub, {"a1": provider}, folder)
        if provider == "azure" and os.name == "nt":
            # Windows can't start the `az` stand-in (a shebang script) by name and would run
            # this machine's own Azure CLI instead
            shim = f'@"{sys.executable}" "{BIN / "az"}" %*\n'
            (folder / "az.cmd").write_text(shim)
            got["PATH"] = f"{folder}{os.pathsep}{got['PATH']}"
        return got

    return env


@pytest.fixture
def listener():
    """A local stand in for every Oracle service the imports read: it keeps each request and
    answers that nothing is there."""
    seen: list[tuple[str, object]] = []

    class Answer(BaseHTTPRequestHandler):
        def do_GET(self):
            seen.append((self.path, self.headers))
            self.send_response(404)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(b'{"code": "NotAuthorizedOrNotFound", "message": "local"}')

        def log_message(self, *_args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Answer)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    yield server.server_address[1], seen
    server.shutdown()


def oracle_session(port: int):
    """L30's run login: a session token bound to a throwaway key, as the hub lends it; every
    service the imports read is pointed at the listener."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    der = key.public_key().public_bytes(serialization.Encoding.DER,
                                        serialization.PublicFormat.SubjectPublicKeyInfo)  # fmt: skip
    token = jwt({"sub": "ocid1.user.oc1..ops"})
    lent = {"token": token, "tenancy": test_codify_oci.TENANCY, "region": test_codify_oci.REGION,
            "fingerprint": ":".join(f"{b:02x}" for b in hashlib.md5(der).digest()),
            "private_key": key.private_bytes(serialization.Encoding.PEM,
                                             serialization.PrivateFormat.PKCS8,
                                             serialization.NoEncryption()).decode()}  # fmt: skip
    hosts = ";".join(  # the provider splits on ";" (oci 9.14.0)
        f"{c}=http://127.0.0.1:{port}" for c in OCI_CLIENTS
    )

    async def env(folder):
        return await login("oci", lent)(folder) | {
            "CLIENT_HOST_OVERRIDES": hosts,
            "NO_PROXY": "127.0.0.1",
        }

    return env, lent, key.public_key()


def signed_with(path: str, headers, public_key) -> str:
    """The request's keyId, once its signature checks out with `public_key` (OCI signature v1)."""
    auth = dict(re.findall(r'(\w+)="([^"]*)"', headers["Authorization"]))
    lines = [f"(request-target): get {path}" if h == "(request-target)" else f"{h}: {headers[h]}"
             for h in auth["headers"].split()]  # fmt: skip
    public_key.verify(base64.b64decode(auth["signature"]), "\n".join(lines).encode(),
                      padding.PKCS1v15(), hashes.SHA256())  # fmt: skip
    return auth["keyId"]


def fixed(code: dict[str, str]) -> dict[str, str]:
    """Every grade Fix the code's blocks can take, one after another, as the Fix button writes
    them; then an Interactive edit of each block's tags."""
    state = SimpleNamespace(service="shop", environment="prod")
    for block in [b for name, text in sorted(code.items()) for b in code_edit.blocks(name, text)]:
        for rule, fixes in grade.FIXES.items():
            fix = fixes.get(block.type, fixes.get("*"))
            if fix is None or (
                rule in ("no-service-tag", "no-env-tag") and block.type in NO_LABELS
            ):
                continue
            try:
                code = fix(code, block.address, state)
            except ValueError:
                continue  # the grade offers no Fix for code that can't take it
    return code


async def environments(infra) -> list[dict[str, str]]:
    async with infra.app.state.sessionmaker() as session:
        return [e.code for e in await session.scalars(select(Environment)) if e.code]


@pytest.mark.parametrize("cloud", CLOUDS)
async def test_every_type_interactive_mode_writes_validates(cloud, tmp_path):
    files = codegen.render(everything(cloud))
    await asyncio.to_thread(validate, files, tmp_path / "written")
    await asyncio.to_thread(validate, fixed(files), tmp_path / "fixed")


async def test_hetzner_write_the_code_validates(tmp_path, fake_cloud):
    async with test_codify_hetzner.written_hetzner(tmp_path, fake_cloud) as (it, tofu, _run):
        async with it.app.state.sessionmaker() as session:
            codes = [e.code for e in await session.scalars(select(Environment)) if e.code]
        await checked(codes, tofu.applied, tmp_path)


async def test_every_hetzner_type_validates_and_its_ids_import(tmp_path):
    files = codegen.render(hetzner_environment())
    await checked([files], [], tmp_path)
    # one import id per type, as Write the code builds them
    ids = {"hcloud_server": "1", "hcloud_volume": "2", "hcloud_network": "3",
           "hcloud_network_subnet": "3-10.0.1.0/24", "hcloud_firewall": "4",
           "hcloud_load_balancer": "5", "hcloud_load_balancer_service": "5__443",
           "hcloud_load_balancer_target": "5__server__1",
           "hcloud_load_balancer_network": "5-3",
           "hcloud_managed_certificate": "6", "hcloud_uploaded_certificate": "7",
           "hcloud_volume_attachment": "2"}  # fmt: skip
    head = imported.providers("hetzner", "fsn1", None)
    blocks = "".join(f'import {{\n  to = {tf}.r\n  id = "{id_}"\n}}\n' for tf, id_ in ids.items())
    token = "t" * 64  # the provider only checks the length before it asks
    await asyncio.to_thread(
        imports_reach_the_read, head + blocks, tmp_path / "ids", login("hetzner", {"token": token})
    )


async def test_every_proxmox_type_validates(tmp_path):
    await checked([codegen.render(proxmox_environment())], [], tmp_path)


async def test_proxmox_write_the_code_validates(tmp_path):
    async with test_codify_proxmox.written_proxmox(tmp_path) as (it, tofu, _run):
        codes = await environments(it)
    await checked(codes, tofu.applied, tmp_path)


async def test_proxmox_import_ids_reach_the_read(tmp_path):
    """One id per type, as Write the code builds them: bpg/proxmox parses each."""
    head = imported.providers("proxmox", "pve1", None)
    blocks = "".join(f'import {{\n  to = {tf}.r\n  id = "{id_}"\n}}\n'
                     for id_, address in test_codify_proxmox.CLOUD.items()
                     for tf in [address.split(".")[0]] if address.split(".")[1] != "cluster")  # fmt: skip
    lent = {"endpoint": "https://pve.invalid:8006", "token": pve_estate.TOKEN, "ca_cert": None}
    await asyncio.to_thread(
        imports_reach_the_read, head + blocks, tmp_path / "ids", login("proxmox", lent)
    )


async def test_every_vsphere_type_validates(tmp_path):
    await checked([codegen.render(vsphere_environment())], [], tmp_path)


async def test_vsphere_write_the_code_validates(tmp_path):
    async with test_codify_vsphere.written_vsphere(tmp_path) as (it, tofu, _run):
        codes = await environments(it)
    await checked(codes, tofu.applied, tmp_path)


async def test_every_cloudflare_type_validates(tmp_path):
    await checked([codegen.render(cloudflare_environment())], [], tmp_path)


async def test_every_digitalocean_type_validates(tmp_path):
    await checked([codegen.render(digitalocean_environment())], [], tmp_path)


async def test_google_write_the_code_validates_and_its_ids_import(infra, tmp_path):
    g = test_codify_gcp
    fake = g.FakeTofu(g.CLOUD, g.GOOGLE, g.SCHEMA)  # as test_codify_gcp's fixture
    infra.app.state.codify.make_run = fake
    infra.hub.accounts = [{"id": "gcp1", "provider": "gcp", "name": "Shop", "scope": g.P}]
    infra.hub.lend["gcp1"] = {"token": "ya29.read-only"}
    await g.test_google_code_imports_plans_nothing_and_asks_about_the_secret(infra, fake, tmp_path)
    await checked(await environments(infra), fake.applied, tmp_path)
    sign_in = login("gcp", {"token": "ya29.unused", "project": g.P})
    for n, text in enumerate(fake.applied):
        await asyncio.to_thread(imports_reach_the_read, text, tmp_path / f"ids{n}", sign_in)


async def test_oracle_write_the_code_validates_and_its_ids_import(infra, listener, tmp_path):
    o = test_codify_oci
    fake = o.FakeTofu(o.CLOUD, o.ORACLE, o.SCHEMA)
    infra.app.state.codify.make_run = fake
    infra.hub.accounts = [{"id": "oci1", "provider": "oci", "name": "Shop", "scope": o.TENANCY}]
    sign_in, lent, public_key = oracle_session(listener[0])

    async def session(_account_id):
        return lent

    infra.hub.session = session
    await o.test_oracle_code_imports_plans_nothing_and_asks_about_the_secrets(
        infra, fake, None, tmp_path
    )
    await checked(await environments(infra), fake.applied, tmp_path)
    for n, text in enumerate(fake.applied):
        await asyncio.to_thread(imports_reach_the_read, text, tmp_path / f"ids{n}", sign_in)
    assert {signed_with(path, headers, public_key) for path, headers in listener[1]} == {
        f"ST${lent['token']}"
    }


async def test_oracle_runs_sign_with_the_session_token_and_import_by_these_paths(
    listener, tmp_path
):
    """L30's login as the real provider reads it, and L29b's import ids as it sends them."""
    sign_in, lent, public_key = oracle_session(listener[0])
    vcn, rules = "ocid1.vcn.oc1.eu-frankfurt-1.aaaa", "ocid1.securitylist.oc1.eu-frankfurt-1.bbbb"
    imports = {"oci_core_vcn.main": vcn, "oci_core_security_list.web": rules,
               "oci_objectstorage_bucket.assets": "n/shopns/b/shop-assets"}  # fmt: skip
    text = imported.providers("oci", test_codify_oci.REGION, None) + "".join(
        f'import {{\n  to = {to}\n  id = "{id_}"\n}}\n' for to, id_ in imports.items()
    )
    await asyncio.to_thread(imports_reach_the_read, text, tmp_path / "ids", sign_in)
    paths = {path.split("?")[0] for path, _headers in listener[1]}
    assert {f"/20160918/vcns/{vcn}", f"/20160918/securityLists/{rules}",
            "/n/shopns/b/shop-assets"} <= paths, paths  # fmt: skip
    keys = {signed_with(path, headers, public_key) for path, headers in listener[1]}
    assert keys == {f"ST${lent['token']}"}  # the session token, never a user or API key id


async def test_azure_write_the_code_validates_and_its_ids_import(tmp_path):
    """Azure's code writer runs from the recording without the API (see test_codify_azure). The
    ids are one per type Write the code imports, as Resource Graph can spell them."""
    text, variables = test_codify_azure.written()
    head = imported.providers("azure", "eastus", None)
    code = {"main.tf": f"{head}\n{text}",
            "variables.tf": "".join(f'variable "{v}" {{\n  type      = string\n  sensitive = true\n}}\n'
                                    for v in variables)}  # fmt: skip
    await checked([code], [], tmp_path)
    sub, tenant = "00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"
    blocks = [f'import {{\n  to = {tf}.r{n}\n  id = "{imported.import_id(type_, native)}"\n}}\n'
              for n, (type_, native) in enumerate(ARG_IDS.items())
              for tf in [imported.TYPES[type_][0]]]  # fmt: skip
    assert {imported.TYPES[t][0] for t in ARG_IDS} == {
        tf for t, (tf, _id) in imported.TYPES.items() if tf.startswith("azurerm_")
    }
    lent = {"token": jwt({"aud": "https://management.azure.com", "tid": tenant, "oid": sub}),
            "subscription_id": sub, "tenant_id": tenant, "expires_at": "2099-01-01T00:00:00+00:00"}  # fmt: skip
    await asyncio.to_thread(
        imports_reach_the_read, head + "".join(blocks), tmp_path / "ids", login("azure", lent)
    )


RG = "/subscriptions/00000000-0000-0000-0000-000000000001/resourcegroups/shop-prod/providers"
ARG_IDS = {  # Resource Graph's type, then an id as it may send it (`resourcegroups` lower case)
    "microsoft.compute/virtualmachines": f"{RG}/Microsoft.Compute/virtualMachines/web",
    "microsoft.compute/disks": f"{RG}/Microsoft.Compute/disks/web-data",
    "microsoft.network/virtualnetworks": f"{RG}/Microsoft.Network/virtualNetworks/main",
    "microsoft.network/networksecuritygroups": f"{RG}/Microsoft.Network/networkSecurityGroups/web",
    "microsoft.network/networkinterfaces": f"{RG}/Microsoft.Network/networkInterfaces/web-nic",
    "microsoft.network/publicipaddresses": f"{RG}/Microsoft.Network/publicIPAddresses/web-ip",
    "microsoft.network/routetables": f"{RG}/Microsoft.Network/routeTables/main",
    "microsoft.network/natgateways": f"{RG}/Microsoft.Network/natGateways/main",
    "microsoft.network/loadbalancers": f"{RG}/Microsoft.Network/loadBalancers/web",
    "microsoft.network/dnszones": f"{RG}/Microsoft.Network/dnszones/shop.example",
    "microsoft.storage/storageaccounts": f"{RG}/Microsoft.Storage/storageAccounts/shopassets",
    "microsoft.keyvault/vaults": f"{RG}/Microsoft.KeyVault/vaults/shop-vault",
    "microsoft.managedidentity/userassignedidentities": f"{RG}/Microsoft.ManagedIdentity/userAssignedIdentities/shop-app",
    "microsoft.containerregistry/registries": f"{RG}/Microsoft.ContainerRegistry/registries/shopacr",
    "microsoft.containerservice/managedclusters": f"{RG}/Microsoft.ContainerService/managedClusters/shop-aks",
    "microsoft.dbforpostgresql/flexibleservers": f"{RG}/Microsoft.DBforPostgreSQL/flexibleServers/shop-pg",
    "microsoft.dbformysql/flexibleservers": f"{RG}/Microsoft.DBforMySQL/flexibleServers/shop-my",
    "microsoft.sql/servers": f"{RG}/Microsoft.Sql/servers/shop-sql",
    "microsoft.cache/redis": f"{RG}/Microsoft.Cache/redis/shop-cache",
    "microsoft.web/serverfarms": f"{RG}/Microsoft.Web/serverFarms/shop-plan",
    "microsoft.operationalinsights/workspaces": f"{RG}/Microsoft.OperationalInsights/workspaces/shop-logs",
}


async def checked(codes: list[dict[str, str]], applied: list[str], tmp_path) -> None:
    """Each environment's code as stored and after its fixes; each import run as it was sent."""
    assert codes
    for n, code in enumerate(codes):
        await asyncio.to_thread(validate, code, tmp_path / f"env{n}")
        await asyncio.to_thread(validate, fixed(code), tmp_path / f"env{n}-fixed")
    for n, text in enumerate(applied):  # with its import blocks
        await asyncio.to_thread(validate, {"main.tf": text}, tmp_path / f"import{n}")


async def test_a_move_from_aws_to_azure_writes_valid_azure_code(tmp_path):
    """Move AWS to Azure: the converted definitions, after the user's picks, are valid Azure code."""
    from omnikrux.infra import replicate

    source = everything("aws")
    target = {"provider": "azure", "account_id": "az1", "region": "westeurope"}
    first = replicate.convert(source["definitions"], target)
    assert first.not_carried
    picks: dict = {}
    for field in first.unresolved:
        value = {
            "image": "Canonical:ubuntu-24_04-lts:server:latest",
            "size": "B_Standard_B1ms" if field["type"] == "database" else "Standard_B2s",
        }[field["path"]]
        picks.setdefault(field["key"], {})[field["path"]] = value
    made = replicate.convert(source["definitions"], target, picks)
    assert not made.unresolved
    from tests.infra.test_codegen import EXTRAS

    for d in made.definitions:  # what Azure needs and the user fills in the editor
        d["extras"] |= EXTRAS["azure"].get(d["type"], {})
    files = codegen.render({**source, "definitions": made.definitions})
    await asyncio.to_thread(validate, files, tmp_path / "moved")
