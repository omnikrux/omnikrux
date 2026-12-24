"""The Proxmox scan end to end: the real reader, the served app, the lent token and a fake
server over HTTPS whose certificate only the account's CA vouches for."""

import json
from contextlib import asynccontextmanager

import pytest

from omnikrux.infra import rules
from omnikrux.infra.codegen import imported as m
from omnikrux.infra.providers import proxmox
from tests.infra.pve_estate import SECRET, TOKEN_SECRET, authority, lend, serve


@asynccontextmanager
async def pve_app(tmp_path, pve):
    from tests.infra.conftest import served

    async with served(tmp_path / "app", None) as it:
        lend(it.hub, pve)
        await it.synced(seconds=20)
        yield it


async def get(it, path):
    answer = await it.client.get(f"/api/infra/{path}")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def resource(it, native_id):
    return await get(it, f"resources/{rules.resource_id('p1', native_id)}")


async def rows(it, type_):
    return {r["name"]: r for r in (await get(it, f"inventory/{type_}"))["rows"]}


async def test_the_server_is_read_typed_and_judged(tmp_path):
    async with serve(tmp_path) as pve, pve_app(tmp_path, pve) as it:
        vms = await rows(it, "pve:vm")
        assert vms["web"]["cells"]["instance_type"] == "2 vCPU, 4 GiB"
        assert vms["web"]["cells"]["security_groups"] == "web"
        assert vms["web"]["cells"]["private_ip"] == "192.168.1.20"
        assert (await rows(it, "pve:container"))["cache"]["state"] == "running"
        assert "shop-net" in await rows(it, "pve:vnet")
        assert "vmbr0 on pve1" in await rows(it, "pve:bridge")
        assert "8 GiB" not in json.dumps(await rows(it, "pve:disk"))
        template = (await resource(it, "qemu/9000"))["resource"]["ownership"]
        assert template["status"] == "cloud_made"
        detail = await resource(it, "qemu/100")
        assert "local-lvm:vm-100-disk-0" in json.dumps(detail)
        findings = (await get(it, "grade/findings"))["items"]
        everything = json.dumps([vms, detail, findings, await get(it, "overview")])
    got = {(f["rule"], f["resource_name"]) for f in findings}
    assert ("pve-firewall-off", "web") in got
    assert ("pve-no-backup", "web") in got
    assert ("pve-no-backup", "cache") not in got
    assert TOKEN_SECRET not in everything and SECRET not in everything


async def test_a_refused_read_is_said_and_never_passes_as_empty(tmp_path):
    async with serve(tmp_path) as pve:
        pve.refused |= {"cluster/backup"}
        async with pve_app(tmp_path, pve) as it:
            findings = (await get(it, "grade/findings"))["items"]
            coverage = json.dumps(await get(it, "coverage"))
            grade = json.dumps(await get(it, "grade"))
    assert not [f for f in findings if f["rule"] == "pve-no-backup"]
    assert "refused access while trying to read backup jobs" in coverage
    assert "refused access while trying to read backup jobs" in grade


async def test_another_authority_is_a_certificate_error_and_nothing_is_read(tmp_path):
    async with serve(tmp_path) as pve:
        pve.ca = authority("Somebody else")[0]
        async with pve_app(tmp_path, pve) as it:
            shown = json.dumps(await get(it, "overview"))
    assert "certificate" in shown.lower()
    assert not pve.requests  # the handshake failed: the token never left


async def test_a_token_that_sees_no_nodes_says_which_role(tmp_path):
    async with serve(tmp_path) as pve:
        pve.answers["cluster/resources"] = []
        async with pve_app(tmp_path, pve) as it:
            shown = json.dumps(await get(it, "overview"))
    assert "PVEAuditor" in shown


async def test_spend_says_there_is_no_cost_data(tmp_path):
    async with serve(tmp_path) as pve, pve_app(tmp_path, pve) as it:
        shown = json.dumps(await get(it, "spend"))
    assert "No cost data for on-premises" in shown


def test_a_cloud_init_login_is_left_as_it_is():
    account = m.Item("user_account", [], [])
    piece = m.Piece("r", "pve:vm", "proxmox_virtual_environment_vm", "web", "pve1/100", "pve1")
    piece.generated = [m.Item("initialization", [], [account])]
    m.fix(piece)
    assert piece.ignore == ["initialization[0].user_account"]
    assert piece.reasons


async def test_a_node_that_is_off_keeps_what_it_held(tmp_path):
    async with serve(tmp_path) as pve, pve_app(tmp_path, pve) as it:
        node = next(r for r in pve.answers["cluster/resources"] if r["type"] == "node")
        node["status"] = "offline"
        pve.requests.clear()
        await it.synced(seconds=20)
        disks, bridges = await rows(it, "pve:disk"), await rows(it, "pve:bridge")
        gaps = json.dumps(await get(it, "coverage"))
        web = (await rows(it, "pve:vm"))["web"]
        detail = await resource(it, "qemu/100")
        by_ip = await get(it, "search?q=192.168.1.20")
        asked = [path for _, path in pve.requests if path.startswith("nodes/")]
    assert "web scsi0" in disks and "vmbr0 on pve1" in bridges
    assert not asked and "Node pve1 is off" in gaps
    assert web["cells"]["private_ip"] == "192.168.1.20" and web["cells"]["security_groups"] == "web"
    assert "local-lvm:vm-100-disk-0" in json.dumps(detail)
    assert "web" in [r["name"] for g in by_ip["groups"] for r in g["resources"]]


async def test_a_node_that_stops_answering_fails_only_its_reads(tmp_path):
    async with serve(tmp_path) as pve, pve_app(tmp_path, pve) as it:
        pve.silent = {p for p in pve.answers if p.startswith("nodes/pve1/")}
        await it.synced(seconds=20)
        disks, bridges = await rows(it, "pve:disk"), await rows(it, "pve:bridge")
    assert "web scsi0" in disks and "vmbr0 on pve1" in bridges


async def test_a_removed_guest_takes_its_disks_even_when_another_cannot_be_read(tmp_path):
    async with serve(tmp_path) as pve, pve_app(tmp_path, pve) as it:
        pve.refused.add("nodes/pve1/lxc/101/config")
        listed = pve.answers["cluster/resources"]
        listed[:] = [r for r in listed if r.get("vmid") != 100]
        await it.synced(seconds=20)
        disks = await rows(it, "pve:disk")
    assert "web scsi0" not in disks and "cache rootfs" in disks


async def test_a_refused_cluster_read_keeps_what_was_there(tmp_path):
    async with serve(tmp_path) as pve, pve_app(tmp_path, pve) as it:
        types = ("pve:cluster_firewall", "pve:security_group", "pve:backup_job", "pve:vnet",
                 "pve:subnet")  # fmt: skip
        before = {t: set(await rows(it, t)) for t in types}
        assert all(before.values()), before
        pve.refused |= {"cluster/firewall/rules", "cluster/firewall/groups", "cluster/backup",
                        "cluster/sdn/vnets"}  # fmt: skip
        await it.synced(seconds=20)
        assert {t: set(await rows(it, t)) for t in types} == before
        assert "disappeared" not in json.dumps((await get(it, "overview"))["changes"])


async def test_a_firewall_that_accepts_by_default_opens_every_port_no_rule_closes(tmp_path):
    drop = {"type": "in", "action": "DROP", "enable": 1, "proto": "tcp", "dport": "ms-wbt-server"}
    async with serve(tmp_path) as pve:
        base = next(p for p in pve.answers if p.endswith("/lxc/101/config"))[: -len("/config")]
        pve.answers[f"{base}/config"]["net0"] += ",firewall=1"
        pve.answers[f"{base}/firewall/options"] = {"enable": 1, "policy_in": "ACCEPT"}
        async with pve_app(tmp_path, pve) as it:
            bare = (await rows(it, "pve:vm_firewall"))["cache firewall"]
            assert bare["cells"]["open_to_internet"] == "22, 3389, 3306, 5432, 1433, 27017"
            pve.answers[f"{base}/firewall/rules"] = [{"pos": 0} | drop]
            await it.synced(seconds=20)
            closed = (await rows(it, "pve:vm_firewall"))["cache firewall"]
    assert closed["cells"]["open_to_internet"] == "22, 3306, 5432, 1433, 27017"


@pytest.mark.parametrize(
    ("name", "port"), [("ssh", 22), ("ms-wbt-server", 3389), ("postgresql", 5432)]
)
def test_a_port_written_as_a_name_is_read(name, port):
    rule = {"type": "in", "action": "ACCEPT", "enable": 1, "proto": "tcp", "dport": name}
    assert proxmox.open_ports([rule]) == [port]


@pytest.mark.parametrize(
    ("before", "extra"),
    [
        ([], {"source": "0.0.0.0/0"}),
        ([{"type": "group", "action": "web", "enable": 1}], {}),
    ],
)
def test_a_drop_that_may_not_close_everything_leaves_the_port_open(before, extra):
    drop = {"type": "in", "action": "DROP", "enable": 1, "proto": "tcp", "dport": "22"}
    assert 22 in proxmox.open_ports([*before, drop | extra], "ACCEPT")


def test_tcp_written_as_a_number_is_read():
    rule = {"type": "in", "action": "ACCEPT", "enable": 1, "proto": "6", "dport": "22"}
    assert proxmox.open_ports([rule]) == [22]
