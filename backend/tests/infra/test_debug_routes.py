"""Debug routes over fake debug readers: the path check flip, the kept answer when a read fails,
unsupported reads as notes, the canvas grouping."""

from dataclasses import dataclass, field
from datetime import timedelta

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra import net, rules
from omnikrux.infra.debug import MAX_BLOCKS
from omnikrux.infra.models import Resource
from omnikrux.infra.providers.base import (
    Access,
    Block,
    Canvas,
    Check,
    Event,
    Grant,
    Health,
    History,
    Line,
    Unsupported,
)
from tests.infra.conftest import NOW, found


def rid(native_id: str, account="az1") -> str:
    return rules.resource_id(account, native_id)


@dataclass
class FakeDebugger:
    """One cloud's debug reader. Each answer is returned, or raised when it is an exception."""

    web_port: int = 443
    history_answer: object = None
    health_answer: object = field(default_factory=lambda: Unsupported("No checks for this kind."))
    access_answer: object = field(default_factory=lambda: Access([]))
    canvas_answer: object = None
    endpoint_fail: Exception | None = None
    cursors: list = field(default_factory=list)

    @staticmethod
    def _give(answer):
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def endpoint(self, ctx, stored):
        if self.endpoint_fail is not None:
            raise self.endpoint_fail
        if stored.kind == "bucket":
            raise Unsupported("A bucket has no network path.")
        out = net.Rule("all out", net.ALLOW, "all", None, ["0.0.0.0/0"])
        local = [net.Route("10.0.0.0/16", "local", "local")]
        if stored.native_id == "/lb/front":
            sg = net.Layer("security group lb-sg", "/sg/lb", False, [], [out])
            return [net.End("front", "lb", "az1", stored.native_id, "vnet", ["10.0.1.0/24"],
                            {"sg:lb"}, [sg], [sg], local)]  # fmt: skip
        allow = net.Rule("rule 1", net.ALLOW, "tcp", (self.web_port, self.web_port), ["sg:lb"])
        sg = net.Layer("security group web-sg", "/sg/web", False, [allow], [out])
        return [net.End("web", "vm", "az1", stored.native_id, "vnet", ["10.0.2.5/32"], {"sg:web"},
                        [sg], [sg], local, internet=net.DENY, internet_why="No public address.")]  # fmt: skip

    async def history(self, ctx, stored, cursor):
        self.cursors.append(cursor)
        return self._give(self.history_answer)

    async def health(self, ctx, stored):
        return self._give(self.health_answer)

    async def access(self, ctx, stored):
        return self._give(self.access_answer)

    async def canvas(self, ctx, stored):
        return self._give(self.canvas_answer)


@pytest.fixture
async def debug(infra):
    infra.readers["azure"].resources = [
        found("/lb/front", kind="lb"),
        found("/vm/web"),
        found("/bucket/logs", kind="bucket"),
        found("/net/vnet", kind="network", tags={"service": "shop", "env": "prod"}),
        found("/sg/web", kind="other"),
    ]
    await infra.synced()
    fake = FakeDebugger()
    infra.app.state.debuggers = {p: fake for p in ("aws", "azure", "gcp", "oci")}
    return fake


async def post_path(infra, a, b, port=443):
    return await infra.client.post("/api/infra/paths", json={"a": a, "b": b, "port": port})


async def test_lb_reaches_the_vm_then_a_changed_rule_blocks_it(infra, debug):
    got = (await post_path(infra, rid("/lb/front"), rid("/vm/web"))).json()
    assert got["verdict"] == "reachable" and got["error"] is None, got
    assert got["sentence"] == "front can reach web on TCP 443."
    web_hop = got["hops"][-1]
    assert web_hop["text"].startswith("Allowed by rule 1") and web_hop["resource_id"] == rid(
        "/sg/web"
    )
    assert got["a"]["name"] == "front" and got["fetched_at"] == NOW.isoformat()

    debug.web_port = 22
    got = (await post_path(infra, rid("/lb/front"), rid("/vm/web"))).json()
    assert got["verdict"] == "blocked"
    assert "no rule in security group web-sg allows TCP 443" in got["sentence"]
    assert got["hops"][-1]["verdict"] == net.DENY


async def test_a_failed_path_read_shows_the_kept_answer_with_its_age(infra, debug):
    await post_path(infra, rid("/lb/front"), rid("/vm/web"))
    infra.app.state.clock = lambda: NOW + timedelta(hours=2)
    debug.endpoint_fail = CloudError("Grant Network Contributor.", status=403)
    got = (await post_path(infra, rid("/lb/front"), rid("/vm/web"))).json()
    assert got["verdict"] == "reachable" and got["fetched_at"] == NOW.isoformat()
    assert got["error"] == {"code": "no_permission", "message": "Grant Network Contributor."}
    fresh = (await post_path(infra, "internet", rid("/vm/web"))).json()  # nothing kept yet
    assert fresh["verdict"] is None and fresh["error"]["code"] == "no_permission"


async def test_path_refusals_and_the_internet(infra, debug):
    debug.web_port = 22
    got = (await post_path(infra, "internet", rid("/vm/web"))).json()
    assert got["verdict"] == "blocked" and got["a"]["kind"] == "internet"
    same = await post_path(infra, rid("/vm/web"), rid("/vm/web"))
    assert same.status_code == 422 and same.json()["detail"]["code"] == "same_resource"
    bucket = await post_path(infra, rid("/vm/web"), rid("/bucket/logs"))
    assert bucket.status_code == 422 and bucket.json()["detail"]["code"] == "unsupported"
    bad = await post_path(infra, rid("/lb/front"), rid("/vm/web"), port=0)
    assert bad.status_code == 422


async def test_an_end_with_no_address_is_a_refusal(infra, debug):
    async def nothing(ctx, stored):
        return []

    debug.endpoint = nothing
    got = await post_path(infra, rid("/lb/front"), rid("/vm/web"))
    assert got.status_code == 422 and got.json()["detail"]["code"] == "unsupported"
    assert got.json()["detail"]["message"].startswith("OmniKrux found no network address for")


async def test_across_clouds_is_not_sure_and_reads_nothing(infra, debug):
    infra.hub.accounts.append({"id": "aw1", "provider": "aws", "name": "Shop", "scope": "1"})
    infra.readers["aws"].resources = [found("/vm/api")]
    await infra.synced()
    debug.endpoint_fail = AssertionError("never read")
    got = (await post_path(infra, rid("/vm/api", "aw1"), rid("/vm/web"))).json()
    assert (
        got["verdict"] == "unsure" and "AWS" in got["reasons"][0] and "Azure" in got["reasons"][0]
    )


async def test_changes_pages_and_keeps_only_the_first(infra, debug):
    debug.history_answer = History(
        [Event(NOW, "ana", "Stop the VM", "203.0.113.9", {"op": "stop"}, failed=True)],
        "n2",
        "90 days",
    )
    got = (await infra.client.get(f"/api/infra/resources/{rid('/vm/web')}/changes")).json()
    assert got["events"][0]["who"] == "ana" and got["next"] == "n2" and got["window"] == "90 days"
    assert got["events"][0]["raw"] == {"op": "stop"} and got["events"][0]["failed"] is True
    assert got["seen"] == []  # the first sync records no change of its own
    more = await infra.client.get(f"/api/infra/resources/{rid('/vm/web')}/changes?cursor=n2")
    assert debug.cursors == [None, "n2"] and more.json()["fetched_at"] == NOW.isoformat()

    debug.history_answer = CloudError("Grant Reader on subscription s.", status=403)
    kept = (await infra.client.get(f"/api/infra/resources/{rid('/vm/web')}/changes")).json()
    assert kept["events"][0]["who"] == "ana" and kept["error"]["code"] == "no_permission"
    later = await infra.client.get(f"/api/infra/resources/{rid('/vm/web')}/changes?cursor=n2")
    assert later.json()["events"] == [] and later.json()["error"]["message"].startswith("Grant")


async def test_changes_merge_what_omnikrux_saw(infra, debug):
    debug.history_answer = History([], None, "90 days")
    infra.readers["azure"].resources = [found("/vm/web", state="stopped"), found("/lb/front", "lb")]
    await infra.synced()
    got = (await infra.client.get(f"/api/infra/resources/{rid('/vm/web')}/changes")).json()
    assert got["seen"] == [
        {"at": NOW.isoformat(), "text": "OmniKrux saw its state change from running to stopped"}
    ]


async def test_health_unsupported_is_a_note_and_a_timeout_says_so(infra, debug):
    got = (await infra.client.get(f"/api/infra/resources/{rid('/bucket/logs')}/health")).json()
    assert got["note"] == "No checks for this kind." and got["state"] == "running"
    assert got["error"] is None and got["checks"] == []
    debug.health_answer = Health("running", [Check("System status check", "ok", "Passed")])
    got = (await infra.client.get(f"/api/infra/resources/{rid('/vm/web')}/health")).json()
    assert got["checks"] == [{"name": "System status check", "status": "ok", "text": "Passed"}]
    debug.health_answer = ValueError("odd reply")
    got = (await infra.client.get(f"/api/infra/resources/{rid('/vm/web')}/health")).json()
    assert got["error"]["code"] == "unreadable" and got["checks"][0]["status"] == "ok"


async def test_access_reach_and_act(infra, debug):
    debug.access_answer = Access(
        [
            Grant(
                "Role deploy", "can read it", "the bucket policy", "/SG/Web", unsure="aws:SourceIp"
            )
        ],
        notes=["Inline policies aren't read."],
    )
    got = (await infra.client.get(f"/api/infra/resources/{rid('/vm/web')}/access")).json()
    verdict = ("Not reachable from the internet: No public address. The rules below apply to "
               "traffic that can get to it.")  # fmt: skip
    assert got["reach"]["lines"][0] == {"text": verdict, "tone": "info",
                                        "native_id": None, "resource_id": None}  # fmt: skip
    assert any(line["resource_id"] == rid("/sg/web") for line in got["reach"]["lines"])
    act = got["act"]
    assert act["total"] == 1 and act["grants"][0]["unsure"] == "aws:SourceIp"
    assert act["grants"][0]["resource_id"] == rid("/sg/web") and act["notes"]
    bucket = (await infra.client.get(f"/api/infra/resources/{rid('/bucket/logs')}/access")).json()
    assert bucket["reach"]["note"].startswith("OmniKrux can't tell whether it is public")
    assert bucket["reach"]["fetched_at"] == NOW.isoformat() and bucket["act"]["total"] == 1


async def test_canvas_of_a_network_groups_above_the_limit(infra, debug):
    blocks = [Block("/net/vnet", "vnet", "network"), Block("/sn/a", "a", "subnet", "/net/vnet"),
              Block("/sn/b", "b", "subnet", "/net/vnet")]  # fmt: skip
    blocks += [Block(f"/vm/{i}", f"vm{i}", "vm", "/sn/a") for i in range(MAX_BLOCKS)]
    lines = [Line("/vm/1", "/vm/2", "rule"), Line("/vm/1", "/sn/b", "route")]
    debug.canvas_answer = Canvas(blocks, lines)
    got = (
        await infra.client.get("/api/infra/canvas", params={"resource": rid("/net/vnet")})
    ).json()
    assert got["grouped"] is True and "groups resources by subnet" in got["notes"][0]
    assert [b["name"] for b in got["blocks"]] == ["vnet", f"a ({MAX_BLOCKS} resources)", "b"]
    assert got["lines"] == [{"a": "/sn/a", "b": "/sn/b", "kind": "route", "label": ""}]
    assert got["blocks"][0]["resource_id"] == rid("/net/vnet")

    vm = await infra.client.get("/api/infra/canvas", params={"resource": rid("/vm/web")})
    assert vm.status_code == 422 and vm.json()["detail"]["code"] == "unsupported"
    none = await infra.client.get("/api/infra/canvas")
    assert none.status_code == 422 and none.json()["detail"]["code"] == "missing"


async def test_canvas_of_an_environment_draws_its_networks_and_the_rest(infra, debug):
    infra.readers["azure"].resources = [
        found("/net/vnet", kind="network", tags={"service": "shop", "env": "prod"}),
        found("/vm/web", tags={"service": "shop", "env": "prod"}),
        found("/bucket/logs", kind="bucket", tags={"service": "shop", "env": "prod"}),
    ]
    await infra.synced()
    debug.canvas_answer = Canvas(
        [Block("/net/vnet", "vnet", "network"), Block("/vm/web", "web", "vm", "/net/vnet")], []
    )
    got = await infra.client.get("/api/infra/canvas", params={"service": "shop", "env": "prod"})
    body = got.json()
    assert got.status_code == 200, body
    names = {b["name"]: b["parent"] for b in body["blocks"]}
    assert names == {"vnet": None, "web": "/net/vnet", "Not in a drawn network": None,
                     "logs": "loose"}  # fmt: skip
    assert {b["name"]: b["kind"] for b in body["blocks"]}["logs"] == "bucket"
    gone = await infra.client.get("/api/infra/canvas", params={"service": "nope", "env": "prod"})
    assert gone.status_code == 404


@pytest.mark.parametrize("provider,public,said", [
    ("aws", True, "Anyone on the internet can reach it."),
    ("aws", False, "Not public. Only identities under Who can act on it can reach it."),
    ("azure", True, "OmniKrux can't tell whether it is public: nothing read from the cloud says either way. Open the bucket again to retry, or block public access on it to be sure."),
])  # fmt: skip
async def test_a_buckets_reach_comes_from_the_public_fact(infra, debug, provider, public, said):
    async with infra.app.state.sessionmaker() as session:
        row = await session.get(Resource, rid("/bucket/logs"))
        row.facts, row.provider = {"public": public}, provider
        await session.commit()
    got = (await infra.client.get(f"/api/infra/resources/{rid('/bucket/logs')}/access")).json()
    assert got["reach"]["note"] == said and got["reach"]["lines"] == []


async def test_canvas_draws_from_the_last_scan_while_a_sync_runs(infra, debug):
    infra.readers["azure"].resources += [
        found("/net/vnet/subnets/web", kind="subnet"),
        found("/vm/inside", props={"nic": "/net/vnet/subnets/web"}),
        found("/vm/url", props={"network": "https://cloud.example/global/networks/vnet"}),
    ]
    await infra.synced()
    debug.canvas_answer = CloudError("slow")  # the live read is not even tried
    async with infra.app.state.sessionmaker() as session:  # GCP networks are global
        (await session.get(Resource, rid("/net/vnet"))).region = "global"
        await session.commit()
    infra.app.state.syncer.running["az1"] = object()
    try:
        got = (
            await infra.client.get("/api/infra/canvas", params={"resource": rid("/net/vnet")})
        ).json()
    finally:
        infra.app.state.syncer.running.clear()
    parents = {b["id"]: b["parent"] for b in got["blocks"]}
    assert parents == {
        "/net/vnet": None,
        "/net/vnet/subnets/web": "/net/vnet",
        "/vm/inside": "/net/vnet/subnets/web",
        "/vm/url": "/net/vnet",
    }
    assert got["syncing"] is True and got["error"] is None and "sync is running" in got["notes"][0]
