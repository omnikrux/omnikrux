"""Read-only clusters on the hub: who may turn the switch, who may unlock, for how long, and what
the audit log says. What a locked cluster refuses: `tests/actions/test_lock.py`."""

import asyncio
import time
from datetime import timedelta

import pytest

from omnikrux.clusters.registry import SOURCE_UPLOAD
from omnikrux.hub import unlocks
from omnikrux.security.identity import Grant, Identity
from tests.actions.clusters import deployment
from tests.cloud.test_store import account, add, found
from tests.clusters.test_kubeconfig import kc
from tests.fakekube import kubeconfig_for
from tests.hub.split import split
from tests.hub.test_my_tokens import person
from tests.hub.test_sign_in import make_token
from tests.hub.test_split import call

WHY = {"reason": "Load test at noon"}


@pytest.fixture
def path(hub) -> str:
    """A read-only cluster's address on the hub."""
    registry = hub.app.state.registry
    config = kc([("main", "https://203.0.113.10:6443", None)])
    [info] = hub.run(
        registry.upsert_from_kubeconfig(config, rewrite_loopback=False, source=SOURCE_UPLOAD)
    )
    assert not info.read_only  # off for every cluster until an admin turns it on
    address = f"/api/clusters/{info.id}"
    assert hub.patch(address, json={"read_only": True}).json()["read_only"] is True
    return address


def until(hub) -> str | None:
    return hub.get("/api/clusters").json()[0]["unlocked_until"]


def unlock_records(hub) -> list[tuple[str, str | None]]:
    page = hub.get("/api/audit?action=cluster_unlock").json()["records"]
    return [(r["outcome"], r["message"]) for r in page]


def test_unlock_and_lock_again(hub, path):
    assert until(hub) is None
    answer = hub.post(f"{path}/unlock", json=WHY)
    assert answer.status_code == 204, answer.text
    assert until(hub) is not None
    [open_record] = hub.get("/api/audit?action=cluster_unlock").json()["records"]
    assert open_record["details"]["reason"] == WHY["reason"]
    assert hub.delete(f"{path}/unlock").status_code == 204
    assert until(hub) is None
    assert unlock_records(hub) == [("ended", "Locked again by the person.")]


def test_it_ends_by_itself(hub, path, monkeypatch):
    monkeypatch.setattr(unlocks, "UNLOCK_TIME", timedelta(seconds=0.5))
    hub.post(f"{path}/unlock", json=WHY)
    for _ in range(100):
        if unlock_records(hub) == [("ended", "The time was over.")]:
            break
        time.sleep(0.05)
    assert unlock_records(hub) == [("ended", "The time was over.")]
    assert until(hub) is None


def test_it_ends_at_sign_out(hub, path, monkeypatch):
    monkeypatch.setattr(unlocks, "CHECK_SECONDS", 0.05)
    admin = dict(hub.cookies)
    person(hub, "ada", Grant("operator", "kubernetes"))
    assert hub.post(f"{path}/unlock", json=WHY).status_code == 204
    assert hub.post("/api/hub/signout").status_code < 300
    hub.cookies.clear()
    hub.cookies.update(admin)
    for _ in range(100):
        if unlock_records(hub) == [("ended", "The person signed out.")]:
            break
        time.sleep(0.05)
    assert unlock_records(hub) == [("ended", "The person signed out.")]


def test_turning_the_switch_off_ends_every_unlock(hub, path):
    hub.post(f"{path}/unlock", json=WHY)
    assert hub.patch(path, json={"read_only": False}).json()["read_only"] is False
    assert unlock_records(hub) == [("ended", "The cluster is no longer read only.")]
    assert hub.post(f"{path}/unlock", json=WHY).json()["detail"]["code"] == "not_read_only"
    switched = hub.get("/api/audit?action=cluster_read_only").json()["records"]
    assert [r["details"] for r in switched] == [{"on": False}, {"on": True}]


def test_two_unlocks_at_once_leave_no_record_open(hub, path):
    async def both():
        state, cluster = hub.app.state, path.rsplit("/", 1)[1]
        who = Identity("user", "u1", "Ada", "ada", "sso", credential=("session", "s1"))
        await asyncio.gather(*(state.unlocks.unlock(who, cluster, "main", r) for r in "ab"))
        await state.unlocks.lock(who, cluster)

    hub.run(both())
    assert [outcome for outcome, _ in unlock_records(hub)] == ["ended", "ended"]


def test_a_reason_is_needed(hub, path):
    assert hub.post(f"{path}/unlock", json={"reason": "  "}).status_code == 422
    assert until(hub) is None


def test_an_unlock_gives_no_new_right(hub, path):
    """A viewer can't unlock, an operator can't turn the switch, and one person's unlock is not
    another's."""
    hub.post(f"{path}/unlock", json=WHY)
    person(hub, "vic", Grant("viewer", "kubernetes"))
    assert until(hub) is None
    assert hub.post(f"{path}/unlock", json=WHY).status_code == 403
    person(hub, "ola", Grant("operator", "kubernetes"))
    assert hub.patch(path, json={"read_only": False}).status_code == 403
    assert hub.post(f"{path}/unlock", json=WHY).status_code == 204
    assert until(hub) is not None


def test_a_token_can_never_open_a_locked_cluster(hub, path):
    state = hub.app.state

    async def locked_cloud_cluster() -> str:
        owner = await account(state.cloud.store)
        info = await add(state.registry, owner, found())
        await state.registry.set_read_only(info.id, True)
        return owner.id

    owner = hub.run(locked_cloud_cluster())
    _, secret = make_token(
        hub, *({"role": "admin", "app": app} for app in ("omnikrux", "kubernetes"))
    )
    hub.cookies.clear()
    bearer = {"Authorization": f"Bearer {secret}"}
    for method, address, body in (
        ("POST", f"{path}/unlock", WHY),
        ("PATCH", path, {"read_only": False}),
        ("DELETE", path, None),
        ("DELETE", f"/api/cloud/accounts/{owner}", None),  # its clusters would go with it
    ):
        answer = hub.request(method, address, headers=bearer, json=body)
        assert answer.status_code == 403, (method, answer.text)
        assert answer.json()["detail"]["code"] == "person_only"


async def test_unlock_change_wait_locked_again(tmp_path, fake_api, monkeypatch):
    """Through the hub and the Kubernetes app, as a browser does it."""
    monkeypatch.setattr(unlocks, "UNLOCK_TIME", timedelta(seconds=3))
    fake_api.objects["deployments.apps"][("demo", "web")] = deployment()
    async with split(tmp_path, kubeconfig_for(fake_api), apps=("kubernetes", "monitoring")) as s:
        _, [cluster] = await call("GET", f"{s.public}/api/clusters")
        path = f"{s.public}/api/clusters/{cluster['id']}"
        await call("PATCH", path, json={"read_only": True})
        where = {
            "cluster_id": cluster["id"],
            "kind_key": "deployments.apps",
            "namespace": "demo",
            "name": "web",
        }

        async def plan() -> tuple[int, object]:
            body = {"action": "scale", "target": where, "params": {"replicas": 4}}
            return await call("POST", f"{s.public}/api/actions/plan", json=body)

        async def plan_install() -> int:  # Monitoring asks the hub for itself
            body = {"cluster_id": cluster["id"], "components": ["metrics"]}
            return (await call("POST", f"{s.public}/api/monitoring/install/plan", json=body))[0]

        assert (await plan())[0] == 423
        assert await plan_install() == 423
        assert (await call("POST", f"{path}/unlock", json=WHY))[0] == 204
        status, planned = await plan()
        assert status == 200, planned
        apply = f"{s.public}/api/actions/{planned['plan_id']}/apply"
        status, done = await call("POST", apply, json={"confirm_text": planned["confirm_text"]})
        assert (status, done["outcome"]) == (200, "succeeded")
        assert await plan_install() == 200
        await asyncio.sleep(3.1)
        assert (await plan())[0] == 423

        _, page = await call("GET", f"{s.public}/api/audit")
        seen = [(r["action"], r["outcome"]) for r in page["records"]]
        assert seen[:6] == [
            ("scale", "failed"),
            ("scale", "succeeded"),
            ("cluster_unlock", "ended"),
            ("install", "failed"),
            ("scale", "failed"),
            ("cluster_read_only", "succeeded"),
        ]
