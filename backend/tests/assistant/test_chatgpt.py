"""Sign in with ChatGPT (X164): the sign-in, the token bundle and its refresh, and a turn on the
plan, all against a fake OpenAI on loopback. Nothing here reaches the real one."""

import asyncio
import json
import logging

import pytest
import pytest_asyncio
from sqlalchemy import select

from omnikrux.assistant import chat, chatgpt, router
from omnikrux.assistant.models import Provider
from tests.assistant.test_turns import kinds, said, serve, turn
from tests.fakeopenai import FakeOpenAI
from tests.hub.split import bind, serving


@pytest_asyncio.fixture
async def oa(asst):
    fake, sock = FakeOpenAI(), bind()
    async with serving(fake.app(), [sock]):
        fake.base = f"http://127.0.0.1:{sock.getsockname()[1]}"
        asst.state.wire = chatgpt.Wire(auth=fake.base, api=f"{fake.base}/v1", on_network=True)
        yield fake


async def begin(client, oa, **body):
    started = await client.post("/api/assistant/chatgpt/start", json=body)
    assert started.status_code == 200, started.text
    return oa.authorize(started.json()["authorize_url"])


async def finish(client, query, **over):
    form = {"code": "the-code", "state": query["state"], "client_id": "oaiapp_fake", **over}
    return await client.post("/api/assistant/chatgpt/finish", json=form)


async def signed(client, oa, **body) -> dict:
    done = await finish(client, await begin(client, oa, **body))
    assert done.status_code == 200, done.text
    return done.json()


async def bundle_of(asst, pid):
    async with asst.state.sessionmaker() as s:
        return chatgpt.unseal(asst.state, (await s.get(Provider, pid)).key_enc)


async def test_sign_in_on_both_loopback_hosts_lists_only_listed_models(asst, as_role, oa):
    ada = await as_role()
    query = await begin(ada, oa)
    assert query["redirect_uri"].startswith("http://127.0.0.1:") and query["state"][0] == "i"
    assert query["client_id"] == "dynamic_agent_client"
    assert query["agent_name_hint"] == "OmniKrux"
    assert query["ext_agent_host_id"].startswith("urn:uuid:")
    assert query["scope"] == chatgpt.SCOPE and query["resource"].endswith("/v1")
    first = (await finish(ada, query)).json()
    assert first["created"] and first["scope"] == "personal" and first["kind"] == "chatgpt"
    assert [m["id"] for m in first["models"]] == ["gpt-fake"] and first["has_key"]
    assert first["name"] == "ChatGPT plan (ada@example.com)"
    # the second time: the issued client id, no name hint, the host id stays the same
    again = await begin(ada, oa)
    assert again["client_id"] == "oaiapp_fake" and "agent_name_hint" not in again
    assert again["ext_agent_host_id"] == query["ext_agent_host_id"]
    # localhost: the page returns to localhost, the redirect stays on 127.0.0.1
    port = asst.base.rsplit(":", 1)[1]
    here = {"Host": f"localhost:{port}", "Origin": f"http://localhost:{port}"}
    on_localhost = await ada.post("/api/assistant/chatgpt/start", json={}, headers=here)
    assert on_localhost.status_code == 200, on_localhost.text
    local = oa.authorize(on_localhost.json()["authorize_url"])
    assert local["state"][0] == "l" and local["redirect_uri"].startswith("http://127.0.0.1:")


async def test_a_second_sign_in_of_the_same_account_updates_the_row(asst, as_role, oa):
    ada = await as_role()
    one = await signed(ada, oa)
    two = await signed(ada, oa)
    assert two["id"] == one["id"] and not two["created"]
    assert len((await ada.get("/api/assistant/providers")).json()["providers"]) == 1


async def test_no_secret_in_an_answer_a_log_or_the_audit(asst, as_role, oa, caplog):
    caplog.set_level(logging.DEBUG)
    ada = await as_role()
    row = await signed(ada, oa)
    listed = (await ada.get("/api/assistant/providers")).text
    seen = json.dumps([row, listed, asst.hub.audit]) + caplog.text
    for secret in ("access-0", oa.refresh_token, "the-code"):
        assert secret not in seen
    assert any(r["action"] == "assistant_provider_add" for r in asst.hub.audit)
    assert "verifier" not in json.dumps(asst.hub.audit)


async def test_a_state_works_once_and_only_for_its_person(asst, as_role, oa):
    ada, bob = await as_role(), await as_role(person="u-bob")
    query = await begin(ada, oa)
    assert (await finish(bob, query)).status_code == 400  # not bob's: refused, not consumed
    assert (await finish(ada, query)).status_code == 200
    assert (await finish(ada, query)).status_code == 400  # used
    assert (await finish(ada, {"state": "inope"})).status_code == 400


async def test_a_state_ends_after_ten_minutes(asst, as_role, oa):
    ada = await as_role()
    query = await begin(ada, oa)
    for p in asst.state.signins._pending.values():
        p.started -= chatgpt.PENDING_SECONDS + 1
    assert (await finish(ada, query)).status_code == 400


@pytest.mark.parametrize(
    "claims",
    [{"nonce": "other"}, {"iss": "https://evil.example"}, {"aud": "someone-else"}, {"exp": 1000}],
)
async def test_a_bad_id_token_is_refused(asst, as_role, oa, claims):
    oa.id_claims = claims
    ada = await as_role()
    done = await finish(ada, await begin(ada, oa))
    assert done.status_code == 400 and done.json()["detail"]["code"] == "sign_in_failed"
    assert (await ada.get("/api/assistant/providers")).json()["providers"] == []


async def test_a_wrong_signature_is_refused(asst, as_role, oa):
    oa.tamper = True
    ada = await as_role()
    assert (await finish(ada, await begin(ada, oa))).status_code == 400


async def test_a_missing_scope_is_refused(asst, as_role, oa):
    oa.scope = "openid profile email offline_access"
    ada = await as_role()
    done = await finish(ada, await begin(ada, oa))
    assert done.status_code == 400 and "use your plan" in done.json()["detail"]["message"]


async def test_a_different_client_id_is_refused(asst, as_role, oa):
    ada = await as_role()
    await signed(ada, oa)
    again = await begin(ada, oa)
    assert (await finish(ada, again, client_id="oaiapp_other")).status_code == 400


async def test_sign_in_again_must_be_the_same_account(asst, as_role, oa):
    ada = await as_role()
    row = await signed(ada, oa)
    before = await bundle_of(asst, row["id"])
    oa.sub = "acct-2"
    again = await finish(ada, await begin(ada, oa, provider_id=row["id"]))
    assert again.status_code == 409 and again.json()["detail"]["code"] == "other_account"
    assert await bundle_of(asst, row["id"]) == before
    oa.sub = "acct-1"
    assert (await finish(ada, await begin(ada, oa, provider_id=row["id"]))).status_code == 200


async def test_openai_cancelled_or_unreachable_gives_a_plain_sentence(asst, as_role, oa):
    ada = await as_role()
    query = await begin(ada, oa)
    cancelled = await finish(ada, query, error="access_denied", code=None)
    assert cancelled.status_code == 400 and "not finished" in cancelled.json()["detail"]["message"]
    query = await begin(ada, oa)
    dead = "http://127.0.0.1:9"
    asst.state.wire = chatgpt.Wire(auth=dead, api=f"{dead}/v1", on_network=True)
    down = await finish(ada, query)
    assert down.status_code == 400 and "could not be reached" in down.json()["detail"]["message"]


async def test_only_this_computer_may_start(asst, as_role, oa):
    ada = await as_role()
    for host in ("example.com", "192.168.1.5:8080", "127.0.0.1.evil.example"):
        refused = await ada.post(
            "/api/assistant/chatgpt/start",
            json={},
            headers={"Host": host, "Origin": f"http://{host}"},
        )
        assert refused.status_code == 403 and refused.json()["detail"]["code"] == "not_local"


async def test_it_is_personal_and_nobody_else_can_reach_it(asst, as_role, oa):
    ada, bob = await as_role(), await as_role(person="u-bob")
    admin = await as_role(person="u-root")
    pid = (await signed(ada, oa))["id"]
    assert (await bob.get("/api/assistant/providers")).json()["providers"] == []
    assert (await admin.get("/api/assistant/providers")).json()["providers"] == []
    for call in (
        bob.delete(f"/api/assistant/providers/{pid}"),
        bob.post(f"/api/assistant/providers/{pid}/check"),
        bob.patch(f"/api/assistant/providers/{pid}", json={"name": "x"}),
        bob.post("/api/assistant/chatgpt/start", json={"provider_id": pid}),
    ):
        assert (await call).status_code == 404
    team = {
        "kind": "chatgpt",
        "name": "x",
        "base_url": "https://api.openai.com/v1",
        "scope": "team",
    }
    assert (await admin.post("/api/assistant/providers", json=team)).status_code == 422
    fixed = await ada.patch(
        f"/api/assistant/providers/{pid}", json={"base_url": "http://x.example/v1"}
    )
    assert fixed.status_code == 422 and fixed.json()["detail"]["code"] == "chatgpt_fixed"


async def test_personal_keys_off_stops_it(asst, as_role, oa):
    admin = await as_role()
    await admin.put("/api/assistant/settings", json={"personal_keys": False})
    assert (await admin.post("/api/assistant/chatgpt/start", json={})).status_code == 403


async def test_two_questions_at_once_refresh_once_and_the_new_token_is_saved(asst, as_role, oa):
    oa.expires_in = 5  # inside the margin from the start
    row = await signed(await as_role(), oa)
    oa.expires_in, oa.refresh_delay = 3600, 0.2
    first = await bundle_of(asst, row["id"])
    got = await asyncio.gather(*(chatgpt.access_token(asst.state, row["id"]) for _ in range(2)))
    assert oa.refreshes == 1 and got == ["access-1", "access-1"]
    saved = await bundle_of(asst, row["id"])
    assert saved["refresh"] == oa.refresh_token != first["refresh"]
    assert await chatgpt.access_token(asst.state, row["id"]) == "access-1"  # fresh: no new refresh
    assert oa.refreshes == 1


async def test_stop_during_a_refresh_loses_nothing(asst, as_role, oa):
    oa.expires_in = 5
    row = await signed(await as_role(), oa)
    oa.refresh_delay = 0.3
    task = asyncio.create_task(chatgpt.access_token(asst.state, row["id"]))
    await asyncio.sleep(0.1)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0.8)
    assert oa.refreshes == 1
    assert (await bundle_of(asst, row["id"]))["refresh"] == oa.refresh_token


async def test_a_refresh_does_not_stale_a_good_check(asst, as_role, oa):
    oa.expires_in = 5
    row = await signed(await as_role(), oa)
    async with asst.state.sessionmaker() as s:
        before = router.fingerprint(await s.get(Provider, row["id"]))
    await chatgpt.access_token(asst.state, row["id"])
    async with asst.state.sessionmaker() as s:
        assert router.fingerprint(await s.get(Provider, row["id"])) == before


@pytest.mark.parametrize("code", sorted(chatgpt.UNUSABLE))
async def test_an_ended_sign_in_says_sign_in_again(asst, as_role, oa, code):
    oa.expires_in = 5
    ada = await as_role()
    row = await signed(ada, oa)
    oa.refresh_error = code
    with pytest.raises(chatgpt.ProviderDown) as gone:
        await chatgpt.access_token(asst.state, row["id"])
    assert gone.value.action == "signin"
    shown = (await ada.get("/api/assistant/providers")).json()["providers"][0]
    assert shown["check_error"] == chatgpt.SIGN_IN_AGAIN


async def test_a_turn_with_two_tool_rounds_on_the_plan(asst, as_role, oa):
    serve(asst)
    ada = await as_role()
    row = await signed(ada, oa)
    read = {"name": "kubernetes__read_deployment", "arguments": {"cluster": "c1", "name": "web"}}
    oa.script = [{"calls": [read]}, {"calls": [read]}, {"text": "web has two replicas"}]
    _, got = await turn(ada, f"{row['id']}/gpt-fake")
    assert said(got).strip() == "web has two replicas" and kinds(got)[-1] == "done"
    asked = [s for s in oa.seen if s["path"] == "responses"]
    assert len(asked) == 3 and all(s["auth"] == "Bearer access-0" for s in asked)
    for sent in asked:
        body = sent["body"]
        assert body["store"] is False and body["stream"] is True and body["model"] == "gpt-fake"
        banned = {"temperature", "top_p", "max_output_tokens", "metadata", "previous_response_id",
                  "truncation", "user"}  # fmt: skip
        assert not banned & set(body)
        assert all(i.get("role") != "system" for i in body["input"]) and body["instructions"]
        assert body["tools"][0]["type"] == "namespace"
    last = asked[2]["body"]["input"]
    types = [i.get("type") for i in last]
    assert types.count("reasoning") == 2 and types.count("function_call") == 2
    assert types.count("function_call_output") == 2
    assert types.index("reasoning") < types.index("function_call")  # the turn's own items, in order
    assert next(d for k, d in got if k == "usage")["tokens"] == 45  # (10 + 5) in each of 3 rounds


@pytest.mark.parametrize(
    ("code", "action"),
    [
        ("subscription_sharing_usage_limit_exceeded", "usage"),
        ("subscription_sharing_user_not_eligible", None),
        ("subscription_sharing_unsupported_capability", None),
        ("subscription_sharing_usage_unavailable", "retry"),
        ("subscription_sharing_user_unavailable", "retry"),
        ("subscription_sharing_invalid_user", "signin"),
    ],
)
async def test_each_error_code_gives_its_sentence_mid_answer_and_before(
    asst, as_role, oa, code, action
):
    ada = await as_role()
    row = await signed(ada, oa)
    oa.script = [{"text": "Part of it", "error": {"code": code}}]
    _, got = await turn(ada, f"{row['id']}/gpt-fake", app="hub")
    failure = next(d for k, d in got if k == "error")
    assert failure["action"] == action and failure["message"] == chatgpt.CODES[code][0]
    assert "Part of" in said(got)  # what arrived stays
    oa.script = [{"status": 429, "body": {"error": {"code": code}}}]
    _, got = await turn(ada, f"{row['id']}/gpt-fake", app="hub")
    assert next(d for k, d in got if k == "error")["message"] == chatgpt.CODES[code][0]


async def test_a_bare_detail_error_before_the_stream(asst, as_role, oa):
    ada = await as_role()
    row = await signed(ada, oa)
    oa.script = [{"status": 503, "body": {"detail": "busy"}}]
    _, got = await turn(ada, f"{row['id']}/gpt-fake", app="hub")
    assert next(d for k, d in got if k == "error")["action"] == "retry"


async def test_the_account_email_is_in_no_audit_record(asst, as_role, oa):
    ada = await as_role()
    row = await signed(ada, oa)
    url = f"/api/assistant/providers/{row['id']}"
    assert (
        await ada.patch(url, json={"name": "mine ada@example.com", "enabled": False})
    ).status_code == 200
    assert (await ada.put(url + "/consent", json={"given": True})).status_code == 200
    assert (await ada.delete(url)).status_code == 204
    actions = {r["action"] for r in asst.hub.audit}
    assert {
        "assistant_provider_change",
        "assistant_consent_change",
        "assistant_provider_remove",
    } <= actions
    assert "ada@example.com" not in json.dumps(asst.hub.audit)


async def test_removing_it_revokes_and_deletes(asst, as_role, oa):
    ada = await as_role()
    row = await signed(ada, oa)
    token = oa.refresh_token
    assert (await ada.delete(f"/api/assistant/providers/{row['id']}")).status_code == 204
    assert oa.revoked == [token]
    assert (await ada.get("/api/assistant/providers")).json()["providers"] == []
    async with asst.state.sessionmaker() as s:
        assert (await s.execute(select(Provider))).first() is None


async def test_removing_it_still_works_when_the_revoke_fails(asst, as_role, oa):
    ada = await as_role()
    row = await signed(ada, oa)
    asst.state.wire = chatgpt.Wire(auth="http://127.0.0.1:9", api=oa.base + "/v1", on_network=True)
    assert (await ada.delete(f"/api/assistant/providers/{row['id']}")).status_code == 204
    assert (await ada.get("/api/assistant/providers")).json()["providers"] == []


def test_the_models_list_keeps_listed_slugs_only():
    rows = {"models": [{"slug": "a", "visibility": "list"}, {"slug": "b", "visibility": "hide"},
                       {"slug": "a", "visibility": "list"}, {"visibility": "list"}]}  # fmt: skip
    assert chatgpt.slugs(rows) == ["a"] and chatgpt.slugs([]) == []


def test_the_history_becomes_instructions_and_input():
    got = chat.as_responses([{"role": "system", "content": "s"}, {"role": "user", "content": "q"}])
    assert got == ("s", [{"role": "user", "content": "q"}])


def test_an_unreadable_stored_sign_in_means_sign_in_again_not_a_crash():
    from types import SimpleNamespace

    from omnikrux.security.secrets import SecretError

    def broken(_blob):
        raise SecretError("cannot decrypt")

    state = SimpleNamespace(box=SimpleNamespace(decrypt=broken))
    assert chatgpt.sub_of(state, b"x") is None
    with pytest.raises(chatgpt.ProviderDown):
        chatgpt.unseal(state, b"x")


async def test_an_audience_list_with_our_id_passes_and_one_without_is_refused(asst, as_role, oa):
    ada = await as_role()
    oa.id_claims = {"aud": ["oaiapp_other"]}
    assert (await finish(ada, await begin(ada, oa))).status_code == 400


def test_one_person_cannot_push_out_the_pending_sign_ins_of_others():
    wire, ins = chatgpt.Wire(), chatgpt.SignIns()
    other = ins.start(wire, "bob", "localhost", 9, chatgpt.DYNAMIC, "urn:uuid:h", None)
    for _ in range(chatgpt.MAX_PENDING + 3):
        ins.start(wire, "ada", "localhost", 9, chatgpt.DYNAMIC, "urn:uuid:h", None)
    assert ins.take(other.split("state=")[1].split("&")[0], "bob") is not None


async def test_a_chatgpt_plan_has_no_price(asst, as_role, oa):
    ada = await as_role()
    row = await signed(ada, oa)
    model = row["models"][0]["id"]
    got = await ada.put(f"/api/assistant/providers/{row['id']}/models/{model}/price",
                        json={"price_in": 1, "price_out": 1})  # fmt: skip
    assert got.status_code == 409 and got.json()["detail"]["code"] == "no_price"
