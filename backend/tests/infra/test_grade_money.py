"""A scan tells about new findings once, and puts a monthly amount on the waste it can price."""

from datetime import timedelta

import pytest

from tests.infra.conftest import NOW
from tests.infra.grade_estate import TAGGED, aws, hz
from tests.infra.pricefakes import Lists

AWS = {"id": "aws1", "provider": "aws", "name": "Acme Secret", "scope": "111122223333"}
KEYS = {"kind": "aws_keys", "access_key_id": "AK", "secret_access_key": "s"}


@pytest.fixture
async def cloud(infra):
    infra.hub.accounts = [AWS]
    infra.hub.lend["aws1"] = KEYS
    infra.lists = Lists()
    infra.app.state.aws_call = infra.lists.aws_call
    infra.readers["aws"].coverage = []
    infra.readers["aws"].resources = []
    return infra


def disk(name, size, kind="gp2", state="available", **more):
    found = aws(name, "ec2:volume", {"VolumeType": kind, "Size": size}, state=state, **more)
    found.cells = {"size": size, "volume_type": kind}
    return found


async def scan(infra, *resources, seconds=10) -> None:
    infra.readers["aws"].resources = list(resources)
    await infra.synced("aws1", seconds)


async def found(infra, rule=None, status="open") -> list[dict]:
    answer = (await infra.client.get("/api/infra/grade/findings", params={"status": status})).json()
    return [f for f in answer["items"] if rule in (None, f["rule"])]


async def test_the_first_scan_tells_nothing_a_later_one_tells_once(cloud):
    many = [disk(f"vol-{i}", 10) for i in range(5)]
    await scan(cloud, *many)
    assert cloud.hub.notices == []
    before = len(await found(cloud))
    await scan(cloud, *many, disk("vol-new", 10), disk("vol-newer", 10))
    [notice] = cloud.hub.notices
    new = len(await found(cloud)) - before
    assert notice["title"] == f"Cloud found {new} new problems" and new > 1
    assert notice["link"] == "/#/infra/grade" and "environment" not in notice
    assert "Acme" not in str(notice) and "vol-" not in str(notice)
    await scan(cloud, *many, disk("vol-new", 10), disk("vol-newer", 10))
    await scan(cloud, *many[:2])  # a scan that only closes findings
    assert len(cloud.hub.notices) == 1


async def test_one_problem_a_returned_one_and_a_high_one(cloud):
    a, b = disk("vol-a", 10), disk("vol-b", 10)
    await scan(cloud, a, b)
    await scan(cloud, a)  # b is gone, its finding is deleted with it; a stays
    before = len(await found(cloud))
    await scan(cloud, a, disk("vol-c", 10))
    n = len(await found(cloud)) - before
    assert cloud.hub.notices[-1]["title"] == f"Cloud found {n} new problem{'s' if n > 1 else ''}"
    open_bucket = aws("bucket", "s3:bucket", state="available", facts={"public": True})
    await scan(cloud, a, disk("vol-c", 10), open_bucket)
    assert cloud.hub.notices[-1]["level"] == "warning"
    # fixed, then back: it counts again
    open_bucket.facts = {"public": False}
    await scan(cloud, a, disk("vol-c", 10), open_bucket)
    n = len(cloud.hub.notices)
    open_bucket.facts = {"public": True}
    await scan(cloud, a, disk("vol-c", 10), open_bucket)
    assert len(cloud.hub.notices) == n + 1


async def test_a_dismissed_finding_is_not_new_and_a_silent_hub_never_fails_the_scan(cloud):
    a = disk("vol-a", 10)
    await scan(cloud, a)
    [one] = await found(cloud, "unattached-disk")
    dismissed = await cloud.client.post(
        f"/api/infra/grade/findings/{one['id']}/dismiss", json={"reason": "kept on purpose"}
    )
    assert dismissed.status_code == 200, dismissed.text
    await scan(cloud, a)
    assert cloud.hub.notices == []

    async def down(*args, **kwargs):
        raise RuntimeError("the hub is away")

    cloud.app.state.hub_cloud.notify = down
    await scan(cloud, a, disk("vol-b", 10))
    assert len(await found(cloud, "unattached-disk")) == 1  # the scan and its grade went through


async def test_each_priced_rule_gets_its_amount_and_the_others_none(cloud):
    old = aws("snap", "ec2:snapshot", state="completed", created=NOW - timedelta(days=200))
    in_use = disk("vol-gp2", 100, "gp2", state="in-use")
    await scan(cloud, disk("vol-loose", 100, "gp3"), in_use, old)
    got = {f["rule"]: f for f in await found(cloud) if f["category"] == "cost"}
    assert got["unattached-disk"]["saves_usd"] == pytest.approx(8.0)  # 100 GB of gp3 at 0.08
    assert got["aws-ebs-gp2"]["saves_usd"] == pytest.approx(3.0)  # 0.11 - 0.08 for 100 GB
    assert got["old-snapshot"]["saves_usd"] is None
    answer = (await cloud.client.get("/api/infra/grade/findings")).json()
    assert answer["saving"] == {"usd": 11.0, "unknown": 1}
    other = [f for f in answer["items"] if f["category"] != "cost"]
    assert all(f["saves_usd"] is None for f in other)


async def test_a_changed_size_changes_the_amount_at_the_next_scan(cloud):
    await scan(cloud, disk("vol-loose", 100, "gp3"))
    [f] = await found(cloud, "unattached-disk")
    assert f["saves_usd"] == pytest.approx(8.0)
    await scan(cloud, disk("vol-loose", 200, "gp3"))
    [f] = await found(cloud, "unattached-disk")
    assert f["saves_usd"] == pytest.approx(16.0)


async def test_a_stopped_vm_sums_its_disks_and_one_unknown_disk_makes_it_unknown(cloud):
    box = aws("i-1", "ec2:instance", state="stopped", facts={"disks": 2})
    one, two = disk("vol-a", 100, "gp3", "in-use"), disk("vol-b", 50, "gp3", "in-use")
    one.parent = two.parent = box.native_id
    await scan(cloud, box, one, two)
    [f] = await found(cloud, "stopped-vm-disks")
    assert f["saves_usd"] == pytest.approx(12.0)
    two.cells = {"size": None, "volume_type": "gp3"}
    await scan(cloud, box, one, two)
    [f] = await found(cloud, "stopped-vm-disks")
    assert f["saves_usd"] is None
    assert (await cloud.client.get("/api/infra/grade/findings")).json()["saving"]["unknown"] == 1


@pytest.mark.parametrize("why", ["down", "no_price"])
async def test_no_price_never_fails_the_scan(cloud, why):
    if why == "down":
        cloud.lists.down = True
    await scan(cloud, disk("vol-loose", 100, "io2" if why == "no_price" else "gp3"))
    [f] = await found(cloud, "unattached-disk")
    assert f["saves_usd"] is None


async def test_a_cloud_without_prices_gives_none(infra):
    infra.hub.accounts = [{"id": "hz1", "provider": "hetzner", "name": "Shop", "scope": "Shop"}]
    loose = hz("loose", "hcloud:volume", state="unattached", tags=TAGGED)
    loose.cells = {"size": 10, "volume_type": None}
    infra.readers["hetzner"].resources = [loose]
    infra.readers["hetzner"].coverage = []
    await infra.synced("hz1", 10)
    [f] = await found(infra, "unattached-disk")
    assert f["saves_usd"] is None
