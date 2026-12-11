"""Oracle Cloud changes end to end: a code edit plans and applies with a session token the hub
mints from the stored API key against the fake Oracle Cloud (tests/fakecloud.py). OpenTofu is
faked, so no real Oracle account, provider or binary answers it: the test proves what the run is
given (env and files) and that the API key's bytes are in none of it."""

import os
import shutil
import stat
import tempfile
from datetime import timedelta
from pathlib import Path
from typing import ClassVar

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from omnikrux.cloud.adapters import make_adapters
from omnikrux.cloud.dirs import CloudDirs
from omnikrux.cloud.http import CloudHttp
from omnikrux.cloud.types import AccountConfig
from omnikrux.infra import code_edit
from omnikrux.infra.engine.creds import NO_STATE_KEY, OCI_EXPIRED, oci_state_env
from omnikrux.infra.engine.tofu import TofuFailed
from omnikrux.infra.models import Account, Environment
from tests.infra.conftest import NOW
from tests.infra.test_code_edit import ended

TENANCY, USER, FINGERPRINT = "ocid1.tenancy.oc1..shop", "ocid1.user.oc1..ops", "aa:bb"
REGION = "eu-frankfurt-1"
MAIN = """resource "oci_objectstorage_bucket" "assets" {
  name           = "shop-assets"
  namespace      = "shopns"
  compartment_id = "ocid1.compartment.oc1..prod"
}
"""
CHANGE = {"resource_changes": [{"address": "oci_objectstorage_bucket.assets",
                                "type": "oci_objectstorage_bucket",
                                "change": {"actions": ["update"], "before": {"name": "a"},
                                           "after": {"name": "b"}}}]}  # fmt: skip


class FakeRun:
    """A run folder like the real one: made on enter, removed on exit. It keeps what OpenTofu
    would have been given at plan and apply time."""

    seen: ClassVar[list[dict]] = []
    folders: ClassVar[list[Path]] = []

    def __init__(self):
        self.env, self.lock_file, self.on_state = {}, None, None

    def __enter__(self):
        self.folder = Path(tempfile.mkdtemp(prefix="omnikrux-run-"))
        FakeRun.folders.append(self.folder)
        return self

    def __exit__(self, *exc):
        shutil.rmtree(self.folder, ignore_errors=True)
        return False

    def _keep(self, step):
        files = {p.relative_to(self.folder).as_posix(): (p.read_bytes(), stat.S_IMODE(p.stat().st_mode))
                 for p in self.folder.rglob("*") if p.is_file()}  # fmt: skip
        FakeRun.seen.append({"step": step, "env": dict(self.env), "files": files})

    def write(self, name, data):
        (self.folder / name).write_bytes(data)

    async def init(self):
        pass

    async def plan(self, *_args, **_kw):
        self._keep("plan")
        return CHANGE, b"planfile"

    async def apply(self, planfile):
        self._keep("apply")


@pytest.fixture
async def oracle(infra, fake_cloud, tmp_path, monkeypatch):
    """An Oracle environment with written code; the hub mints sessions with the real adapter."""
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    fake_cloud.oci.keys[f"{TENANCY}/{USER}/{FINGERPRINT}"] = key.public_key().public_bytes(
        serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
    )
    api_key = key.private_bytes(
        serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption()
    ).decode()
    http = CloudHttp()
    adapter = make_adapters(
        http, fake_cloud.endpoints(), CloudDirs(tmp_path, tmp_path, tmp_path, tmp_path)
    )["oci"]
    config = AccountConfig(id="oci1", provider="oci", source="entered", scope=TENANCY,
                           settings={"tenancy_ocid": TENANCY, "user_ocid": USER,
                                     "fingerprint": FINGERPRINT, "regions": [REGION]},
                           secret={"private_key": api_key})  # fmt: skip
    minted: list[dict] = []

    async def session(account_id):
        assert account_id == "oci1"
        minted.append(await adapter.session(config))
        return minted[-1]

    infra.hub.session = session
    infra.hub.accounts = [{"id": "oci1", "provider": "oci", "name": "Shop", "scope": TENANCY}]
    FakeRun.seen, FakeRun.folders = [], []
    runs = infra.app.state.runs

    async def same(runs, files):
        return dict(files)

    monkeypatch.setattr(runs, "_run", lambda plan, environment: FakeRun())
    monkeypatch.setattr(code_edit, "formatted", same)
    async with infra.app.state.sessionmaker() as db:
        db.add(Account(id="oci1", provider="oci", name="Shop"))
        db.add(Environment(id="env1", service="shop", name="prod", account_ids=["oci1"],
                           definitions=[], code={"main.tf": MAIN}, created_at=NOW))  # fmt: skip
        await db.commit()
    infra.api_key, infra.minted = api_key, minted
    try:
        yield infra
    finally:
        await http.close()


async def planned(infra) -> dict:
    client = infra.client
    got = (await client.get("/api/infra/environments/env1/code")).json()
    answer = await client.post("/api/infra/environments/env1/code/plan", json={
        "files": [{"name": "main.tf", "text": MAIN.replace('"shop-assets"', '"shop-media"')}],
        "version": got["version"]})  # fmt: skip
    assert answer.status_code == 201, answer.text
    plan = await ended(infra, answer.json()["id"])
    assert plan["status"] == "ready", repr(plan)
    return plan


async def test_an_oracle_code_edit_plans_and_applies_and_the_api_key_stays_in_the_hub(
    oracle, fake_cloud
):
    plan = await planned(oracle)
    applied = await oracle.client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    assert applied.status_code == 200, applied.text
    done = await ended(oracle, plan["id"])
    assert done["status"] == "applied", done

    assert [s["step"] for s in FakeRun.seen] == ["plan", "apply"]
    assert len(oracle.minted) == 2  # a fresh token and key pair for each run
    assert oracle.minted[0]["private_key"] != oracle.minted[1]["private_key"]
    for seen, lent, folder in zip(FakeRun.seen, oracle.minted, FakeRun.folders, strict=True):
        env, files = seen["env"], seen["files"]
        assert env["OCI_AUTH"] == "SecurityToken" and env["OCI_REGION"] == REGION
        assert (
            env["TF_HOME_OVERRIDE"] == str(folder) and env["OCI_CONFIG_FILE_PROFILE"] == "DEFAULT"
        )
        assert files[".oci/session_token"][0].decode() == lent["token"]
        assert lent["token"] in fake_cloud.oci.sessions  # the cloud bound it to this key
        throwaway = serialization.load_pem_private_key(files[".oci/session_key.pem"][0], None)
        assert fake_cloud.oci.sessions[lent["token"]] == throwaway.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo
        )
        config = files[".oci/config"][0].decode()
        assert f"tenancy={TENANCY}\n" in config and f"fingerprint={lent['fingerprint']}\n" in config
        if os.name == "posix":  # Windows has no mode bits to check
            assert {mode for name, (_, mode) in files.items() if name.startswith(".oci/")} == {
                0o600
            }
        assert not folder.exists()  # the token and its key went with the run folder

    # no line of the API key's PEM body is in any env, file, answer, audit line or the output
    history = (await oracle.client.get("/api/infra/environments/env1/history")).json()
    shown = repr([FakeRun.seen, done, history, oracle.hub.audit, oracle.minted])
    body = [line for line in oracle.api_key.splitlines() if not line.startswith("-")]
    assert body and all(line not in shown for line in body)


@pytest.mark.parametrize(("minutes", "expired"), [(61, True), (5, False)])
async def test_a_session_that_runs_out_during_a_long_apply_says_so(
    oracle, monkeypatch, minutes, expired
):
    plan = await planned(oracle)
    state = oracle.app.state.runs.state

    async def late_failure(run, planfile):
        monkeypatch.setattr(state, "clock", lambda: NOW + timedelta(minutes=minutes))
        raise TofuFailed("The bucket name is taken.", code="tofu")

    monkeypatch.setattr(FakeRun, "apply", late_failure)
    await oracle.client.post(f"/api/infra/plans/{plan['id']}/apply", json={})
    failed = await ended(oracle, plan["id"])
    assert failed["status"] == "failed"
    assert (OCI_EXPIRED in repr(failed)) is expired, failed
    assert ("The bucket name is taken." in repr(failed)) is not expired, failed


async def test_a_removed_login_never_runs_without_one(oracle):
    async with oracle.app.state.sessionmaker() as db:
        await db.delete(await db.get(Account, "oci1"))
        await db.commit()
    client = oracle.client
    got = (await client.get("/api/infra/environments/env1/code")).json()
    answer = await client.post("/api/infra/environments/env1/code/plan", json={
        "files": [{"name": "main.tf", "text": MAIN.replace('"shop-assets"', '"shop-media"')}],
        "version": got["version"]})  # fmt: skip
    plan = await ended(oracle, answer.json()["id"])
    assert plan["status"] == "failed" and "login was removed" in repr(plan), plan
    assert not FakeRun.seen


async def test_a_login_the_cloud_will_not_mint_for_says_what_to_check(oracle, fake_cloud):
    fake_cloud.oci.upst_refused = True
    client = oracle.client
    got = (await client.get("/api/infra/environments/env1/code")).json()
    answer = await client.post("/api/infra/environments/env1/code/plan", json={
        "files": [{"name": "main.tf", "text": MAIN.replace('"shop-assets"', '"shop-media"')}],
        "version": got["version"]})  # fmt: skip
    plan = await ended(oracle, answer.json()["id"])
    assert plan["status"] == "failed" and "API key is still active" in repr(plan), plan
    assert not FakeRun.seen


PLACE = {"kind": "oci", "namespace": "shopns", "bucket": "states", "region": REGION,
         "key": "shop/prod.tfstate"}  # fmt: skip
STATE_KEY = {"access_key_id": "ck0123456789abcdef", "secret_access_key": "sentinel+Oracle/Secret=1"}


async def placed(infra, place) -> None:
    async with infra.app.state.sessionmaker() as db:
        environment = await db.get(Environment, "env1")
        environment.place = place
        environment.state_key = infra.app.state.box.encrypt(b"passphrase-0123456789")
        await db.commit()


async def test_a_state_in_an_oracle_bucket_gets_the_key_in_the_env_only(oracle):
    await placed(oracle, PLACE)
    oracle.hub.state_keys["oci1"] = STATE_KEY
    await planned(oracle)
    [seen] = FakeRun.seen
    assert seen["env"]["AWS_ACCESS_KEY_ID"] == STATE_KEY["access_key_id"]
    assert seen["env"]["AWS_SECRET_ACCESS_KEY"] == STATE_KEY["secret_access_key"]
    assert 'backend "s3"' in seen["files"]["backend.tf"][0].decode()
    secret = STATE_KEY["secret_access_key"].encode()
    assert not any(secret in data for data, _mode in seen["files"].values())


async def test_a_state_in_omnikrux_never_asks_for_the_key(oracle):
    oracle.hub.state_keys["oci1"] = STATE_KEY
    await planned(oracle)
    [seen] = FakeRun.seen
    assert "AWS_ACCESS_KEY_ID" not in seen["env"] and "AWS_SECRET_ACCESS_KEY" not in seen["env"]
    assert "oci1" in oracle.hub.lent and len(oracle.minted) == 1  # the session only


async def test_an_oracle_bucket_without_the_key_fails_before_opentofu(oracle):
    await placed(oracle, PLACE)
    client = oracle.client
    got = (await client.get("/api/infra/environments/env1/code")).json()
    answer = await client.post("/api/infra/environments/env1/code/plan", json={
        "files": [{"name": "main.tf", "text": MAIN.replace('"shop-assets"', '"shop-media"')}],
        "version": got["version"]})  # fmt: skip
    plan = await ended(oracle, answer.json()["id"])
    assert plan["status"] == "failed" and NO_STATE_KEY in repr(plan), plan
    assert not FakeRun.seen and oracle.minted == []


async def test_a_new_oracle_resource_plans_in_the_tenancy_compartment(oracle):
    """Write the code leaves a new resource's compartment to `scope_<account>`: the run sets it."""
    new = MAIN.replace('"ocid1.compartment.oc1..prod"', "var.scope_oci1") + (
        'variable "scope_oci1" {\n  type        = string\n  description = "scope:oci1"\n}\n'
    )
    client = oracle.client
    got = (await client.get("/api/infra/environments/env1/code")).json()
    answer = await client.post("/api/infra/environments/env1/code/plan", json={
        "files": [{"name": "main.tf", "text": new}], "version": got["version"]})  # fmt: skip
    assert answer.status_code == 201, answer.text
    plan = await ended(oracle, answer.json()["id"])
    assert plan["status"] == "ready", repr(plan)
    [seen] = FakeRun.seen
    assert seen["env"]["TF_VAR_scope_oci1"] == TENANCY


async def test_aws_and_oracle_together_never_put_state_in_an_oracle_bucket():
    # the AWS login would fill the same AWS_ACCESS_KEY_ID: refused before the hub is asked
    with pytest.raises(TofuFailed) as failed:
        await oci_state_env(None, {"a": "aws", "o": "oci"})
    assert failed.value.code == "invalid"
