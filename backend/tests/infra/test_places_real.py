"""States in real backends with real OpenTofu, no cloud: a Google Cloud state moves into a
bucket of fake-gcs-server and back, encrypted there, and the google provider imports a bucket
from it; Oracle's S3-compatible backend block keeps an encrypted state in moto; Azure's azurerm
block is read up to its first request. Needs OpenTofu; the Google tests need fake-gcs-server
(`fsouza/fake-gcs-server -scheme http`) at OMNIKRUX_FAKE_GCS, such as http://127.0.0.1:4443."""

# ruff: noqa: F811 (imported fixtures)

import asyncio
import dataclasses
import json
import os
import re
import secrets
import subprocess
import urllib.request
from pathlib import Path
from urllib.parse import quote

import boto3
import pytest

from omnikrux.infra.codegen import imported
from omnikrux.infra.engine.tofu import BACKEND, Run, backend, encryption, run_env
from omnikrux.infra.models import Account, Environment
from tests.infra.conftest import NOW
from tests.infra.test_environments import TOFU, applied
from tests.infra.test_moto import moto_urls  # noqa: F401  (fixture)
from tests.infra.test_places_moto import held, moved, plan_of, unchanged
from tests.infra.test_real_validate import DEAD, jwt, login, tofu_init

pytestmark = pytest.mark.skipif(TOFU is None, reason="OpenTofu is not installed")
FAKE_GCS = os.environ.get("OMNIKRUX_FAKE_GCS")
needs_gcs = pytest.mark.skipif(not FAKE_GCS, reason="fake-gcs-server is not running")
CODE = 'resource "terraform_data" "note" {\n  input = "%s"\n}\n'


def gcs(method: str, path: str, body: dict | None = None) -> bytes:
    data = json.dumps(body).encode() if body else None
    request = urllib.request.Request(f"{FAKE_GCS}{path}", data=data, method=method,
                                     headers={"Content-Type": "application/json"})  # fmt: skip
    with urllib.request.urlopen(request, timeout=30) as answer:
        return answer.read()


def new_bucket(prefix: str) -> str:
    name = f"{prefix}-{secrets.token_hex(4)}"
    gcs("POST", "/storage/v1/b?project=p1", {"name": name})
    return name


async def google_environment(infra) -> str:
    """An applied Google Cloud environment `g` (service shop, name prod) and an empty bucket."""
    state = infra.app.state
    bucket = new_bucket("states")
    state.runs.tofu = TOFU
    state.runs.extra_env = {"GOOGLE_BACKEND_STORAGE_CUSTOM_ENDPOINT": f"{FAKE_GCS}/storage/v1/"}
    state.endpoints = dataclasses.replace(state.endpoints, gcp_storage=FAKE_GCS)  # old copy removal
    infra.hub.accounts += [{"id": "gcp1", "provider": "gcp", "name": "Shop", "scope": "p1"}]
    infra.hub.lend["gcp1"] = {"kind": "bearer", "token": "ya29.fake", "project": "p1"}
    async with state.sessionmaker() as session:
        session.add_all([
            Account(id="gcp1", provider="gcp", name="Shop", regions=[]),
            Environment(id="g", service="shop", name="prod", account_ids=["gcp1"], definitions=[],
                        code={"main.tf": CODE % "hello"}, created_at=NOW),
        ])  # fmt: skip
        await session.commit()
    await applied(infra.client, await plan_of(infra.client, "g"))
    return bucket


STORED = quote("shop/prod/default.tfstate", safe="")


@pytest.mark.parametrize("there", [
    {"version": 4, "serial": 1, "lineage": "theirs", "resources": [], "outputs": {}},
    {"serial": 1, "lineage": "theirs", "meta": {}, "encrypted_data": "bm90IG91cnM="},
])  # fmt: skip
@needs_gcs
async def test_a_state_already_in_the_bucket_is_never_removed_by_the_check(infra, there):
    # an empty plain state, or one under another key, is someone's: the check refuses, keeps it
    bucket = await google_environment(infra)
    gcs("POST", f"/upload/storage/v1/b/{bucket}/o?uploadType=media&name={STORED}", there)
    answer = await infra.client.post("/api/infra/environments/g/place/plan",
                                     json={"kind": "gcs", "bucket": bucket})  # fmt: skip
    assert not next(c for c in answer.json()["checks"] if c["name"] == "to")["ok"]
    assert gcs("GET", f"/storage/v1/b/{bucket}/o/{STORED}?alt=media") == json.dumps(there).encode()


@needs_gcs
async def test_a_google_state_moves_into_fake_gcs_encrypted_and_back(infra):
    state, client = infra.app.state, infra.client
    bucket = await google_environment(infra)

    await moved(client, "g", {"kind": "gcs", "bucket": bucket})
    stored = f"/storage/v1/b/{bucket}/o/{STORED}?alt=media"
    body = gcs("GET", stored)
    assert b"hello" not in body and "encrypted_data" in json.loads(body)
    assert unchanged(await plan_of(client, "g"))  # the bucket holds the same state
    async with state.sessionmaker() as session:
        (await session.get(Environment, "g")).code = {"main.tf": CODE % "again"}
        await session.commit()
    await applied(client, await plan_of(client, "g"))
    body = gcs("GET", stored)
    assert b"again" not in body and "encrypted_data" in json.loads(body)

    await moved(client, "g", {"kind": "omnikrux"})
    async with state.sessionmaker() as session:
        environment = await session.get(Environment, "g")
        assert environment.place is None and "again" in held(state, environment)
    assert not json.loads(gcs("GET", f"/storage/v1/b/{bucket}/o")).get("items")  # copy removed
    assert unchanged(await plan_of(client, "g"))  # back inside, the same state


@needs_gcs
async def test_the_google_provider_imports_a_bucket_from_fake_gcs(tmp_path):
    """What Write the code would need to read Google Cloud from a fake (codegen/gcp.py
    `local_env` refuses that today): the provider's `storage_custom_endpoint`."""
    bucket = new_bucket("assets")
    head = imported.providers("gcp", "europe-west1", "p1").replace(
        'provider "google" {',
        f'provider "google" {{\n  storage_custom_endpoint = "{FAKE_GCS}/storage/v1/"',
    )
    text = f'{head}\nimport {{\n  to = google_storage_bucket.assets\n  id = "{bucket}"\n}}\n'
    folder = tmp_path / "import"
    env = await asyncio.to_thread(tofu_init, {"main.tf": text}, folder)
    env |= {"GOOGLE_OAUTH_ACCESS_TOKEN": "ya29.fake", "HTTPS_PROXY": DEAD, "HTTP_PROXY": DEAD}
    plan = await asyncio.to_thread(
        subprocess.run, [TOFU, "plan", "-no-color", "-input=false", "-generate-config-out=gen.tf"],
        cwd=folder, env=env, capture_output=True, text=True, timeout=600, check=False,
    )  # fmt: skip
    written = (folder / "gen.tf").read_text() if (folder / "gen.tf").exists() else ""
    assert re.search(rf'(?m)^\s+name\s+= "{bucket}"$', written), plan.stdout + plan.stderr


@pytest.mark.moto
async def test_the_oracle_s3_compatible_block_keeps_an_encrypted_state_in_moto(moto_urls, tmp_path):
    """L29c's block for an Oracle bucket with moto in place of Oracle's S3-compatible API: the
    one line swapped is the endpoint. The keys stand in for a Customer Secret Key (L31)."""
    url = moto_urls["aws_s3"]
    keys = {"AWS_ACCESS_KEY_ID": "test", "AWS_SECRET_ACCESS_KEY": "test"}
    s3 = boto3.client("s3", endpoint_url=url, region_name="us-east-1",
                      aws_access_key_id="test", aws_secret_access_key="test")  # fmt: skip
    s3.create_bucket(Bucket="states")
    place = {"kind": "oci", "namespace": "shopns", "bucket": "states", "key": "shop/prod.tfstate",
             "region": "eu-frankfurt-1"}  # fmt: skip
    oracle = "https://shopns.compat.objectstorage.eu-frankfurt-1.oraclecloud.com"
    block = backend(place)
    assert f'endpoints = {{ s3 = "{oracle}" }}' in block
    block = block.replace(oracle, url)
    cache = Path(os.environ.get("OMNIKRUX_TOFU_CACHE") or tmp_path / "providers")

    async def run(code: str, passphrase: str) -> tuple[dict, bytes]:
        with Run(tofu=TOFU, cache=cache, files={"main.tf": code}) as it:
            it.write(BACKEND, block.encode())
            it.env |= keys | {"TF_ENCRYPTION": encryption(passphrase)}
            await it.init()
            shown, planfile = await it.plan()
            await it.apply(planfile)
            return shown, await it.pull()

    shown, pulled = await run(CODE % "hello", "p" * 32)
    body = s3.get_object(Bucket="states", Key="shop/prod.tfstate")["Body"].read()
    assert b"hello" not in body and "encrypted_data" in json.loads(body)
    assert b"hello" in pulled  # read back through the backend and its encryption
    shown, _pulled = await run(CODE % "hello", "p" * 32)
    assert {a for c in shown["resource_changes"] for a in c["change"]["actions"]} == {"no-op"}


async def test_the_azurerm_block_is_read_up_to_its_first_request(tmp_path):
    """Azurite can't stand in: OpenTofu's azurerm backend has no blob endpoint setting (only a
    metadata host) and OmniKrux's block signs in through the CLI, which asks Resource Manager for
    the account key first. So the block is checked up to that request."""
    place = {"kind": "azurerm", "resource_group": "shop-prod", "storage_account": "shopstates",
             "container": "data", "key": "shop/prod.tfstate"}  # fmt: skip
    folder = tmp_path
    (folder / "main.tf").write_text(CODE % "hello")
    (folder / BACKEND).write_text(backend(place))
    sub, tenant = "00000000-0000-0000-0000-000000000001", "00000000-0000-0000-0000-000000000002"
    lent = {"token": jwt({"aud": "https://management.azure.com", "tid": tenant, "oid": sub}),
            "subscription_id": sub, "tenant_id": tenant, "expires_at": "2099-01-01T00:00:00+00:00"}  # fmt: skip
    cache = Path(os.environ.get("OMNIKRUX_TOFU_CACHE") or tmp_path / "providers")
    env = run_env(folder, cache) | await login("azure", lent)(folder)
    env |= {"HTTPS_PROXY": DEAD, "HTTP_PROXY": DEAD, "TF_ENCRYPTION": encryption("p" * 32)}
    init = await asyncio.to_thread(
        subprocess.run, [TOFU, "init", "-no-color", "-input=false"], cwd=folder, env=env,
        capture_output=True, text=True, timeout=900, check=False,
    )  # fmt: skip
    said = init.stdout + init.stderr
    assert init.returncode != 0 and "127.0.0.1:9" in said, said
    assert "listKeys" in said and "shopstates" in said, said
