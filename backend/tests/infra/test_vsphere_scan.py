"""The VMware scan end to end: the real reader, the served app, the lent login and a fake
vCenter over HTTPS whose certificate only the account's CA vouches for."""

import json
from contextlib import asynccontextmanager

from omnikrux.infra import rules
from omnikrux.infra.models import Resource
from tests.infra.pve_estate import authority
from tests.infra.vc_estate import PASSWORD, SESSION, lend, obj, serve


@asynccontextmanager
async def vc_app(tmp_path, vc):
    from tests.infra.conftest import served

    async with served(tmp_path / "app", None) as it:
        lend(it.hub, vc)
        await it.synced(seconds=20)
        yield it


async def get(it, path):
    answer = await it.client.get(f"/api/infra/{path}")
    assert answer.status_code == 200, answer.text
    return answer.json()


async def resource(it, native_id):
    return await get(it, f"resources/{rules.resource_id('v1', native_id)}")


async def rows(it, type_):
    return {r["name"]: r for r in (await get(it, f"inventory/{type_}"))["rows"]}


async def test_the_vcenter_is_read_typed_and_judged(tmp_path):
    async with serve(tmp_path) as vc, vc_app(tmp_path, vc) as it:
        vms = await rows(it, "vsphere:vm")
        assert vms["web"]["cells"]["instance_type"] == "2 vCPU, 4 GiB"
        assert vms["web"]["cells"]["private_ip"] == "192.168.1.20"
        assert "shop-net" in await rows(it, "vsphere:portgroup")
        assert "VM Network" in await rows(it, "vsphere:network")
        assert "fast" in await rows(it, "vsphere:datastore")
        assert "web disk 2" in await rows(it, "vsphere:disk")
        assert (await resource(it, "vm/vm-101"))["resource"]["created_at"]
        assert (await get(it, "coverage"))["accounts"][0]["regions"][0]["region"] == "Lab"
        template = (await resource(it, "vm/vm-103"))["resource"]["ownership"]
        assert template["status"] == "cloud_made"
        db = rules.resource_id("v1", "vm/vm-101")
        read = await it.client.get(f"/api/infra/resources/{db}/detail")
        assert read.status_code == 200, read.text
        detail = read.text
        assert "before upgrade" in detail and "resgroup-8" in detail
        assert "VM Network" in detail, detail
        assert '"Created"' not in detail, detail
        web = rules.resource_id("v1", "vm/vm-100")
        assert "shop-net" in (await it.client.get(f"/api/infra/resources/{web}/detail")).text
        findings = (await get(it, "grade/findings"))["items"]
        everything = json.dumps([vms, detail, findings, await get(it, "overview")])
    got = {(f["rule"], f["resource_name"]) for f in findings}
    assert ("vsphere-old-snapshot", "db") in got
    assert ("vsphere-long-off", "old") in got
    assert ("vsphere-long-off", "web") not in got
    assert PASSWORD not in everything and SESSION not in everything
    assert any(p.endswith("/Logout") for p in vc.requests)


async def test_refused_events_are_said_and_never_pass_as_fine(tmp_path):
    async with serve(tmp_path) as vc:
        vc.no_events = True
        async with vc_app(tmp_path, vc) as it:
            findings = (await get(it, "grade/findings"))["items"]
            shown = json.dumps(await get(it, "grade"))
    assert not [f for f in findings if f["rule"] == "vsphere-long-off"]
    assert "events" in shown


async def test_a_vm_vcenter_cannot_read_is_never_passed_as_fine(tmp_path):
    async with serve(tmp_path) as vc:
        # its storage is down: vCenter still names it, and gives none of its configuration
        vc.objects.append(obj("VirtualMachine", "vm-104", "lost", ("Folder", "group-v3")))
        vc.objects.append(obj("ComputeResource", "domain-s1", "alone", ("Folder", "group-h5")))
        vc.objects.append(obj("HostSystem", "host-10", "esx2", ("ComputeResource", "domain-s1")))
        async with vc_app(tmp_path, vc) as it:
            lost = (await resource(it, "vm/vm-104"))["resource"]
            hosts = await rows(it, "vsphere:host")
            grade = await get(it, "grade/findings")
    assert "could not give" in lost["ownership"]["reason"]
    assert hosts["esx2"]["region"] == "Lab"
    assert "lost" not in {f["resource_name"] for f in grade["items"]}


async def test_a_vm_that_stops_being_readable_keeps_its_disks_and_loses_its_grade(tmp_path):
    async with serve(tmp_path) as vc, vc_app(tmp_path, vc) as it:
        assert "old disk 1" in await rows(it, "vsphere:disk")
        db = next(o for o in vc.objects if o["obj"]["value"] == "vm-101")
        db["propSet"] = [p for p in db["propSet"] if p["name"] != "config.hardware"]
        vc.objects = [o for o in vc.objects if o["obj"]["value"] != "vm-102"]
        await it.synced(seconds=20)
        disks = await rows(it, "vsphere:disk")
        async with it.app.state.sessionmaker() as session:
            lost = await session.get(Resource, rules.resource_id("v1", "vm/vm-101"))
    assert "db disk 1" in disks and "old disk 1" not in disks
    # not judged on the last read's values: an empty fact is "not checked" to the grade
    assert lost.facts["snapshot_days"] is None and lost.facts["long_off"] is None


async def test_another_authority_is_a_certificate_error_and_the_password_never_leaves(tmp_path):
    async with serve(tmp_path) as vc:
        vc.ca = authority("Somebody else")[0]
        async with vc_app(tmp_path, vc) as it:
            shown = json.dumps(await get(it, "overview"))
    assert "certificate" in shown.lower()
    assert not vc.requests


async def test_a_user_that_sees_no_datacenter_says_which_role(tmp_path):
    async with serve(tmp_path) as vc:
        vc.objects = []
        async with vc_app(tmp_path, vc) as it:
            shown = json.dumps(await get(it, "overview"))
    assert "Read-only role" in shown


async def test_spend_says_there_is_no_cost_data(tmp_path):
    async with serve(tmp_path) as vc, vc_app(tmp_path, vc) as it:
        shown = json.dumps(await get(it, "spend"))
    assert "No cost data for on-premises" in shown
