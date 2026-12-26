"""The header cache: what a provider last told us about each folder, nothing else."""

import time
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, exists, select, union, update
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.email.models import (
    ClaimRow,
    FolderRow,
    HeaderRow,
    InviteAnswerRow,
    InviteFactRow,
    JobRow,
    SenderRow,
    SignatureRow,
    SyncRow,
)
from omnikrux.email.providers import Changes, Folder, Header

UNFLAGGED = ("trash", "junk")  # folders Flagged never lists nor searches
GRACE = 120.0  # seconds a folder made here stays listed while the server has not listed it yet
REMOVED_GRACE = 120.0  # seconds a folder deleted here stays hidden from the server's list
# shortcut: kept in memory, so a restart inside the grace forgets it; upgrade if that ever shows
_made: dict[tuple[str, str], tuple[float, Folder]] = {}


def folder_made(account_id: str, folder: Folder) -> None:
    _removed.pop((account_id, folder.folder_id), None)  # made again: no longer hidden
    _made[account_id, folder.folder_id] = (time.monotonic(), folder)


_removed: dict[tuple[str, str], float] = {}  # folders deleted here: some servers keep listing them


def folder_gone(account_id: str, folder_id: str) -> None:
    _made.pop((account_id, folder_id), None)


def folder_restored(account_id: str, folder_id: str) -> None:
    _removed.pop((account_id, folder_id), None)


def folder_deleted(account_id: str, folder_id: str) -> None:
    folder_gone(account_id, folder_id)
    _removed[account_id, folder_id] = time.monotonic()


async def write_folders(session: AsyncSession, account_id: str, folders: list[Folder]) -> None:
    for (acc, fid), at in list(_removed.items()):
        if time.monotonic() - at > REMOVED_GRACE:
            del _removed[acc, fid]
    # Yahoo lists a deleted folder for 15 to 30 s: it must not come back from that list
    folders = [f for f in folders if (account_id, f.folder_id) not in _removed]
    listed = {f.folder_id for f in folders}
    for (acc, fid), (at, folder) in list(_made.items()):
        if acc != account_id:
            continue
        if time.monotonic() - at > GRACE:
            del _made[acc, fid]
        elif fid not in listed:
            folders = [*folders, folder]
    keep = {f.folder_id for f in folders}
    for row in await session.scalars(select(FolderRow).where(FolderRow.account_id == account_id)):
        if row.folder_id not in keep:
            await session.delete(row)
            await session.execute(
                delete(HeaderRow).where(
                    HeaderRow.account_id == account_id, HeaderRow.folder_id == row.folder_id
                )
            )
            await session.execute(
                delete(SyncRow).where(
                    SyncRow.account_id == account_id, SyncRow.folder_id == row.folder_id
                )
            )
    for folder in folders:
        row = await session.get(FolderRow, (account_id, folder.folder_id))
        if row is None:
            session.add(
                FolderRow(account_id=account_id, folder_id=folder.folder_id, **fields(folder))
            )
        else:
            row.name, row.role, row.parent = folder.name, folder.role, folder.parent


def fields(folder: Folder) -> dict:
    return {"name": folder.name, "role": folder.role, "parent": folder.parent}


async def put_headers(
    session: AsyncSession,
    account_id: str,
    folder_id: str,
    headers: list[Header],
    keep: set[str] = frozenset(),
) -> None:
    """`keep`: messages changed here since the provider was read, whose read and flag state in
    the cache is newer than the header's."""
    known = {}
    for start in range(0, len(headers), 500):  # one select per chunk, not one per header
        ids = [h.message_id for h in headers[start : start + 500]]
        rows = await session.scalars(
            select(HeaderRow).where(
                HeaderRow.account_id == account_id,
                HeaderRow.folder_id == folder_id,
                HeaderRow.message_id.in_(ids),
            )
        )
        known.update({r.message_id: r for r in rows})
    for header in headers:
        values = {
            "thread_id": header.thread_id,
            "from_name": header.from_name,
            "from_addr": header.from_addr,
            "to_count": header.to_count,
            "subject": header.subject,
            "sent_at": header.sent_at.astimezone(UTC),
            "unread": header.unread,
            "flagged": header.flagged,
            "has_attachment": header.has_attachment,
            "invite": header.invite,
            "labels": header.labels,
            "to_name": header.to_name,
        }
        row = known.get(header.message_id)
        if row is None:
            session.add(
                HeaderRow(
                    account_id=account_id,
                    folder_id=folder_id,
                    message_id=header.message_id,
                    **values,
                )
            )
        else:  # back_at stays: a snoozed mail that came back keeps its place on top
            for key, value in values.items():
                if not (header.message_id in keep and key in ("unread", "flagged")):
                    setattr(row, key, value)


async def put_flagged(
    session: AsyncSession,
    account_id: str,
    found: list[Header],
    *,
    complete: bool,
    keep: set[str] = frozenset(),
) -> None:
    """What a flagged search found: every cached copy follows it, in every folder, and a hit not
    cached yet joins the folder it was found in. `complete`: the search was not cut at its
    limit, so a cached flag it did not find is gone. `keep` as in put_headers."""
    hits = {h.message_id for h in found}
    mine = HeaderRow.account_id == account_id
    await session.execute(
        update(HeaderRow).where(mine, HeaderRow.message_id.in_(hits - keep)).values(flagged=True)
    )
    if complete:
        unsearched = select(FolderRow.folder_id).where(
            FolderRow.account_id == account_id, FolderRow.role.in_(UNFLAGGED)
        )
        await session.execute(
            update(HeaderRow)
            .where(
                mine,
                HeaderRow.flagged,
                HeaderRow.message_id.not_in(hits | keep),
                HeaderRow.folder_id.not_in(unsearched),
            )
            .values(flagged=False)
        )
    cached = set(
        await session.scalars(
            select(HeaderRow.message_id).where(mine, HeaderRow.message_id.in_(hits))
        )
    )
    for header in found:
        if header.message_id not in cached and header.folder_id:
            cached.add(header.message_id)
            await put_headers(session, account_id, header.folder_id, [header], keep)


async def apply(
    session: AsyncSession,
    account_id: str,
    folder_id: str,
    changes: Changes,
    now: datetime,
    keep: set[str] = frozenset(),
) -> None:
    if changes.reset:
        await session.execute(
            delete(HeaderRow).where(
                HeaderRow.account_id == account_id, HeaderRow.folder_id == folder_id
            )
        )
    elif changes.removed:
        await session.execute(
            delete(HeaderRow).where(
                HeaderRow.account_id == account_id,
                HeaderRow.folder_id == folder_id,
                HeaderRow.message_id.in_(changes.removed),
            )
        )
    await put_headers(session, account_id, folder_id, changes.upserts, keep)
    row = await session.get(SyncRow, (account_id, folder_id))
    if row is None:
        row = SyncRow(account_id=account_id, folder_id=folder_id)
        session.add(row)
    row.cursor, row.last_ok_at = changes.cursor, now
    if changes.reset or changes.removed:  # facts of mails that are gone stay otherwise
        mine = HeaderRow.account_id == account_id
        for table, key in ((InviteFactRow, "message_id"), (ClaimRow, "thread_id")):
            same = getattr(HeaderRow, key) == getattr(table, key)
            gone = ~exists().where(mine, same)
            if (
                table is ClaimRow
            ):  # typed by a person, and its mail may be archived or on a later page
                gone &= ClaimRow.at < (now - CLAIM_KEEP).astimezone(UTC).replace(tzinfo=None)
            await session.execute(delete(table).where(table.account_id == account_id, gone))


CLAIM_KEEP = timedelta(days=90)  # a claim whose mail is in no synced folder is dropped after this


SENT_MATCH = timedelta(minutes=10)
SENT_EARLY = timedelta(minutes=1)  # the copy's Date is the last draft save, just before the send


async def settle_sent(
    session: AsyncSession, account_id: str, folder_id: str, prefix: str, now: datetime
) -> None:
    """Drops the stand-ins of sent mails once the provider's own copy is in the Sent folder
    (same subject, dated from just before the send on), or after SENT_MATCH when it never shows."""
    mine = (HeaderRow.account_id == account_id, HeaderRow.folder_id == folder_id)
    stand_ins = (
        await session.scalars(
            select(HeaderRow).where(*mine, HeaderRow.message_id.startswith(prefix))
        )
    ).all()
    for row in stand_ins:
        when = row.sent_at.replace(tzinfo=UTC)
        # shortcut: two sends with one subject within SENT_EARLY can settle on the first copy
        arrived = await session.scalar(
            select(HeaderRow.message_id).where(
                *mine,
                ~HeaderRow.message_id.startswith(prefix),
                HeaderRow.subject == row.subject,
                HeaderRow.sent_at >= (when - SENT_EARLY).replace(tzinfo=None),
            )
        )
        if arrived or now - when > SENT_MATCH:
            await session.delete(row)


PER_ACCOUNT = (
    HeaderRow,
    FolderRow,
    SyncRow,
    JobRow,
    SignatureRow,
    InviteAnswerRow,
    InviteFactRow,
    SenderRow,
    ClaimRow,
)


async def account_ids(session: AsyncSession) -> set[str]:
    """Every account this app keeps something for."""
    query = union(*(select(table.account_id) for table in PER_ACCOUNT))
    return set((await session.execute(query)).scalars())


async def forget(session: AsyncSession, account_id: str) -> None:
    for table in PER_ACCOUNT:
        await session.execute(delete(table).where(table.account_id == account_id))
