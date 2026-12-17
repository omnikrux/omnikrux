"""X73: the palette search Email shares with the hub: only the person's own mail."""

import re

from omnikrux.email.providers import Endpoints
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds
from tests.signin import as_person

ADDRESS = "ops@northwind.example.com"


async def test_search_finds_my_mail_by_subject_and_nobody_elses(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        graph.add(subject="Quarterly Invoice")
        graph.add(subject="Lunch")
        await client.email.state.sync.sync_account("acc_1")
        got = (await client.get("/internal/hub/search", params={"q": " invoice "})).json()
        assert [i["title"] for i in got["items"]] == ["Quarterly Invoice"] and got["items"][0][
            "group"
        ] == "Mail"
        assert re.fullmatch(r"^#(/|kind=)\S{1,500}$", got["items"][0]["link"])
        nobody = await client.get(
            "/internal/hub/search", params={"q": "invoice"}, headers=as_person("email", None)
        )
        assert nobody.json() == {"items": [], "partial": []}


async def test_search_never_shows_mail_of_an_account_i_may_not_use(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url)) as client,
    ):
        fake_hub.accounts.append(account("acc_1", "microsoft", ADDRESS))
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", ADDRESS)
        graph.add(subject="Quarterly Invoice")
        await client.email.state.sync.sync_account("acc_1")
        fake_hub.reach["acc_1"] = {"u-other"}  # the account is not shared with u-ada

        async def ask(who):
            return await client.get(
                "/internal/hub/search",
                params={"q": "invoice"},
                headers=as_person("email", "viewer", who),
            )

        assert (await ask("u-ada")).json()["items"] == []
        assert [i["title"] for i in (await ask("u-other")).json()["items"]] == ["Quarterly Invoice"]
