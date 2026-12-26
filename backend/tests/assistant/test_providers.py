import logging

import pytest

from omnikrux.assistant.egress import Egress, EgressRefused, check_address, reach, split_url

SECRET = "sk-test-0123456789abcdef-LEAK"


def body(asst, **extra):
    return {"kind": "openai_compatible", "name": "Local", "base_url": asst.llm_url,
            "scope": "team", "on_network": True, **extra}  # fmt: skip


async def test_team_provider_is_probed_and_key_is_write_only(asst, as_role, caplog):
    caplog.set_level(logging.DEBUG)
    asst.llm.key = SECRET
    admin = await as_role()
    made = await admin.post("/api/assistant/providers", json=body(asst, key=SECRET))
    assert made.status_code == 201, made.text
    got = made.json()
    assert got["key_last4"] == "LEAK" and got["has_key"] and got["check_error"] is None
    assert [m["id"] for m in got["models"]] == ["fake-big", "fake-small"]
    assert got["models"][0]["tools"] == "native"
    listing = await admin.get("/api/assistant/providers")
    # the key is in no answer, no audit record, no log line
    everything = made.text + listing.text + repr(asst.hub.audit) + repr(asst.hub.finished)
    assert SECRET not in everything and SECRET not in caplog.text
    assert asst.llm.seen[0]["auth"] == f"Bearer {SECRET}"
    assert asst.hub.audit[0]["action"] == "assistant_provider_add"


async def test_bad_key_is_kept_with_the_reason_not_the_key(asst, as_role):
    asst.llm.key = "other"
    admin = await as_role()
    got = (await admin.post("/api/assistant/providers", json=body(asst, key=SECRET))).json()
    assert "401" in got["check_error"] and got["models"] == []
    assert SECRET not in str(got)


async def test_validation_error_never_echoes_the_key(asst, as_role):
    admin = await as_role()
    answer = await admin.post("/api/assistant/providers", json=body(asst, key=SECRET, kind="nope"))
    assert answer.status_code == 422 and SECRET not in answer.text


async def test_probe_by_engine(asst, as_role):
    admin = await as_role()
    asst.llm.tools = {"fake-big": True}
    asst.llm.context = {"fake-big": 32768}
    for kind, big in (("ollama", ("native", 32768)), ("lmstudio", ("native", 32768)),
                      ("llamacpp", ("native", 16384)), ("openai_compatible", ("native", None))):  # fmt: skip
        got = (await admin.post("/api/assistant/providers", json=body(asst, kind=kind))).json()
        model = next(m for m in got["models"] if m["id"] == "fake-big")
        assert (model["tools"], model["context"]) == big, kind
    small = next(m for m in got["models"] if m["id"] == "fake-small")
    assert small["tools"] == "native"  # plain OpenAI guess


async def test_lmstudio_takes_the_size_of_the_loaded_model(asst, as_role):
    asst.llm.context = {"fake-big": 32768}
    asst.llm.loaded = {"fake-big": 12000}
    admin = await as_role()
    got = (await admin.post("/api/assistant/providers", json=body(asst, kind="lmstudio"))).json()
    assert next(m for m in got["models"] if m["id"] == "fake-big")["context"] == 12000


async def test_ollama_without_tools_is_prompted_and_shape_models(asst, as_role):
    asst.llm.models_shape = "models"
    admin = await as_role()
    got = (await admin.post("/api/assistant/providers", json=body(asst, kind="ollama"))).json()
    assert {m["tools"] for m in got["models"]} == {"prompted"}


async def test_override_wins_and_survives_a_check(asst, as_role):
    admin = await as_role()
    made = (await admin.post("/api/assistant/providers", json=body(asst))).json()
    url = f"/api/assistant/providers/{made['id']}"
    got = await admin.put(
        f"{url}/models/fake-small/override", json={"tools": "none", "context": 2048}
    )
    small = next(m for m in got.json()["models"] if m["id"] == "fake-small")
    assert (small["tools"], small["context"], small["found_tools"]) == ("none", 2048, "native")
    again = (await admin.post(f"{url}/check")).json()
    small = next(m for m in again["models"] if m["id"] == "fake-small")
    assert small["tools"] == "none"


async def test_member_cannot_add_team_or_network_provider(asst, as_role):
    member = await as_role("viewer", "u-bob")
    assert (await member.post("/api/assistant/providers", json=body(asst))).status_code == 403
    mine = body(asst, scope="personal", on_network=False)
    assert (
        await member.post("/api/assistant/providers", json={**mine, "on_network": True})
    ).status_code == 403


async def test_personal_provider_is_private_and_can_be_switched_off(asst, as_role):
    bob, ada, admin = (
        await as_role("viewer", "u-bob"),
        await as_role("viewer", "u-ada"),
        await as_role(),
    )
    # a personal provider needs a public address; loopback is refused for a member's own
    made = await bob.post(
        "/api/assistant/providers", json=body(asst, scope="personal", on_network=False)
    )
    assert made.status_code == 201 and "your own network" in made.json()["check_error"]
    pid = made.json()["id"]
    assert [p["id"] for p in (await bob.get("/api/assistant/providers")).json()["providers"]] == [
        pid
    ]
    assert (await ada.get("/api/assistant/providers")).json()["providers"] == []
    assert (await ada.delete(f"/api/assistant/providers/{pid}")).status_code == 404
    assert (
        await admin.put("/api/assistant/settings", json={"personal_keys": False})
    ).status_code == 200
    off = await bob.post(
        "/api/assistant/providers", json=body(asst, scope="personal", on_network=False)
    )
    assert off.status_code == 403 and off.json()["detail"]["code"] == "personal_keys_off"


async def test_team_roles_limit_who_sees_it(asst, as_role):
    admin, viewer = await as_role(), await as_role("viewer", "u-bob")
    await admin.post("/api/assistant/providers", json=body(asst, roles=["operator", "admin"]))
    assert (await viewer.get("/api/assistant/providers")).json()["providers"] == []
    assert len((await admin.get("/api/assistant/providers")).json()["providers"]) == 1


async def test_no_audit_no_change(asst, as_role):
    asst.hub.audit_down = True
    admin = await as_role()
    assert (await admin.post("/api/assistant/providers", json=body(asst))).status_code == 503
    asst.hub.audit_down = False
    assert (await admin.get("/api/assistant/providers")).json()["providers"] == []


async def test_consent_gate_and_withdrawal(asst, as_role):
    from omnikrux.assistant import consent
    from omnikrux.assistant.models import Provider

    admin = await as_role()
    made = (await admin.post("/api/assistant/providers", json=body(asst))).json()
    async with asst.state.sessionmaker() as s:
        p = await s.get(Provider, made["id"])
        assert consent.refusal(p, "email") and consent.refusal(p, "calendar")
        assert consent.refusal(p, "kubernetes") is None
    url = f"/api/assistant/providers/{made['id']}/consent"
    given = (await admin.put(url, json={"given": True})).json()
    assert given["mail_consent"]["by"] == "u-ada"
    async with asst.state.sessionmaker() as s:
        p = await s.get(Provider, made["id"])
        assert consent.refusal(p, "email") is None
    await admin.put(url, json={"given": False})
    async with asst.state.sessionmaker() as s:
        p = await s.get(Provider, made["id"])
        assert consent.refusal(p, "email")
    assert [a["action"] for a in asst.hub.audit].count("assistant_consent_change") == 2


async def test_local_engine_gets_everything(asst, as_role):
    from omnikrux.assistant import consent
    from omnikrux.assistant.models import Provider

    admin = await as_role()
    made = (await admin.post("/api/assistant/providers", json=body(asst, local=True))).json()
    async with asst.state.sessionmaker() as s:
        assert consent.refusal(await s.get(Provider, made["id"]), "email") is None


# --- egress -----------------------------------------------------------------------------------


@pytest.mark.parametrize(
    "address", ["169.254.169.254", "169.254.1.1", "fe80::1", "::ffff:169.254.169.254"]
)
def test_metadata_and_link_local_always_refused(address):
    for flag in (True, False):
        with pytest.raises(EgressRefused):
            check_address(address, on_network=flag)


def test_private_needs_the_flag():
    for address in ("10.0.0.5", "192.168.1.9", "127.0.0.1", "100.64.0.1", "::1"):
        with pytest.raises(EgressRefused):
            check_address(address, on_network=False)
        check_address(address, on_network=True)
    check_address("93.184.216.34", on_network=False)


@pytest.mark.parametrize("url", ["ftp://x", "http://u:p@x/", "http:///v1", "http://x/?a=1", "nope"])
def test_odd_addresses_refused(url):
    with pytest.raises(EgressRefused):
        split_url(url)


async def test_unresolvable_name_is_refused():
    async def nothing(host):
        return []

    with pytest.raises(EgressRefused, match="does not resolve"):
        await Egress(nothing).check("http://nowhere.test/v1", on_network=True)


async def test_every_address_is_checked_one_bad_refuses_all():
    async def two(host):
        return ["127.0.0.1", "169.254.169.254"]

    with pytest.raises(EgressRefused):
        await Egress(two).check("http://mixed.test/v1", on_network=True)


async def test_a_redirect_is_not_followed(asst):
    asst.llm.redirect_to = "http://169.254.169.254/latest/meta-data"
    with pytest.raises(EgressRefused, match="somewhere else"):
        await Egress().get_json(f"{asst.llm_url}/models", on_network=True)
    assert len(asst.llm.seen) == 1


async def test_name_is_resolved_once_and_the_checked_address_is_used(asst):
    lookups = []

    async def once(host):
        lookups.append(host)
        # a rebinding name: loopback now, metadata on any second question
        return ["127.0.0.1"] if len(lookups) == 1 else ["169.254.169.254"]

    port = asst.llm_url.split(":")[-1].split("/")[0]
    answer = await Egress(once).get_json(f"http://rebind.test:{port}/v1/models", on_network=True)
    assert answer["data"] and lookups == ["rebind.test"]
    assert asst.llm.seen[-1]["host"] == f"rebind.test:{port}"  # the original name stays the Host


async def test_metadata_name_is_refused_before_any_connection():
    async def meta(host):
        return ["169.254.169.254"]

    with pytest.raises(EgressRefused, match="metadata"):
        await Egress(meta).get_json("http://metadata.internal/v1/models", on_network=True)


async def test_http_error_is_a_sentence(asst):
    asst.llm.key = "x"
    with pytest.raises(EgressRefused, match="HTTP 401"):
        await Egress().get_json(f"{asst.llm_url}/models", on_network=True)


# --- usage --------------------------------------------------------------------------------------


async def test_usage_counts_estimates_and_caps(asst, as_role):
    from omnikrux.assistant import usage
    from omnikrux.assistant.models import Provider

    admin = await as_role()
    made = (await admin.post("/api/assistant/providers", json=body(asst, cap_tokens=1000))).json()
    month = usage.month_of(asst.state.clock())
    assert usage.estimate("abcde") == 2 and usage.estimate("") == 0
    async with asst.state.sessionmaker() as s:
        p = await s.get(Provider, made["id"])
        assert (await usage.standing(s, p, "u-ada", month))["level"] == "ok"
        await usage.record(s, p.id, "u-ada", month, 700, guessed=False, model_id="m", out=0)
        await usage.record(s, p.id, "u-bob", month, 100, guessed=True, model_id="m", out=0)
        await s.commit()
        assert (await usage.standing(s, p, "u-ada", month))["level"] == "warn"  # 800 of 1000
        await usage.record(s, p.id, "u-bob", month, 200, guessed=True, model_id="m", out=0)
        await s.commit()
        assert (await usage.standing(s, p, "u-ada", month))["level"] == "stop"  # estimates count
        p.cap_per = "person"
        assert (await usage.standing(s, p, "u-ada", month))["level"] == "ok"  # 700 of 1000
        p.cap_tokens = None
        assert (await usage.standing(s, p, "u-bob", month))["level"] == "ok"  # no cap never stops
    mine = (await (await as_role("viewer", "u-bob")).get("/api/assistant/usage")).json()
    assert mine["usage"][0]["tokens"] == 300 and mine["usage"][0]["estimated"] == 300
    everyone = (await admin.get("/api/assistant/usage/all")).json()["usage"]
    assert {u["person"] for u in everyone} == {"u-ada", "u-bob"}
    assert (await (await as_role("viewer")).get("/api/assistant/usage/all")).status_code == 403


# --- review fixes -------------------------------------------------------------------------------


async def test_a_long_model_list_is_read_whole(asst, as_role):
    asst.llm.models = [f"model-{i:05d}-with-a-longish-name" for i in range(20000)]
    got = (await (await as_role()).post("/api/assistant/providers", json=body(asst))).json()
    assert got["check_error"] is None and len(got["models"]) == 500


async def test_key_with_a_newline_is_trimmed_or_refused(asst, as_role):
    admin = await as_role()
    ok = await admin.post("/api/assistant/providers", json=body(asst, key="sk-abcdefghijkl\n"))
    assert ok.status_code == 201 and ok.json()["key_last4"] == "ijkl"
    bad = await admin.post("/api/assistant/providers", json=body(asst, key="sk-abc\r\nX: y"))
    assert bad.status_code == 422 and "sk-abc" not in bad.text


async def test_new_address_needs_the_key_again_and_loses_consent(asst, as_role):
    admin = await as_role()
    made = (
        await admin.post(
            "/api/assistant/providers", json=body(asst, key="sk-abcdefghijkl", local=True)
        )
    ).json()
    url = f"/api/assistant/providers/{made['id']}"
    await admin.put(f"{url}/consent", json={"given": True})
    other = asst.llm_url.replace("127.0.0.1", "localhost")
    refused = await admin.patch(url, json={"base_url": other})
    assert refused.status_code == 422 and refused.json()["detail"]["code"] == "key_again"
    moved = (await admin.patch(url, json={"base_url": other, "key": "sk-zzzzzzzzzzzz"})).json()
    assert moved["mail_consent"] is None and moved["local"] is False
    assert "email" not in moved["data_allow"]
    assert asst.hub.audit[-1]["details"]["to"] == other.rstrip("/")


async def test_owner_gives_consent_on_a_personal_provider(asst, as_role):
    admin = await as_role()
    made = (await admin.post("/api/assistant/providers", json=body(asst, scope="personal"))).json()
    got = await admin.put(f"/api/assistant/providers/{made['id']}/consent", json={"given": True})
    assert got.status_code == 200 and got.json()["mail_consent"]["by"] == "u-ada"
    other = await as_role("admin", "u-eve")
    assert (
        await other.put(f"/api/assistant/providers/{made['id']}/consent", json={"given": True})
    ).status_code == 404


async def test_higher_role_sees_a_provider_limited_to_a_lower_one(asst, as_role):
    admin, operator = await as_role(), await as_role("operator", "u-op")
    await admin.post("/api/assistant/providers", json=body(asst, roles=["viewer"]))
    assert len((await operator.get("/api/assistant/providers")).json()["providers"]) == 1


def test_6to4_metadata_is_refused():
    with pytest.raises(EgressRefused):
        check_address("2002:a9fe:a9fe::", on_network=True)


async def test_status_is_configured_only_with_a_visible_enabled_provider(asst, as_role):
    admin, viewer = await as_role(), await as_role("viewer", "u-bob")
    url = "/api/assistant/status"
    assert (await viewer.get(url)).json() == {"configured": False}
    made = (await admin.post("/api/assistant/providers", json=body(asst, roles=["admin"]))).json()
    assert (await admin.get(url)).json() == {"configured": True}
    assert (await viewer.get(url)).json() == {"configured": False}  # not visible to this role
    await admin.patch(
        f"/api/assistant/providers/{made['id']}", json={"roles": None, "enabled": False}
    )
    assert (await admin.get(url)).json() == {"configured": False}  # disabled


def free_port() -> int:
    import socket

    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


async def test_nothing_listening_is_a_sentence_that_says_what_to_type():
    # X101 ai-R1, ai-R5: a plain sentence, and loopback is the container, not this computer
    port = free_port()
    with pytest.raises(EgressRefused) as refused:
        await Egress().get_json(f"http://127.0.0.1:{port}/v1/models", on_network=True)
    said = str(refused.value.args[0])
    assert said.startswith(f"Nothing answered at 127.0.0.1:{port}.")
    assert f"type host.docker.internal:{port}" in said and "Error" not in said

    async def gateway(host):
        return ["127.0.0.1"]

    with pytest.raises(EgressRefused, match="host.docker.internal is this computer"):
        await Egress(gateway).get_json(
            f"http://host.docker.internal:{port}/v1/models", on_network=True
        )


def test_private_refusal_names_the_forms_own_box():
    # X101 ai-R3: the words of the checkbox in Settings
    with pytest.raises(EgressRefused, match="choosing where it runs"):
        check_address("127.0.0.1", on_network=False)


@pytest.mark.parametrize(
    ("url", "on_network", "where"),
    [
        ("http://127.0.0.1:11434", False, "machine"),
        ("http://localhost:11434/v1", True, "machine"),
        ("http://host.docker.internal:11434", True, "machine"),
        ("http://[::1]:8080", False, "machine"),
        ("http://192.168.1.9:11434", True, "network"),
        ("http://ollama.lan:11434", True, "network"),
        ("https://api.example.com/v1", False, "remote"),
        ("https://93.184.216.34", True, "remote"),
    ],
)
def test_reach_comes_from_the_address(url, on_network, where):
    assert reach(url, on_network) == where


async def test_card_shows_loopback_as_this_machine(asst, as_role):
    made = await (await as_role()).post("/api/assistant/providers", json=body(asst))
    assert made.json()["reach"] == "machine"  # llm_url is 127.0.0.1


def test_a_broken_answer_and_an_ipv6_loopback_get_their_own_words():
    """X101 review: a stream cut halfway is not "nothing answered"; ::1 gets the loopback hint."""
    import aiohttp

    from omnikrux.assistant.egress import Target, unreachable

    cut = unreachable(Target("http", "10.0.0.5", 11434, ()), aiohttp.ClientPayloadError("x"))
    assert cut == "10.0.0.5:11434 broke off its answer."
    said = unreachable(Target("http", "::1", 11434, ()), aiohttp.ClientConnectionError())
    assert "type host.docker.internal:11434" in said


async def test_ollama_loaded_context_is_said_in_one_sentence(asst, as_role):
    asst.llm.loaded = {"fake-big": 131072, "fake-small": 2048}
    asst.llm.models = [*asst.llm.models, "fine"]
    asst.llm.loaded["fine"] = 16384
    admin = await as_role()
    made = (await admin.post("/api/assistant/providers", json=body(asst, kind="ollama"))).json()
    notes = (await admin.get(f"/api/assistant/providers/{made['id']}/loaded")).json()["notes"]
    assert set(notes) == {"fake-big", "fake-small"}
    assert "far more than needed" in notes["fake-big"] and "too little" in notes["fake-small"]
    other = (await admin.post("/api/assistant/providers", json=body(asst, name="Other"))).json()
    assert (await admin.get(f"/api/assistant/providers/{other['id']}/loaded")).json() == {
        "notes": {}
    }
