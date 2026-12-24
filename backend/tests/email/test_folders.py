import pytest

from omnikrux.email.providers import Endpoints
from tests.email.fakegmail import FakeGmail
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds, password_creds
from tests.email.fakeimap import Box, FakeImap, mail

ADDRESS = "ops@northwind.example.com"
URL = "/api/email/folders"


async def imap_account(client, fake_hub, imap) -> None:
    fake_hub.accounts.append(account("acc_i", "imap", ADDRESS))
    fake_hub.credentials["acc_i"] = {**password_creds(), **imap.creds()}
    await client.email.state.sync.sync_account("acc_i")


async def names(client) -> dict:
    accounts = (await client.get("/api/email/accounts")).json()["accounts"]
    return {f["folder_id"]: f for a in accounts for f in a["folders"]}


async def test_create_rename_delete_moves_mail_to_trash_first(start_email, fake_hub):
    async with FakeImap().serving() as imap, start_email() as client:
        imap.boxes["Trash"] = Box(attrs=(r"\Trash",))
        await imap_account(client, fake_hub, imap)
        made = await client.post(
            URL, json={"account_id": "acc_i", "name": " OmniKrux test folder "}
        )
        assert made.status_code == 201 and "OmniKrux test folder" in imap.boxes
        assert "OmniKrux test folder" in await names(client)
        imap.add("OmniKrux test folder", mail("Keep me"))
        renamed = await client.patch(
            f"{URL}/acc_i/OmniKrux test folder", json={"account_id": "acc_i", "name": "Renamed"}
        )
        assert renamed.json()["folder_id"] == "Renamed" and "Renamed" in imap.boxes
        assert "OmniKrux test folder" not in await names(client)
        gone = await client.delete(f"{URL}/acc_i/Renamed")
        assert gone.status_code == 200 and "Renamed" not in imap.boxes
        assert [m[0] for m in imap.boxes["Trash"].msgs.values()] and b"Keep me" in next(
            iter(imap.boxes["Trash"].msgs.values())
        )[0]
        assert [a["action"] for a in fake_hub.audits] == [
            "mail_folder_add",
            "mail_folder_change",
            "mail_folder_remove",
        ]


async def test_a_new_folder_the_server_has_not_listed_yet_is_kept(start_email, fake_hub):
    """Yahoo lists a new folder late: the next sync must not drop it from the list."""
    async with FakeImap().serving() as imap, start_email() as client:
        await imap_account(client, fake_hub, imap)
        await client.post(URL, json={"account_id": "acc_i", "name": "OmniKrux test late"})
        del imap.boxes["OmniKrux test late"]  # the server does not list it (yet)
        await client.email.state.sync.sync_account("acc_i")
        assert "OmniKrux test late" in await names(client)


async def test_failed_move_keeps_the_folder_and_the_mail(start_email, fake_hub):
    async with FakeImap().serving() as imap, start_email() as client:
        imap.boxes["Trash"] = Box(attrs=(r"\Trash",))
        imap.boxes["Projects"] = Box()
        imap.add("Projects", mail("Plans"))
        await imap_account(client, fake_hub, imap)
        imap.caps -= {"MOVE", "UIDPLUS"}  # the server cannot move safely
        failed = await client.delete(f"{URL}/acc_i/Projects")
        assert failed.status_code == 502
        assert "Projects" in imap.boxes and len(imap.boxes["Projects"].msgs) == 1
        assert fake_hub.audit_finishes[-1][1]["outcome"] == "failed"


@pytest.mark.parametrize("name", ["", "   ", "a/b", "x" * 101])
async def test_bad_names_are_refused(start_email, fake_hub, name):
    async with FakeImap().serving() as imap, start_email() as client:
        await imap_account(client, fake_hub, imap)
        answer = await client.post(URL, json={"account_id": "acc_i", "name": name})
        assert answer.status_code == 422 and answer.json()["detail"]["code"] == "bad_folder_name"


async def test_duplicates_and_system_folders_are_refused(start_email, fake_hub):
    async with FakeImap().serving() as imap, start_email() as client:
        imap.boxes["Projects"] = Box()
        await imap_account(client, fake_hub, imap)
        dup = await client.post(URL, json={"account_id": "acc_i", "name": "projects"})
        assert dup.status_code == 409 and dup.json()["detail"]["code"] == "folder_exists"
        for verb, kw in (
            ("patch", {"json": {"account_id": "acc_i", "name": "Mine"}}),
            ("delete", {}),
        ):
            answer = await getattr(client, verb)(f"{URL}/acc_i/Sent", **kw)
            assert answer.status_code == 409 and answer.json()["detail"]["code"] == "system_folder"
        assert "Sent" in imap.boxes


async def test_graph_folder_round_trip(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        await client.email.state.sync.sync_account("acc_1")
        made = await client.post(URL, json={"account_id": "acc_1", "name": "Plans"})
        fid = made.json()["folder_id"]
        assert (await names(client))[fid]["name"] == "Plans"
        await client.patch(f"{URL}/acc_1/{fid}", json={"account_id": "acc_1", "name": "Plans 2"})
        assert (await names(client))[fid]["name"] == "Plans 2"
        assert (await client.delete(f"{URL}/acc_1/{fid}")).status_code == 200
        assert fid not in await names(client)


async def test_gmail_label_round_trip(start_email, fake_hub):
    async with (
        FakeGmail().serving() as gmail,
        start_email(endpoints=Endpoints(gmail=gmail.url)) as client,
    ):
        fake_hub.accounts.append(account("acc_g", "google", ADDRESS))
        fake_hub.credentials["acc_g"] = oauth_creds("google", ADDRESS)
        await client.email.state.sync.sync_account("acc_g")
        made = (await client.post(URL, json={"account_id": "acc_g", "name": "Plans"})).json()
        assert gmail.labels[made["folder_id"]]["name"] == "Plans"
        await client.patch(
            f"{URL}/acc_g/{made['folder_id']}", json={"account_id": "acc_g", "name": "Plans 2"}
        )
        assert gmail.labels[made["folder_id"]]["name"] == "Plans 2"
        assert (await client.delete(f"{URL}/acc_g/{made['folder_id']}")).status_code == 200
        assert made["folder_id"] not in gmail.labels


def test_nested_folders_are_refused():
    from types import SimpleNamespace as Row

    from fastapi import HTTPException

    from omnikrux.email.router import own_folder

    rows = [
        Row(folder_id="A", role="other", parent=None),
        Row(folder_id="A/B", role="other", parent="A"),
    ]
    for fid in ("A", "A/B"):
        with pytest.raises(HTTPException) as caught:
            own_folder(rows, fid)
        assert caught.value.status_code == 409


async def test_a_deleted_folder_the_server_still_lists_stays_gone(start_email, fake_hub):
    """Yahoo keeps listing a deleted folder for 15 to 30 s: the sync must not bring it back."""
    async with FakeImap().serving() as imap, start_email() as client:
        imap.boxes["Trash"] = Box(attrs=(r"\Trash",))
        await imap_account(client, fake_hub, imap)
        await client.post(URL, json={"account_id": "acc_i", "name": "OmniKrux test stale"})
        assert (await client.delete(f"{URL}/acc_i/OmniKrux test stale")).status_code == 200
        imap.boxes["OmniKrux test stale"] = Box()  # the server lists it again
        await client.email.state.sync.sync_account("acc_i")
        assert "OmniKrux test stale" not in await names(client)


async def test_a_deleted_folder_comes_back_after_the_grace_and_can_be_made_again(
    start_email, fake_hub, monkeypatch
):
    from omnikrux.email import cache

    async with FakeImap().serving() as imap, start_email() as client:
        imap.boxes["Trash"] = Box(attrs=(r"\Trash",))
        await imap_account(client, fake_hub, imap)
        await client.post(URL, json={"account_id": "acc_i", "name": "OmniKrux test again"})
        await client.delete(f"{URL}/acc_i/OmniKrux test again")
        # made again inside the grace: it shows at once
        made = await client.post(URL, json={"account_id": "acc_i", "name": "OmniKrux test again"})
        assert made.status_code == 201
        await client.email.state.sync.sync_account("acc_i")
        assert "OmniKrux test again" in await names(client)
        # deleted, and the server still lists it: gone until the grace has passed
        await client.delete(f"{URL}/acc_i/OmniKrux test again")
        imap.boxes["OmniKrux test again"] = Box()
        await client.email.state.sync.sync_account("acc_i")
        assert "OmniKrux test again" not in await names(client)
        monkeypatch.setattr(cache, "REMOVED_GRACE", -1.0)
        await client.email.state.sync.sync_account("acc_i")
        assert "OmniKrux test again" in await names(client)


async def test_a_mail_in_a_folder_with_a_comma_in_its_name_opens(start_email, fake_hub):
    async with FakeImap().serving() as imap, start_email() as client:
        imap.boxes["Invoices, 2026"] = Box()
        await imap_account(client, fake_hub, imap)
        uids = [imap.add("Invoices, 2026", mail("Invoice")) for _ in range(2)]  # not synced yet
        ids = [f"Invoices, 2026|{uid}" for uid in uids]
        got = await client.get("/api/email/threads/acc_i/t", params={"ids": ids})
        assert got.status_code == 200, got.text
        assert [m["message_id"] for m in got.json()["messages"]] == ids
