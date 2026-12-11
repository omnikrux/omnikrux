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
    client, _, fakes = cloud_http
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


async def test_fingerprint_tells_one_project_from_another(fake_cloud):  # noqa: F811
    http = CloudHttp()
    adapter = TokenAdapter("hetzner", http, fake_cloud.endpoints())
    try:
        assert await adapter.fingerprint(_account(HETZNER_TOKEN)) == set()
        fake_cloud.hetzner.lists = {"servers": [{"id": 7}], "ssh_keys": [{"id": 7}]}
        assert await adapter.fingerprint(_account(HETZNER_TOKEN)) == {"servers/7", "ssh_keys/7"}
    finally:
        await http.close()


async def test_a_token_from_another_project_never_replaces_and_one_project_connects_once(
    cloud_http,  # noqa: F811
):
    client, _, fakes = cloud_http
    owned = {HETZNER_TOKEN: {"servers/1"}, "o" * 64: {"servers/2"}, "s" * 64: {"servers/1"}}

    async def fingerprint(account):
        return owned[account.secret["token"]]

    fakes["hetzner"].fingerprint = fingerprint
    added = await client.post("/api/cloud/accounts", json=ENTERED)
    keys = f"/api/cloud/accounts/{added.json()['id']}/keys"
    other = await client.put(keys, json=ENTERED | {"token": "o" * 64})
    assert other.status_code == 422, other.text
    assert (await client.put(keys, json=ENTERED | {"token": "s" * 64})).status_code == 200
    twice = await client.post("/api/cloud/accounts", json=ENTERED | {"token": "s" * 64})
    assert twice.status_code == 409 and "already connected" in twice.text, twice.text


async def test_digitalocean_checks_the_token_and_takes_spaces_keys_in_pairs(
    cloud_http,  # noqa: F811
    fake_cloud,  # noqa: F811
):
    from tests.fakecloud import DO_TOKEN

    http = CloudHttp()
    adapter = TokenAdapter("digitalocean", http, fake_cloud.endpoints())
    account = AccountConfig(
        "a", "digitalocean", "entered", "", {"project": "shop"}, {"token": DO_TOKEN}
    )
    try:
        assert (await adapter.verify(account)).scope == "shop"
    finally:
        await http.close()

    client, _, fakes = cloud_http
    entered = {
        "provider": "digitalocean",
        "source": "entered",
        "project": "shop",
        "token": DO_TOKEN,
    }
    half = await client.post(
        "/api/cloud/accounts", json=entered | {"spaces_access_key": "DO00SPACESKEY"}
    )
    assert half.status_code == 422 and DO_TOKEN not in half.text
    pair = {"spaces_access_key": "DO00SPACESKEY", "spaces_secret_key": "s" * 43}
    answer = await client.post("/api/cloud/accounts", json=entered | pair)
    assert answer.status_code == 201, answer.text
    assert DO_TOKEN not in answer.text and "s" * 43 not in answer.text
    secret = fakes["digitalocean"].verify.await_args.args[0].secret
    assert secret == {"token": DO_TOKEN} | pair


async def test_cloudflare_checks_the_token_against_the_account_and_lends_the_account_id(
    fake_cloud,  # noqa: F811
):
    from tests.fakecloud import CF_ACCOUNT, CF_TOKEN

    http = CloudHttp()
    adapter = TokenAdapter("cloudflare", http, fake_cloud.endpoints())
    account = AccountConfig(
        "a", "cloudflare", "entered", "", {"project": CF_ACCOUNT}, {"token": CF_TOKEN}
    )
    try:
        assert (await adapter.verify(account)).scope == CF_ACCOUNT
        assert (await adapter.verify(account)).name == CF_ACCOUNT  # no name typed: the id
        named = AccountConfig(
            "a",
            "cloudflare",
            "entered",
            "",
            {"project": CF_ACCOUNT, "name": "Shop"},
            {"token": CF_TOKEN},
        )
        assert (await adapter.verify(named)).name == "Shop"
        lent = await adapter.lend(account)
        assert lent["token"] == CF_TOKEN and lent["account_id"] == CF_ACCOUNT
        bad = AccountConfig(
            "a", "cloudflare", "entered", "", {"project": CF_ACCOUNT}, {"token": "x" * 40}
        )
        with pytest.raises(Exception) as refused:
            await adapter.verify(bad)
        assert "x" * 40 not in str(refused.value)
    finally:
        await http.close()
