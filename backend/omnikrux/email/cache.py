"""The header cache: what a provider last told us about each folder, nothing else."""

from datetime import UTC, datetime

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from omnikrux.email.models import (
    FolderRow,
    HeaderRow,
    JobRow,
    SignatureRow,
    SyncRow,
)
from omnikrux.email.providers import Changes, Folder, Header


async def write_folders(session: AsyncSession, account_id: str, folders: list[Folder]) -> None:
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
    session: AsyncSession, account_id: str, folder_id: str, headers: list[Header]
) -> None:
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
        row = await session.get(HeaderRow, (account_id, folder_id, header.message_id))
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
                setattr(row, key, value)


async def apply(
    session: AsyncSession, account_id: str, folder_id: str, changes: Changes, now: datetime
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
    await put_headers(session, account_id, folder_id, changes.upserts)
    row = await session.get(SyncRow, (account_id, folder_id))
    if row is None:
        row = SyncRow(account_id=account_id, folder_id=folder_id)
        session.add(row)
    row.cursor, row.last_ok_at = changes.cursor, now


async def forget(session: AsyncSession, account_id: str) -> None:
    for table in (HeaderRow, FolderRow, SyncRow, JobRow, SignatureRow):
        await session.execute(delete(table).where(table.account_id == account_id))
