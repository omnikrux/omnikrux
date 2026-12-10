"""Final snapshots: recorded by the apply, removed 7 days later, only while tag and id match.
Fake clouds and a stand-in for OpenTofu; nothing real is reached."""

import json
from datetime import timedelta

import pytest

from omnikrux.cloud.http import CloudError
from omnikrux.infra import snapshots
from omnikrux.infra.engine.tofu import TofuFailed
from omnikrux.infra.models import Environment, Plan
from tests.infra.conftest import NOW

AWS_KEYS = {
    "access_key_id": "a",
    "secret_access_key": "b",
    "expires_at": "2099-01-01T00:00:00+00:00",
}
RDS = "orders-db-final"
ARM = "https://management.azure.com"
GCP = "https://compute.googleapis.com/compute/v1/projects/shop/global/snapshots"
LATER = NOW + timedelta(days=7, minutes=1)


class FakeAws:
    """RDS and EBS snapshots by id; `fail[op]` raises once."""

    def __init__(self):
        self.rds: dict[str, dict] = {}
        self.ebs: dict[str, dict] = {}
        self.fail: dict[str, Exception] = {}
        self.calls: list[str] = []

    def __call__(self, service, op, action, region, endpoints, keys, **p):
        self.calls.append(op)
        if op in self.fail:
            raise self.fail.pop(op)
        wanted = (p.get("Filters") or [{}])[0].get("Values", [None])[0]
        match op:
            case "describe_db_snapshots":
                found = self.rds.get(wanted)
                return {"DBSnapshots": [found] if found else []}
            case "list_tags_for_resource":
                return {"TagList": self._rds_arn(p["ResourceName"])["Tags"]}
            case "add_tags_to_resource":
                self._rds_arn(p["ResourceName"])["Tags"] += p["Tags"]
            case "delete_db_snapshot":
                del self.rds[p["DBSnapshotIdentifier"]]
            case "describe_snapshots":
                field = "SnapshotId" if p["Filters"][0]["Name"] == "snapshot-id" else "VolumeId"
                return {"Snapshots": [s for s in self.ebs.values() if s[field] == wanted]}
            case "create_tags":
                self.ebs[p["Resources"][0]]["Tags"] += p["Tags"]
            case "delete_snapshot":
                del self.ebs[p["SnapshotId"]]
        return {}

    def _rds_arn(self, arn):
        return next(s for s in self.rds.values() if s["DBSnapshotArn"] == arn)


class FakeCloud:
    """Google Cloud and Azure snapshots by URL path; `fail[(method, path)]` raises once."""

    def __init__(self):
        self.items: dict[str, dict] = {}
        self.fail: dict[tuple[str, str], Exception] = {}
        self.calls: list[tuple[str, str]] = []

    async def json(self, method, url, *, cloud, action, headers=None, json_body=None, **_):
        return self._do(method, str(url), json_body)

    async def text(self, method, url, *, cloud, action, headers=None, **_):
        self._do(method, str(url), None)
        return ""

    def _do(self, method, url, body):
        path, _, query = url.partition("?")
        self.calls.append((method, path))
        if (method, path) in self.fail:
            raise self.fail.pop((method, path))
        if method == "PUT":
            props = body["properties"] | {"provisioningState": "Succeeded", "uniqueId": "u-1"}
            self.items[path] = body | {"properties": props}
            return self.items[path]
        if method == "GET" and query.startswith("filter="):
            return {"items": [v for k, v in self.items.items() if k.startswith(path + "/")]}
        if method == "POST" and path.endswith("/setLabels"):
            self.items[path.removesuffix("/setLabels")]["labels"] = body["labels"]
            return {}
        if path not in self.items:
            raise CloudError("not found", status=404)
        if method == "DELETE":
            del self.items[path]
            return {}
        return self.items[path]


class FakeRun:
    """OpenTofu's stand-in: `plan` shows `shown`; `apply` leaves `after` as the state."""

    def __init__(self, shown, after, before_apply=None, fail=False):
        self.shown, self.after, self.before_apply, self.fail = shown, after, before_apply, fail
        self.env, self.on_state, self.lock_file, self.applied = {}, None, None, False

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return None

    async def init(self):
        return None

    async def plan(self):
        return self.shown, b"planfile"

    async def apply(self, _planfile):
        if self.before_apply:
            self.before_apply()
        self.applied = True
        await self.on_state(json.dumps(self.after).encode())
        if self.fail:
            raise TofuFailed("The delete failed.")


def deleted(address, resource, before):
    change = {"actions": ["delete"], "before": before, "after": None}
    return {"address": address, "type": resource, "mode": "managed", "change": change}


DB = deleted(
    "aws_db_instance.orders_db",
    "aws_db_instance",
    {"id": "db-1", "arn": "arn:aws:rds:eu-west-1:1:db:orders", "skip_final_snapshot": False,
     "final_snapshot_identifier": RDS},
)  # fmt: skip
DISK = deleted(
    "aws_ebs_volume.data",
    "aws_ebs_volume",
    {"id": "vol-1", "arn": "arn:aws:ec2:eu-west-1:1:volume/vol-1", "final_snapshot": True},
)
AZ_DISK = deleted(
    "azurerm_managed_disk.cache",
    "azurerm_managed_disk",
    {"id": "/subscriptions/sub-1/resourceGroups/rg/providers/Microsoft.Compute/disks/cache",
     "name": "cache", "location": "westeurope", "resource_group_name": "rg"},
)  # fmt: skip


@pytest.fixture
def clouds(infra):
    aws, cloud = FakeAws(), FakeCloud()
    infra.app.state.aws_call = aws
    infra.app.state.http = cloud
    infra.hub.lend["aws1"] = AWS_KEYS
    return aws, cloud


async def run_plan(infra, shown, definitions, after=None, **run):
    """An environment holding `definitions`, planned and applied with nothing left."""
    state = infra.app.state
    alive = [{"type": e["type"], "instances": [{"attributes": e["change"]["before"]}]}
             for e in shown["resource_changes"]]  # fmt: skip
    fake = FakeRun(shown, after or {"resources": []}, **run)
    async with state.sessionmaker() as session:
        session.add(Environment(id="e1", service="shop", name="prod", protected=False,
                                account_ids=[], definitions=[], applied=definitions,
                                state=state.box.encrypt(json.dumps({"resources": alive}).encode()),
                                created_at=NOW))  # fmt: skip
        session.add(Plan(id="p1", environment_id="e1", status="planning", definitions=[], code={},
                         created_at=NOW))  # fmt: skip
        await session.commit()
    runs = state.runs
    runs._run = lambda _plan, _env: fake

    async def no_env(*_, **__):
        return None

    runs._env = no_env
    await runs._plan("p1", "tester")
    await runs._apply("p1")
    async with state.sessionmaker() as session:
        plan = await session.get(Plan, "p1")
    return plan, fake


def aws_defs(*keys):
    kinds = {"orders-db": "database", "data": "disk"}
    return [{"key": k, "type": kinds[k], "account_id": "aws1", "provider": "aws"} for k in keys]


async def rows(infra) -> dict[str, dict]:
    answer = await infra.client.get("/api/infra/environments/e1")
    assert answer.status_code == 200, answer.text
    return {row["source"]: row for row in answer.json()["snapshots"]}


async def tick(infra, at):
    infra.app.state.clock = lambda: at
    await snapshots.tick(infra.app.state)


def took_aws(aws):
    """What AWS does during the deletes: both final snapshots appear."""
    arn = "arn:aws:rds:eu-west-1:1:snapshot:" + RDS
    aws.rds[RDS] = {
        "DBSnapshotArn": arn,
        "Status": "available",
        "Tags": [],
        "SnapshotCreateTime": NOW,
    }
    aws.ebs["snap-1"] = {"SnapshotId": "snap-1", "VolumeId": "vol-1", "StartTime": NOW,
                         "Tags": []}  # fmt: skip
    aws.ebs["snap-0"] = {
        "SnapshotId": "snap-0",
        "VolumeId": "vol-1",
        "StartTime": NOW - timedelta(days=30),
        "Tags": [],
    }  # someone's backup


async def test_aws_deletes_record_two_snapshots_removed_after_7_days(infra, clouds):
    aws, _ = clouds
    shown = {"resource_changes": [DB, DISK]}
    plan, _ = await run_plan(infra, shown, aws_defs("orders-db", "data"),
                             before_apply=lambda: took_aws(aws))  # fmt: skip
    assert plan.status == "applied"
    notes = {c["key"]: c["note"] for c in plan.changes}
    assert notes == {
        "orders-db": f"A final snapshot named {RDS} is taken before the delete and removed on 14 Dec.",
        "data": "A final snapshot of this disk is taken before the delete and removed on 14 Dec.",
    }
    await tick(infra, NOW)  # found and tagged, not due
    listed = await rows(infra)
    assert {k: (r["status"], r["name"], r["remove_after"][:10]) for k, r in listed.items()} == {
        "orders-db": ("waiting", RDS, "2026-12-14"),
        "data": ("waiting", "snap-1", "2026-12-14"),
    }
    assert aws.rds[RDS]["Tags"][0]["Key"] == snapshots.TAG
    assert aws.ebs["snap-0"]["Tags"] == []  # the older backup is not the final one

    await tick(infra, LATER)
    listed = await rows(infra)
    assert {k: (r["status"], r["reason"]) for k, r in listed.items()} == {
        "orders-db": ("removed", None),
        "data": ("removed", None),
    }
    assert RDS not in aws.rds and "snap-1" not in aws.ebs and "snap-0" in aws.ebs
    removed = [a for a in infra.hub.audit if a["action"] == "infra_snapshot_remove"]
    assert sorted((a["details"]["snapshot"], a["outcome"]) for a in removed) == [
        (RDS, "succeeded"),
        ("snap-1", "succeeded"),
    ]
    assert all(a["details"]["environment"] == "shop/prod" for a in removed)
    assert all(set(a["details"]) == {"type", "cloud", "snapshot", "environment"} for a in removed)

    await tick(infra, LATER + snapshots.SHOWN_REMOVED + timedelta(days=1))
    assert await rows(infra) == {}


async def test_a_failed_delete_records_nothing(infra, clouds):
    plan, _ = await run_plan(
        infra,
        {"resource_changes": [DB]},
        aws_defs("orders-db"),
        after={"resources": [{"instances": [{"attributes": {"id": "db-1"}}]}]},
        fail=True,
    )
    assert plan.status == "failed"
    assert await rows(infra) == {}


async def test_untagged_or_other_snapshot_is_left_alone(infra, clouds):
    aws, _ = clouds
    await run_plan(infra, {"resource_changes": [DB, DISK]}, aws_defs("orders-db", "data"),
                   before_apply=lambda: took_aws(aws))  # fmt: skip
    await tick(infra, NOW)
    aws.ebs["snap-1"]["Tags"] = []  # someone took the tag off
    aws.rds[RDS]["Tags"] = [{"Key": snapshots.TAG, "Value": "another-row"}]
    await tick(infra, LATER)
    listed = await rows(infra)
    assert {k: (r["status"], r["reason"]) for k, r in listed.items()} == {
        "orders-db": ("left", snapshots.NO_TAG),
        "data": ("left", snapshots.NO_TAG),
    }
    assert RDS in aws.rds and "snap-1" in aws.ebs
    assert "delete_snapshot" not in aws.calls and "delete_db_snapshot" not in aws.calls
    await tick(infra, LATER + timedelta(days=60))  # never tried again
    assert RDS in aws.rds and "snap-1" in aws.ebs


async def test_gcp_disk_with_another_id_is_left_alone(infra, clouds):
    _, cloud = clouds
    disk = deleted(
        "google_compute_disk.data",
        "google_compute_disk",
        {"id": "projects/shop/zones/z/disks/data", "project": "shop", "zone": "europe-west1-b",
         "disk_id": "77", "create_snapshot_before_destroy": True},
    )  # fmt: skip

    def took():
        cloud.items[f"{GCP}/data-final"] = {"id": "900", "name": "data-final", "labels": {},
                                            "sourceDiskId": "77", "labelFingerprint": "f",
                                            "creationTimestamp": NOW.isoformat()}  # fmt: skip

    defs = [{"key": "data", "type": "disk", "account_id": "g1", "provider": "gcp"}]
    await run_plan(infra, {"resource_changes": [disk]}, defs, before_apply=took)
    await tick(infra, NOW)
    tagged = cloud.items[f"{GCP}/data-final"]
    assert tagged["labels"] == {snapshots.TAG: (await rows(infra))["data"]["id"]}
    cloud.items[f"{GCP}/data-final"] = tagged | {"id": "901"}  # replaced by another snapshot
    await tick(infra, LATER)
    row = (await rows(infra))["data"]
    assert (row["status"], row["reason"]) == ("left", snapshots.OTHER_ID)
    assert ("DELETE", f"{GCP}/data-final") not in cloud.calls


async def test_azure_disk_is_snapshotted_before_the_delete(infra, clouds):
    _, cloud = clouds
    defs = [{"key": "cache", "type": "disk", "account_id": "az1", "provider": "azure"}]
    seen = []
    plan, fake = await run_plan(infra, {"resource_changes": [AZ_DISK]}, defs,
                                before_apply=lambda: seen.extend(cloud.items))  # fmt: skip
    assert plan.status == "applied" and fake.applied
    assert plan.changes[0]["note"] == (
        "A final snapshot of this disk is taken before the delete and removed on 14 Dec."
    )
    row = (await rows(infra))["cache"]
    path = f"{ARM}/subscriptions/sub-1/resourceGroups/rg/providers/Microsoft.Compute/snapshots/"
    assert seen == [path + row["name"]]  # it was there before OpenTofu ran
    made = cloud.items[path + row["name"]]
    assert made["tags"][snapshots.TAG] == row["id"]
    assert (
        made["properties"]["creationData"]["sourceResourceId"] == AZ_DISK["change"]["before"]["id"]
    )
    await tick(infra, LATER)
    assert (await rows(infra))["cache"]["status"] == "removed" and not cloud.items


async def test_a_failing_azure_snapshot_stops_the_delete(infra, clouds):
    _, cloud = clouds

    class Refuse(dict):
        def __contains__(self, key):
            return key[0] == "PUT"

        def pop(self, key, *_):
            return CloudError("Azure refused the request: the login doesn't have permission.")

    cloud.fail = Refuse()
    defs = [{"key": "cache", "type": "disk", "account_id": "az1", "provider": "azure"}]
    plan, fake = await run_plan(infra, {"resource_changes": [AZ_DISK]}, defs)
    assert plan.status == "failed" and not fake.applied
    assert plan.error["code"] == "snapshot_failed" and plan.error["key"] == "cache"
    assert "nothing was deleted" in plan.error["message"]
    assert await rows(infra) == {}


async def test_keep_failed_removal_retry_and_already_gone(infra, clouds):
    aws, _ = clouds
    await run_plan(infra, {"resource_changes": [DB, DISK]}, aws_defs("orders-db", "data"),
                   before_apply=lambda: took_aws(aws))  # fmt: skip
    await tick(infra, NOW)
    listed = await rows(infra)
    kept = await infra.client.post(f"/api/infra/snapshots/{listed['orders-db']['id']}/keep")
    assert kept.status_code == 200, kept.text
    assert (kept.json()["status"], kept.json()["reason"]) == ("kept", snapshots.KEPT)
    assert infra.hub.audit[-1]["action"] == "infra_snapshot_keep"

    aws.fail["delete_snapshot"] = CloudError(
        "AWS refused the request: the login doesn't have permission."
    )
    await tick(infra, LATER)
    listed = await rows(infra)
    assert listed["orders-db"]["status"] == "kept" and RDS in aws.rds
    assert listed["data"]["status"] == "failed"
    assert "permission" in listed["data"]["reason"]
    assert infra.hub.audit[-1]["outcome"] == "failed"

    await tick(infra, LATER + timedelta(minutes=5))  # tried again
    assert (await rows(infra))["data"]["status"] == "removed"
    await tick(infra, LATER + timedelta(days=20))
    assert (await rows(infra))["orders-db"]["status"] == "kept" and RDS in aws.rds

    again = await infra.client.post(f"/api/infra/snapshots/{listed['data']['id']}/keep")
    assert again.status_code == 409 and again.json()["detail"]["code"] == "snapshot_gone"


async def test_already_gone_and_audit_down(infra, clouds):
    aws, _ = clouds
    await run_plan(infra, {"resource_changes": [DB, DISK]}, aws_defs("orders-db", "data"),
                   before_apply=lambda: took_aws(aws))  # fmt: skip
    await tick(infra, NOW)
    del aws.rds[RDS]  # removed by someone in the console
    infra.hub.audit_down = True
    await tick(infra, LATER)
    listed = await rows(infra)
    assert (listed["orders-db"]["status"], listed["orders-db"]["reason"]) == (
        "removed",
        "Already gone.",
    )
    assert listed["data"]["status"] == "failed" and "snap-1" in aws.ebs
    assert "audit" in listed["data"]["reason"].lower()
    infra.hub.audit_down = False
    await tick(infra, LATER)
    assert (await rows(infra))["data"]["status"] == "removed"


async def test_cloud_sql_backup_is_listed_and_left_to_google(infra, clouds):
    _, cloud = clouds
    sql = deleted(
        "google_sql_database_instance.orders",
        "google_sql_database_instance",
        {"id": "orders", "project": "shop", "region": "europe-west1",
         "settings": [{"final_backup_config": [{"enabled": True, "retention_days": 7}]}]},
    )  # fmt: skip
    defs = [{"key": "orders", "type": "database", "account_id": "g1", "provider": "gcp"}]
    plan, _ = await run_plan(infra, {"resource_changes": [sql]}, defs)
    assert plan.changes[0]["note"] == (
        "A final backup of this database is taken before the delete and kept 7 days by Google Cloud."
    )
    row = (await rows(infra))["orders"]
    assert (row["status"], row["name"], row["type"]) == ("waiting", "Final backup", "cloud_sql")
    refused = await infra.client.post(f"/api/infra/snapshots/{row['id']}/keep")
    assert refused.status_code == 409
    await tick(infra, LATER)
    row = (await rows(infra))["orders"]
    assert (row["status"], row["reason"]) == ("removed", snapshots.BY_GOOGLE)
    assert cloud.calls == []


async def test_keep_of_an_unknown_snapshot_is_404(infra):
    answer = await infra.client.post("/api/infra/snapshots/nope/keep")
    assert answer.status_code == 404 and answer.json()["detail"]["code"] == "not_found"


def test_finals_reads_only_deletes_that_leave_a_snapshot():
    skipped = deleted("aws_db_instance.x", "aws_db_instance",
                      {"id": "1", "skip_final_snapshot": True, "final_snapshot_identifier": "f"})  # fmt: skip
    updated = DISK | {"change": DISK["change"] | {"actions": ["update"]}}
    replaced = DISK | {"change": DISK["change"] | {"actions": ["create", "delete"]}}
    found = snapshots.finals({"resource_changes": [skipped, updated, replaced, AZ_DISK]})
    assert [(f["key"], f["type"]) for f in found] == [("data", "ebs"), ("cache", "azure_disk")]


async def test_never_found_old_or_failing_rows_never_remove_anything(infra, clouds):
    aws, _ = clouds

    def old_rds_only():
        took_aws(aws)
        aws.rds[RDS]["SnapshotCreateTime"] = NOW - timedelta(days=30)  # the user's, from before
        del aws.ebs["snap-1"]  # the disk's final snapshot never shows up

    await run_plan(infra, {"resource_changes": [DB, DISK]}, aws_defs("orders-db", "data"),
                   before_apply=old_rds_only)  # fmt: skip
    removed = await infra.client.delete("/api/infra/environments/e1")
    assert removed.status_code == 409 and removed.json()["detail"]["code"] == "has_snapshots"
    assert "14 Dec" in removed.json()["detail"]["message"]

    aws.fail["describe_db_snapshots"] = RuntimeError("a bug in one row")
    await tick(infra, NOW)  # the first row breaks, the next one is still handled
    assert aws.rds[RDS]["Tags"] == []
    await tick(infra, LATER)
    listed = await rows(infra)
    assert {k: (r["status"], r["reason"]) for k, r in listed.items()} == {
        "orders-db": ("left", snapshots.NO_TAG),
        "data": ("left", snapshots.NEVER_FOUND),
    }
    assert RDS in aws.rds and "snap-0" in aws.ebs
    assert "delete_snapshot" not in aws.calls and "delete_db_snapshot" not in aws.calls
    removed = await infra.client.delete("/api/infra/environments/e1")
    assert removed.status_code == 204, removed.text


def test_cloud_sql_final_keeps_its_own_days():
    sql = deleted(
        "google_sql_database_instance.orders",
        "google_sql_database_instance",
        {"id": "orders", "settings": [{"final_backup_config": [{"enabled": True, "retention_days": 30}]}]},
    )  # fmt: skip
    assert snapshots.finals({"resource_changes": [sql]})[0]["days"] == 30


async def test_a_snapshot_gone_from_the_cloud_says_so_and_is_never_kept(infra, clouds):
    aws, _ = clouds
    await run_plan(infra, {"resource_changes": [DB, DISK]}, aws_defs("orders-db", "data"),
                   before_apply=lambda: took_aws(aws))  # fmt: skip
    await tick(infra, NOW)
    listed = await rows(infra)
    kept = await infra.client.post(f"/api/infra/snapshots/{listed['data']['id']}/keep")
    assert kept.status_code == 200
    del aws.rds[RDS], aws.ebs["snap-1"]  # the cloud was reseeded
    refused = await infra.client.post(f"/api/infra/snapshots/{listed['orders-db']['id']}/keep")
    assert refused.status_code == 409
    assert refused.json()["detail"]["message"] == "This snapshot is no longer in the cloud."
    assert (await rows(infra))["orders-db"]["reason"] == snapshots.NOT_IN_CLOUD
    aws.fail["describe_snapshots"] = CloudError("Can't reach AWS.")
    await tick(infra, LATER)  # a kept one the cloud can't be asked about stays kept
    assert (await rows(infra))["data"]["status"] == "kept"
    await tick(infra, LATER)
    listed = await rows(infra)
    assert {k: (r["status"], r["reason"]) for k, r in listed.items()} == {
        "orders-db": ("removed", snapshots.NOT_IN_CLOUD),
        "data": ("removed", snapshots.NOT_IN_CLOUD),
    }
    assert not [a for a in infra.hub.audit if a["action"] == "infra_snapshot_remove"]


async def test_a_waiting_snapshot_gone_before_its_day_says_so(infra, clouds):
    aws, _ = clouds
    await run_plan(infra, {"resource_changes": [DB]}, aws_defs("orders-db"),
                   before_apply=lambda: took_aws(aws))  # fmt: skip
    await tick(infra, NOW)
    del aws.rds[RDS]
    await tick(infra, NOW + timedelta(minutes=5))
    row = (await rows(infra))["orders-db"]
    assert (row["status"], row["reason"]) == ("removed", snapshots.NOT_IN_CLOUD)
