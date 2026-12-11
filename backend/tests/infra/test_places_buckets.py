"""A state moves into a Google Cloud Storage bucket or an OCI bucket and back without OpenTofu
or a cloud: `Bucket` stands in for `tofu init/state push/state pull` against the backend block
OmniKrux writes, and keeps only what OpenTofu's encryption would let it read back."""

import asyncio
import json
import re

import pytest

from omnikrux.infra import places
from omnikrux.infra.engine.tofu import TofuFailed
from omnikrux.infra.models import Account, Environment, PlaceMove
from tests.infra.conftest import NOW
from tests.infra.test_providers_fakes import FakeHttp

STATE = {"version": 4, "lineage": "l1", "resources": [{"mode": "managed", "type": "x"}]}


class Http(FakeHttp):
    async def close(self) -> None:
        pass


class Bucket:
    """Every backend block to the (passphrase, state) pushed there; a run reads it back only
    with the same passphrase, as a state encrypted by OpenTofu."""

    def __init__(self, folder) -> None:
        self.folder = folder
        self.held: dict[str, tuple[str, bytes]] = {}
        self.envs: list[dict] = []

    def __call__(self, **_kw):
        return BucketRun(self)


class BucketRun:
    def __init__(self, bucket: Bucket) -> None:
        self.bucket, self.env, self.files, self.folder = bucket, {}, {}, bucket.folder

    def __enter__(self):
        return self

    def __exit__(self, *_exc) -> None:
        pass

    def write(self, name: str, data: bytes) -> None:
        self.files[name] = data.decode()

    def _where(self) -> tuple[str, str]:
        found = re.search(r'passphrase = "([^"]*)"', self.env["TF_ENCRYPTION"])
        return self.files[places.BACKEND], found.group(1)

    async def init(self) -> None:
        self.bucket.envs.append(dict(self.env))

    async def push(self, state: bytes) -> None:
        backend, passphrase = self._where()
        assert backend not in self.bucket.held, "OpenTofu refuses to overwrite a state"
        assert passphrase, "a state in a bucket is always encrypted"
        self.bucket.held[backend] = (passphrase, state)

    async def pull(self) -> bytes:
        backend, passphrase = self._where()
        if backend not in self.bucket.held:
            return b""
        key, state = self.bucket.held[backend]
        if key != passphrase or "enforced = true" not in self.env["TF_ENCRYPTION"]:
            raise TofuFailed("The state could not be decrypted.")
        return state


@pytest.fixture
async def cloud(infra, monkeypatch, tmp_path):
    bucket = Bucket(tmp_path)
    monkeypatch.setattr(places, "Run", bucket)
    state = infra.app.state
    state.http = Http({})
    infra.hub.accounts += [{"id": "gcp1", "provider": "gcp", "name": "Shop", "scope": "p1"},
                           {"id": "oci1", "provider": "oci", "name": "Shop", "scope": "t"}]  # fmt: skip
    infra.hub.lend["gcp1"] = {"kind": "bearer", "token": "tok", "project": "p1"}
    async with state.sessionmaker() as session:
        for provider in ("gcp", "oci"):
            session.add_all([
                Account(id=f"{provider}1", provider=provider, name="Shop", regions=[]),
                Environment(id=provider, service=provider, name="prod", account_ids=[f"{provider}1"],
                            definitions=[], code={"main.tf": "#"}, created_at=NOW,
                            state=state.box.encrypt(json.dumps(STATE).encode())),
            ])  # fmt: skip
        await session.commit()
    return bucket


async def moved(infra, env_id: str, place: dict) -> dict:
    answer = await infra.client.post(f"/api/infra/environments/{env_id}/place/plan", json=place)
    assert answer.status_code == 201, answer.text
    move = answer.json()
    assert all(c["ok"] for c in move["checks"]), move["checks"]
    answer = await infra.client.post(f"/api/infra/place-moves/{move['id']}/apply")
    assert answer.status_code == 202, answer.text
    for _ in range(300):
        got = (await infra.client.get(f"/api/infra/place-moves/{move['id']}")).json()
        if got["status"] in ("done", "failed"):
            return got
        await asyncio.sleep(0.05)
    raise AssertionError("a move never ended")


async def held(infra, env_id: str) -> tuple[dict | None, bytes | None]:
    async with infra.app.state.sessionmaker() as session:
        environment = await session.get(Environment, env_id)
        return environment.place, environment.state


async def test_a_gcp_state_moves_to_a_gcs_bucket_encrypted_and_back(infra, cloud):
    box = infra.app.state.box
    got = await moved(infra, "gcp", {"kind": "gcs", "bucket": "shop-states"})
    assert (got["status"], got["error"]) == ("done", None)
    assert got["to"]["kind"] == "gcs" and got["to"]["key"] == "gcp/prod"  # a prefix, no file
    place, state = await held(infra, "gcp")
    assert place == {"kind": "gcs", "bucket": "shop-states", "key": "gcp/prod"}
    assert state and json.loads(box.decrypt(state)) == STATE  # the copy read back
    [(backend, (passphrase, pushed))] = cloud.held.items()
    assert backend == ('terraform {\n  backend "gcs" {\n    bucket = "shop-states"\n'
                       '    prefix = "gcp/prod"\n  }\n}\n')  # fmt: skip
    assert "tok" not in backend and json.loads(pushed) == STATE
    async with infra.app.state.sessionmaker() as session:
        assert box.decrypt((await session.get(Environment, "gcp")).state_key).decode() == passphrase
    assert all(e["GOOGLE_OAUTH_ACCESS_TOKEN"] == "tok" for e in cloud.envs)

    infra.app.state.http = http = Http({
        "https://storage.googleapis.com/storage/v1/b/shop-states/o/gcp%2Fprod%2Fdefault.tfstate": ""})  # fmt: skip
    got = await moved(infra, "gcp", {"kind": "omnikrux"})
    assert (got["status"], got["error"]) == ("done", None)
    place, state = await held(infra, "gcp")
    assert place is None and json.loads(box.decrypt(state)) == STATE
    [(method, _url, headers, _body)] = http.calls  # the old copy is removed after the switch
    assert method == "DELETE" and headers["Authorization"] == "Bearer tok"


async def test_the_empty_state_gcs_writes_on_a_first_read_is_removed_by_the_check(
    infra, cloud, monkeypatch
):
    # real OpenTofu's gcs backend writes an empty state when a new key is first read (L32)
    read = BucketRun.pull

    async def pull(self):
        return await read(self) or json.dumps({"version": 4, "lineage": "new"}).encode()

    monkeypatch.setattr(BucketRun, "pull", pull)
    url = "https://storage.googleapis.com/storage/v1/b/shop-states/o/gcp%2Fprod%2Fdefault.tfstate"
    infra.app.state.http = http = Http({url: ""})
    answer = await infra.client.post("/api/infra/environments/gcp/place/plan",
                                     json={"kind": "gcs", "bucket": "shop-states"})  # fmt: skip
    assert all(c["ok"] for c in answer.json()["checks"]), answer.json()["checks"]
    assert [(m, u) for m, u, _h, _b in http.calls] == [("DELETE", url)]


async def test_a_gcs_place_is_checked_and_reached_only_by_its_own_cloud(infra, cloud):
    for bad in ({"kind": "gcs"}, {"kind": "gcs", "bucket": "Bad Name"},
                {"kind": "gcs", "bucket": "ok-name", "key": "../up"}):  # fmt: skip
        answer = await infra.client.post("/api/infra/environments/gcp/place/plan", json=bad)
        assert answer.status_code == 422, bad
    answer = await infra.client.post("/api/infra/environments/gcp/place/plan",
                                     json={"kind": "s3", "bucket": "b-1", "region": "eu-west-1"})  # fmt: skip
    assert answer.json()["detail"]["code"] == "wrong_provider"
    cloud.held['terraform {\n  backend "gcs" {\n    bucket = "taken"\n    prefix = "gcp/prod"\n  }\n}\n'] = ("k", b"{}")  # fmt: skip
    answer = await infra.client.post("/api/infra/environments/gcp/place/plan",
                                     json={"kind": "gcs", "bucket": "taken"})  # fmt: skip
    to = next(c for c in answer.json()["checks"] if c["name"] == "to")
    assert not to["ok"]  # a state there already, even one it cannot read, is never overwritten


async def test_an_oci_state_moves_through_the_s3_compatible_endpoint(infra, cloud, monkeypatch):
    """OCI runs say `not_yet` until the OCI plan and apply work lands, so its login is stubbed
    the way the S3-compatible API takes it: a Customer Secret Key pair."""

    async def env(_hub, accounts, _folder):
        assert accounts == {"oci1": "oci"}
        return {"AWS_ACCESS_KEY_ID": "ck", "AWS_SECRET_ACCESS_KEY": "cs"}

    monkeypatch.setattr(places, "cloud_env", env)
    target = {"kind": "oci", "namespace": "axns", "bucket": "states", "region": "eu-frankfurt-1"}
    got = await moved(infra, "oci", target)
    assert (got["status"], got["error"]) == ("done", None)
    assert got["to"]["namespace"] == "axns" and got["to"]["key"] == "oci/prod.tfstate"
    [backend] = cloud.held
    assert 'backend "s3"' in backend and 'bucket = "states"' in backend
    assert ('endpoints = { s3 = "https://axns.compat.objectstorage.eu-frankfurt-1.oraclecloud.com" }'
            in backend and "use_path_style = true" in backend)  # fmt: skip
    got = await moved(infra, "oci", {"kind": "omnikrux"})
    assert got["status"] == "done" and got["error"]["code"] == "old_copy_left"  # said, not hidden
    place, state = await held(infra, "oci")
    assert place is None and json.loads(infra.app.state.box.decrypt(state)) == STATE
    async with infra.app.state.sessionmaker() as session:
        assert (await session.get(PlaceMove, got["id"])).status == "done"


async def test_without_the_stub_an_oci_move_says_not_yet(infra, cloud):
    answer = await infra.client.post("/api/infra/environments/oci/place/plan", json={
        "kind": "oci", "namespace": "axns", "bucket": "states", "region": "eu-frankfurt-1"})  # fmt: skip
    to = next(c for c in answer.json()["checks"] if c["name"] == "to")
    assert not to["ok"] and cloud.held == {}


async def test_a_state_bucket_plan_for_google_cloud_and_oci(infra, cloud, monkeypatch):
    from tests.infra.test_code_edit import CHANGE, FakeRun

    runs = infra.app.state.runs

    async def no_env(run, plan, environment, write=False):
        pass

    monkeypatch.setattr(runs, "_run", lambda plan, environment: FakeRun(CHANGE))
    monkeypatch.setattr(runs, "_env", no_env)
    body = {"name": "shop-states", "region": "europe-west1"}
    answer = await infra.client.post("/api/infra/accounts/gcp1/state-bucket/plan", json=body)
    assert answer.status_code == 201, answer.text
    assert answer.json()["place"] == {"kind": "gcs", "bucket": "shop-states"}
    async with infra.app.state.sessionmaker() as session:
        [d] = (await session.get(Environment, answer.json()["environment_id"])).definitions
    assert (d["provider"], d["type"], d["extras"]) == ("gcp", "bucket", {"name": "shop-states"})
    assert d["core"] == {"public": False, "versioning": True, "encryption": True}

    body = {"name": "shop-states", "region": "eu-frankfurt-1"}
    answer = await infra.client.post("/api/infra/accounts/oci1/state-bucket/plan", json=body)
    assert answer.status_code == 422 and answer.json()["detail"]["code"] == "invalid_place"
    answer = await infra.client.post("/api/infra/accounts/oci1/state-bucket/plan",
                                     json=body | {"namespace": "axns"})  # fmt: skip
    assert answer.status_code == 201, answer.text  # Oracle Cloud plans run since L30
    assert answer.json()["place"] == {"kind": "oci", "namespace": "axns", "bucket": "shop-states",
                                      "region": "eu-frankfurt-1"}  # fmt: skip
