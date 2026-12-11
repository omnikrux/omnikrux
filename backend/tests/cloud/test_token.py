"""The API token login (Hetzner): verified against the fake cloud, never echoed."""

import pytest

from omnikrux.cloud.http import CloudError, CloudHttp
from omnikrux.cloud.token import TokenAdapter
from omnikrux.cloud.types import AccountConfig
from tests.cloud.test_api import cloud_http  # noqa: F401  (fixture)
from tests.fakecloud import HETZNER_TOKEN, fake_cloud  # noqa: F401  (fixture)

ENTERED = {"provider": "hetzner", "source": "entered", "project": "shop", "token": HETZNER_TOKEN}


def _account(token: str) -> AccountConfig:
    return AccountConfig("a", "hetzner", "entered", "", {"project": "shop"}, {"token": token})


async def test_token_checks_lends_and_stays_out_of_errors(fake_cloud):  # noqa: F811
    http = CloudHttp()
    adapter = TokenAdapter("hetzner", http, fake_cloud.endpoints())
    try:
        identity = await adapter.verify(_account(HETZNER_TOKEN))
        assert (identity.scope, identity.name) == ("shop", "shop")
        assert (await adapter.discover(_account(HETZNER_TOKEN))).clusters == []
        assert await adapter.lend(_account(HETZNER_TOKEN)) == {"token": HETZNER_TOKEN}
        with pytest.raises(CloudError) as refused:
            await adapter.verify(_account("sentinel-wrong-hetzner-token"))
        assert refused.value.status == 401
        assert "sentinel" not in refused.value.message
    finally:
        await http.close()


async def test_connect_stores_the_token_encrypted_and_never_answers_it(cloud_http):  # noqa: F811
    client, state, fakes = cloud_http
    answer = await client.post("/api/cloud/accounts", json=ENTERED)
    assert answer.status_code == 201, answer.text
    assert answer.json()["kube_provider"] == "hetzner"
    assert HETZNER_TOKEN not in answer.text
    assert fakes["hetzner"].verify.await_args.args[0].secret == {"token": HETZNER_TOKEN}
    logins = (await client.get("/api/cloud/logins")).json()
    assert "hetzner" not in [login["provider"] for login in logins]


@pytest.mark.parametrize(
    "change", [{"source": "cli"}, {"token": "has a space in it, sentinel"}, {"project": ""}]
)
async def test_bad_token_input_is_refused_without_echo(cloud_http, change):  # noqa: F811
    client, _, fakes = cloud_http
    answer = await client.post("/api/cloud/accounts", json=ENTERED | change)
    assert answer.status_code == 422
    assert HETZNER_TOKEN not in answer.text and "sentinel" not in answer.text
    fakes["hetzner"].verify.assert_not_awaited()
