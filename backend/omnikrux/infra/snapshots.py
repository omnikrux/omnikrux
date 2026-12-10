"""Final snapshots. A plan notes what each delete leaves (`finals`); the apply records every
snapshot the delete took (an Azure disk gets one from OmniKrux first) and the cleaner removes
each one 7 days later. OmniKrux removes only what it recorded, and only while the snapshot still
carries its tag (`omnikrux-snapshot` = the row id) and its recorded id; anything else is left
alone and the row says why. Every removal is audited first ("no audit, no change"). A Cloud SQL
final backup is Google Cloud's to remove: it is listed, never touched."""

import asyncio
import json
import logging
import uuid
from datetime import datetime, timedelta
from urllib.parse import quote

from sqlalchemy import delete, select

from omnikrux.audit.store import AppAuditEntry, AuditUnavailable, no_audit_message
from omnikrux.cloud.http import CloudError
from omnikrux.infra.engine.tofu import TofuFailed, key_of
from omnikrux.infra.models import Environment, Snapshot, utc
from omnikrux.infra.providers.aws import _call, _keys
from omnikrux.infra.providers.base import Ctx, backoff, parse_time, pick

KEEP = timedelta(days=7)
SHOWN_REMOVED = timedelta(days=30)
TICK_SECONDS = 300
TAG = "omnikrux-snapshot"
ACTOR = "OmniKrux"
AZURE_API = "api-version=2023-04-02"
AZURE_WAIT = (5.0,) * 60  # an Azure snapshot is usually ready in seconds; give up after 5 minutes
OPEN = ("waiting", "removing", "failed")
KEPT = "Kept, remove it in your cloud console."
NO_TAG = "Left alone: it no longer carries the OmniKrux tag, so it may not be the one taken."
OTHER_ID = "Left alone: its id is not the one OmniKrux recorded, so it is another snapshot."
GONE = "Already gone."
NOT_IN_CLOUD = "No longer in the cloud."
NEVER_FOUND = "Left alone: OmniKrux never found it in the cloud, so check your cloud console."
NO_REGION = "Left alone: its region is not known, so OmniKrux cannot check it."
BY_GOOGLE = "Removed by Google Cloud."

log = logging.getLogger(__name__)

# resource type: (snapshot type, kind, the attributes of `before` a row needs)
_TYPES = {
    "aws_db_instance": ("rds", "database", ("arn", "final_snapshot_identifier")),
    "aws_ebs_volume": ("ebs", "disk", ("id", "arn")),
    "google_compute_disk": ("gcp_disk", "disk", ("project", "zone", "disk_id")),
    "google_sql_database_instance": ("cloud_sql", "database", ("project", "region")),
    "azurerm_managed_disk": ("azure_disk", "disk", ("name", "location", "resource_group_name")),
}


def removes_on(moment: datetime) -> str:
    """The day a snapshot taken now is removed, as the plan note says it: "14 Dec"."""
    return removes_day(moment + KEEP)


def removes_day(day: datetime) -> str:
    return f"{day.day} {day:%b}"


def finals(shown: dict) -> list[dict]:
    """Each delete in a plan that leaves a final snapshot (or Cloud SQL backup), with what
    recording and finding it needs. Read from the state's `before`, like the plan note."""
    out = []
    for entry in shown.get("resource_changes") or []:
        change = entry.get("change") or {}
        before = change.get("before") or {}
        known = _TYPES.get(entry.get("type"))
        address = str(entry.get("address") or "")
        if (
            not known
            or entry.get("mode") == "data"
            or "delete" not in (change.get("actions") or [])
        ):
            continue
        if not _takes(entry["type"], before) or key_of(address) is None:
            continue
        kind_of, kind, wanted = known
        out.append(
            {"address": address, "key": key_of(address), "type": kind_of, "kind": kind,
             "id": before.get("id"), **{name: before.get(name) for name in wanted}}
        )  # fmt: skip
        if kind_of == "cloud_sql":
            out[-1]["days"] = pick(before, "settings.0.final_backup_config.0.retention_days")
    return out


def _takes(resource: str, before: dict) -> bool:
    match resource:
        case "aws_db_instance":
            return before.get("skip_final_snapshot") is not True and bool(
                before.get("final_snapshot_identifier")
            )
        case "aws_ebs_volume":
            return before.get("final_snapshot") is True
        case "google_compute_disk":
            return before.get("create_snapshot_before_destroy") is True
        case "google_sql_database_instance":
            return pick(before, "settings.0.final_backup_config.0.enabled") is True
    return True  # an Azure disk: OmniKrux takes it


async def ctx_for(state, session, account_id: str, provider: str) -> Ctx:
    """Snapshots change the cloud, so they use the account's write login when it has one."""
    try:
        login = next(iter(await state.runs.writers({account_id: provider})))
    except TofuFailed as exc:
        raise CloudError(str(exc), code=exc.code) from None
    return state.syncer.ctx({"id": login, "provider": provider, "name": "", "scope": ""})


def new_row(final: dict, environment_id: str, owner: tuple[str, str], now: datetime) -> Snapshot:
    account_id, provider = owner
    return Snapshot(
        id=uuid.uuid4().hex,
        environment_id=environment_id,
        account_id=account_id,
        provider=provider,
        type=final["type"],
        kind=final["kind"],
        source=final["key"],
        ref={},
        tagged=False,
        delete_sent=False,
        status="waiting",
        taken_at=now,
        remove_after=now + KEEP,
    )


# Taken before the apply: an Azure disk


async def take_azure(state, session, final: dict, environment_id: str, owner) -> None:
    """Snapshots an Azure disk before OpenTofu deletes it. Any failure stops the whole apply."""
    row = new_row(final, environment_id, owner, state.clock())
    disk_id = str(final.get("id") or "")
    parts = disk_id.split("/")
    if len(parts) < 3 or not final.get("resource_group_name") or not final.get("name"):
        raise TofuFailed(_no_snapshot("its id is not known"), final["key"], "snapshot_failed")
    row.name = f"{str(final['name'])[:60]}-final-{row.id[:8]}"
    row.region = final.get("location")
    row.native_id = (
        f"/subscriptions/{parts[2]}/resourceGroups/{final['resource_group_name']}"
        f"/providers/Microsoft.Compute/snapshots/{row.name}"
    )
    row.tagged = True
    body = {
        "location": row.region,
        "sku": {"name": "Standard_LRS"},
        "tags": {"managed-by": "omnikrux", TAG: row.id},
        "properties": {"creationData": {"createOption": "Copy", "sourceResourceId": disk_id}},
    }
    try:
        ctx = await ctx_for(state, session, *owner)
        await _azure(ctx, "PUT", row, "create a disk snapshot", json_body=body)
        session.add(row)  # it may exist from here on, so it is recorded and removed in 7 days
        await session.commit()
        for wait in (*AZURE_WAIT, None):
            found = await _azure(ctx, "GET", row, "read a disk snapshot")
            ready = pick(found, "properties.provisioningState")
            if ready == "Succeeded":
                row.ref = {"uid": pick(found, "properties.uniqueId")}
                await session.commit()
                return
            if ready == "Failed" or wait is None:
                raise CloudError("Azure did not finish the snapshot.")
            await state.sleep(wait)
    except CloudError as exc:
        raise TofuFailed(_no_snapshot(str(exc)), final["key"], "snapshot_failed") from None


def _no_snapshot(why: str) -> str:
    return f"The final snapshot could not be taken, so nothing was deleted: {why}"


# Recorded after the apply: what the clouds took on their own


def record(
    plan, state_json: bytes | None, owners: dict, began: datetime, now: datetime
) -> list[Snapshot]:
    """A row for each final whose resource left the state: its delete ran, so the cloud took
    the snapshot. A delete that failed leaves the resource, and records nothing. `began` is when
    the apply started: a snapshot of the same source from before then is not the final one."""
    alive = _ids(state_json)
    rows = []
    for final in plan.finals or []:
        owner = owners.get(final["key"])
        if final["type"] == "azure_disk" or owner is None or final.get("id") in alive:
            continue
        row = new_row(final, plan.environment_id, owner, now)
        row.ref = {"after": began.isoformat()}
        match final["type"]:
            case "rds":
                row.name = row.native_id = final["final_snapshot_identifier"]
                row.region = _arn_region(final.get("arn"))
            case "ebs":
                row.region = _arn_region(final.get("arn"))
                row.ref["volume"] = final.get("id")
            case "gcp_disk":
                row.region = final.get("zone")
                row.ref |= {"project": final.get("project"), "disk": str(final.get("disk_id"))}
            case "cloud_sql":
                row.region = final.get("region")
                row.name = "Final backup"
                days = final.get("days")
                if isinstance(days, int) and days > 0:
                    row.remove_after = now + timedelta(days=days)
        if row.type in ("rds", "ebs") and row.region is None:
            row.status, row.reason = "left", NO_REGION  # never fall back to a default region
        rows.append(row)
    return rows


def _ids(state_json: bytes | None) -> set:
    try:
        state = json.loads(state_json or b"{}")
    except ValueError:
        return set()
    return {
        (instance.get("attributes") or {}).get("id")
        for resource in state.get("resources") or []
        for instance in resource.get("instances") or []
    }


def _arn_region(arn) -> str | None:
    parts = str(arn or "").split(":")
    return parts[3] if len(parts) > 3 and parts[3] else None


# The cleaner


async def loop(state) -> None:
    while True:
        try:
            await tick(state)
        except Exception:
            log.exception("The final snapshot cleanup failed; trying again later")
        await asyncio.sleep(TICK_SECONDS)


async def tick(state) -> None:
    """Finds and tags what was taken, removes what is due, drops rows removed 30 days ago."""
    now = state.clock()
    async with state.sessionmaker() as session:
        await session.execute(
            delete(Snapshot).where(
                Snapshot.status == "removed", Snapshot.removed_at < now - SHOWN_REMOVED
            )
        )
        await session.commit()
        looked = (*OPEN, "kept")  # a kept one is still looked at, so a gone one says so
        rows = (await session.scalars(select(Snapshot).where(Snapshot.status.in_(looked)))).all()
        for row in rows:
            async with state.snapshots_lock:  # Keep waits for the step on this row
                await session.refresh(row)
                if row.status not in looked:
                    continue
                try:
                    await _step(state, session, row, now)
                    await session.commit()
                except Exception:
                    log.exception("Final snapshot %s could not be handled", row.id)
                    await session.rollback()


async def _step(state, session, row: Snapshot, now: datetime) -> None:
    due = utc(row.remove_after) <= now
    if row.type == "cloud_sql":
        if due:
            row.status, row.removed_at, row.reason = "removed", now, BY_GOOGLE
        return
    try:
        ctx = await ctx_for(state, session, row.account_id, row.provider)
    except CloudError as exc:
        if due and row.status != "kept":
            row.status, row.reason = "failed", f"Could not remove it, trying again: {exc}"
        else:
            log.warning("Could not look at final snapshot %s: %s", row.id, exc)
        return
    if row.status == "kept":  # never removed by OmniKrux, whatever the cloud answers
        try:
            await still_there(ctx, row, now)
        except CloudError as exc:
            log.info("Could not look at kept snapshot %s: %s", row.id, exc)
        return
    try:
        if not row.tagged:
            await SETTLE[row.type](ctx, row)
        if not due:
            if row.tagged:
                await still_there(ctx, row, now)
            return
        if row.native_id is None:  # never found: it may still be in the cloud
            row.status, row.reason = "left", NEVER_FOUND
            return
        await _remove(state, session, ctx, row, now)
    except CloudError as exc:
        if due:
            row.status, row.reason = "failed", f"Could not remove it, trying again: {exc}"
        else:
            log.warning("Could not find final snapshot %s yet: %s", row.id, exc)
    except AuditUnavailable as exc:
        row.status = "failed"
        row.reason = f"Not removed yet, trying again: {no_audit_message(exc)}"


async def still_there(ctx, row: Snapshot, now: datetime) -> bool:
    """False, and the row says so, when the snapshot is no longer in the cloud."""
    if row.native_id is None or row.type not in LOOK or await LOOK[row.type](ctx, row):
        return True
    row.status, row.removed_at, row.reason = "removed", now, NOT_IN_CLOUD
    return False


async def _remove(state, session, ctx, row: Snapshot, now: datetime) -> None:
    found = await LOOK[row.type](ctx, row)
    if found is None:
        row.status, row.removed_at = "removed", now
        row.reason = None if row.delete_sent else GONE
        return
    if not row.tagged or found["tag"] != row.id:
        row.status, row.reason = "left", NO_TAG
        return
    if row.ref.get("uid") and found["uid"] != row.ref["uid"]:
        row.status, row.reason = "left", OTHER_ID
        return
    if found["busy"]:
        row.status, row.reason = "removing", None
        return
    environment = await session.get(Environment, row.environment_id)
    details = {
        "type": row.type,
        "cloud": row.provider,
        "snapshot": row.native_id,
        "environment": f"{environment.service}/{environment.name}" if environment else None,
    }
    record = await state.audit.begin_app(
        AppAuditEntry(ACTOR, "infra", "infra_snapshot_remove", "snapshot", row.name, details)
    )
    row.delete_sent = True  # kept even if the app stops right after the delete is sent
    await session.commit()
    try:
        await DROP[row.type](ctx, row)
    except CloudError as exc:
        await state.audit.finish(record, "failed", str(exc))
        raise
    await state.audit.finish(record, "succeeded", None)
    found = await LOOK[row.type](ctx, row)
    if found is None:
        row.status, row.removed_at, row.reason = "removed", now, None
    else:
        row.status, row.reason = "removing", None


# Per cloud: settle (find and tag), look (None when gone), drop (delete)


async def _aws(ctx, row, service, op, action, **params):
    _, keys = await _keys(ctx)
    return await _call(ctx, keys, service, op, row.region, action, **params)


def _tags(listed) -> dict:
    return {tag.get("Key"): tag.get("Value") for tag in listed or []}


async def _rds_look(ctx, row):
    found = await _aws(ctx, row, "rds", "describe_db_snapshots", "read a database snapshot",
                       Filters=[{"Name": "db-snapshot-id", "Values": [row.native_id]}])  # fmt: skip
    listed = found.get("DBSnapshots") or []
    if not listed:
        return None
    snapshot = listed[0]
    tags = await _aws(ctx, row, "rds", "list_tags_for_resource", "read a database snapshot",
                      ResourceName=snapshot["DBSnapshotArn"])  # fmt: skip
    return {
        "arn": snapshot["DBSnapshotArn"],
        "tag": _tags(tags.get("TagList")).get(TAG),
        "uid": None,
        "busy": snapshot.get("Status") == "deleting",
        "taken": snapshot.get("SnapshotCreateTime"),
    }


async def _rds_settle(ctx, row):
    found = await _rds_look(ctx, row)
    if found is None or found["tag"] not in (None, row.id) or not _newest(row, [found], "taken"):
        return
    await _aws(ctx, row, "rds", "add_tags_to_resource", "tag a database snapshot",
               ResourceName=found["arn"], Tags=[{"Key": TAG, "Value": row.id}])  # fmt: skip
    row.tagged = True


async def _rds_drop(ctx, row):
    await _aws(ctx, row, "rds", "delete_db_snapshot", "remove a database snapshot",
               DBSnapshotIdentifier=row.native_id)  # fmt: skip


async def _ebs_list(ctx, row, name, value):
    found = await _aws(ctx, row, "ec2", "describe_snapshots", "read a disk snapshot",
                       OwnerIds=["self"], Filters=[{"Name": name, "Values": [value]}])  # fmt: skip
    return found.get("Snapshots") or []


async def _ebs_look(ctx, row):
    listed = await _ebs_list(ctx, row, "snapshot-id", row.native_id)
    if not listed:
        return None
    return {"tag": _tags(listed[0].get("Tags")).get(TAG), "uid": None, "busy": False}


async def _ebs_settle(ctx, row):
    listed = await _ebs_list(ctx, row, "volume-id", row.ref.get("volume"))
    newest = _newest(
        row, [s for s in listed if _tags(s.get("Tags")).get(TAG) in (None, row.id)], "StartTime"
    )
    if newest is None:
        return
    await _aws(ctx, row, "ec2", "create_tags", "tag a disk snapshot",
               Resources=[newest["SnapshotId"]], Tags=[{"Key": TAG, "Value": row.id}])  # fmt: skip
    row.name = row.native_id = newest["SnapshotId"]
    row.tagged = True


async def _ebs_drop(ctx, row):
    await _aws(ctx, row, "ec2", "delete_snapshot", "remove a disk snapshot",
               SnapshotId=row.native_id)  # fmt: skip


def _newest(row, listed: list[dict], field: str) -> dict | None:
    """The newest snapshot taken since the apply began; an older one is someone else's."""
    after = parse_time(row.ref.get("after"))
    taken = [s for s in listed if (t := parse_time(s.get(field))) and after and t >= after]
    return max(taken, key=lambda s: parse_time(s.get(field)), default=None)


async def _gcp(ctx, method, url, action, **kw):
    token = (await ctx.creds())["token"]
    return await backoff(
        ctx,
        lambda: ctx.http.json(method, url, cloud="Google Cloud", action=action,
                              headers={"Authorization": f"Bearer {token}"}, **kw),
    )  # fmt: skip


def _gcp_snapshots(ctx, row) -> str:
    project = quote(str(row.ref.get("project")), safe="")
    return f"{ctx.endpoints.url('gcp_compute')}/compute/v1/projects/{project}/global/snapshots"


async def _gcp_look(ctx, row):
    try:
        found = await _gcp(ctx, "GET", f"{_gcp_snapshots(ctx, row)}/{quote(row.native_id, safe='')}",
                           "read a disk snapshot")  # fmt: skip
    except CloudError as exc:
        if exc.status == 404:
            return None
        raise
    return {
        "tag": (found.get("labels") or {}).get(TAG),
        "uid": str(found.get("id")),
        "busy": found.get("status") == "DELETING",
    }


async def _gcp_settle(ctx, row):
    wanted = quote(f'sourceDiskId="{row.ref.get("disk")}"', safe="")
    found = await _gcp(ctx, "GET", f"{_gcp_snapshots(ctx, row)}?filter={wanted}",
                       "find a disk snapshot")  # fmt: skip
    mine = [
        s for s in found.get("items") or [] if (s.get("labels") or {}).get(TAG) in (None, row.id)
    ]
    newest = _newest(row, mine, "creationTimestamp")
    if newest is None:
        return
    name = str(newest["name"])
    await _gcp(ctx, "POST", f"{_gcp_snapshots(ctx, row)}/{quote(name, safe='')}/setLabels",
               "tag a disk snapshot",
               json_body={"labels": {**(newest.get("labels") or {}), TAG: row.id},
                          "labelFingerprint": newest.get("labelFingerprint")})  # fmt: skip
    row.name = row.native_id = name
    row.ref = {**row.ref, "uid": str(newest.get("id"))}
    row.tagged = True


async def _gcp_drop(ctx, row):
    await _gcp(ctx, "DELETE", f"{_gcp_snapshots(ctx, row)}/{quote(row.native_id, safe='')}",
               "remove a disk snapshot")  # fmt: skip


async def _azure(ctx, method, row, action, **kw):
    token = (await ctx.creds())["token"]
    url = f"{ctx.endpoints.url('azure_arm')}{quote(row.native_id, safe='/')}?{AZURE_API}"
    send = ctx.http.text if method == "DELETE" else ctx.http.json  # a delete answers no body
    return await backoff(
        ctx,
        lambda: send(method, url, cloud="Azure", action=action,
                     headers={"Authorization": f"Bearer {token}"}, **kw),
    )  # fmt: skip


async def _azure_look(ctx, row):
    try:
        found = await _azure(ctx, "GET", row, "read a disk snapshot")
    except CloudError as exc:
        if exc.status == 404:
            return None
        raise
    return {
        "tag": (found.get("tags") or {}).get(TAG),
        "uid": pick(found, "properties.uniqueId"),
        "busy": pick(found, "properties.provisioningState") == "Deleting",
    }


async def _azure_drop(ctx, row):
    await _azure(ctx, "DELETE", row, "remove a disk snapshot")


LOOK = {"rds": _rds_look, "ebs": _ebs_look, "gcp_disk": _gcp_look, "azure_disk": _azure_look}
DROP = {"rds": _rds_drop, "ebs": _ebs_drop, "gcp_disk": _gcp_drop, "azure_disk": _azure_drop}
SETTLE = {"rds": _rds_settle, "ebs": _ebs_settle, "gcp_disk": _gcp_settle}  # Azure: tagged at birth
