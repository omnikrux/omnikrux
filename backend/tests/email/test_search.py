from omnikrux.email.providers import Endpoints, Query
from omnikrux.email.search import parse_query
from tests.email.fakegraph import FakeGraph
from tests.email.fakehub import account, oauth_creds


def test_parse_query():
    text = 'renewal from:billing@vaultline.example.org has:attachment subject:"Q-48213 quote"'
    assert parse_query(text) == Query(
        text="renewal",
        from_="billing@vaultline.example.org",
        subject="Q-48213 quote",
        has_attachment=True,
    )


async def test_search_reports_failing_account(start_email, fake_hub):
    async with (
        FakeGraph().serving() as graph,
        start_email(endpoints=Endpoints(graph=graph.url, gmail="http://127.0.0.1:1")) as client,
    ):
        fake_hub.accounts += [
            account("acc_1", "microsoft", "ops@northwind.example.com"),
            account("acc_2", "google", "ana@example.com"),
        ]
        fake_hub.credentials["acc_1"] = oauth_creds("microsoft", "ops@northwind.example.com")
        fake_hub.credentials["acc_2"] = oauth_creds("google", "ana@example.com")
        graph.add(subject="Renewal notice")
        answer = (await client.get("/api/email/search", params={"q": "renewal"})).json()
        assert len(answer["conversations"]) == 1
        assert answer["conversations"][0]["account_id"] == "acc_1"
        assert [p["account_id"] for p in answer["problems"]] == ["acc_2"]
        assert answer["problems"][0]["code"] == "provider_unreachable"
        assert (await client.get("/api/email/search", params={"q": ""})).json()[
            "conversations"
        ] == []
