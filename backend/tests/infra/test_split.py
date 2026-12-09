"""The split into states: where resources go, the review, and accept."""

import asyncio
import re
from dataclasses import replace

from omnikrux.infra import split
from omnikrux.infra.models import Environment, Resource, SplitState
from omnikrux.infra.providers.base import Found

ACCOUNT = "arn:aws:ec2:eu-west-1:111122223333"


def arn(kind: str, rid: str) -> str:
    return f"{ACCOUNT}:{kind}/{rid}"


def aws(kind: str, rid: str, tags=None, uses=(), **extra) -> Found:
    """An EC2-like resource; `uses` are short ids its properties name."""
    tags = tags or {}
    return Found(arn(kind, rid), rid, f"ec2:{kind}", "other", "111122223333", "eu-west-1",
                 None, tags, props={"uses": list(uses)}, **extra)  # fmt: skip


VPC, SUBNET = "vpc-0aaaaaaaaaaaaaaaa", "subnet-0bbbbbbbbbbbbbbbb"
SHOP = {"service": "shop", "env": "prod"}
PAY = {"service": "pay", "env": "prod"}


def estate() -> list[Found]:
    return [
        aws("vpc", VPC),
        aws("subnet", SUBNET, uses=[VPC]),
        aws("instance", "i-0000000000000aaa1", SHOP, uses=[SUBNET]),
        aws("instance", "i-0000000000000bbb2", PAY, uses=[SUBNET]),
        aws("volume", "vol-0ccccccccccccccc1", uses=["i-0000000000000aaa1"]),
        aws("snapshot", "snap-0dddddddddddddddd"),
        aws("instance", "i-0eeeeeeeeeeeeeeee", ownership="cloud_made"),
    ]


def item(rid, type_, service=None, env=None, region="eu-west-1"):
    return split.Item(rid, rid, rid, type_, region, service, env)


def test_links_read_arns_short_ids_and_comma_lists():
    items = [
        split.Item("a", arn("subnet", SUBNET), "a", "ec2:subnet", None, None, None),
        split.Item("b", "arn:aws:iam::1:role/app", "b", "iam:role", None, None, None),
        split.Item("c", "arn:aws:x:::c", "c", "autoscaling:autoScalingGroup", None, None, None),
    ]
    docs = {"c": {"zones": f"{SUBNET},subnet-unknown", "role": ["arn:aws:iam::1:role/app"]}}
    assert split.links(items, docs)["c"] == {"a", "b"}


def test_shared_things_go_to_a_foundation_and_the_rest_follows():
    items = [
        item("vpc", "ec2:vpc"),
        item("shop", "ec2:instance", "shop", "prod"),
        item("pay", "ec2:instance", "pay", "prod"),
        item("disk", "ec2:volume"),
        item("queue", "sqs:queue"),
        item("role", "iam:role"),
        item("lost", "sqs:queue"),
    ]
    uses = {"shop": {"vpc", "queue"}, "pay": {"vpc", "queue"}, "disk": {"shop"}}
    got = split.propose(items, uses, {})
    assert got["vpc"].home == ("foundation", "network", "eu-west-1")
    assert got["role"].home == ("foundation", "identity", None)
    assert got["disk"].home == ("service", "shop", "prod", "eu-west-1")
    assert got["queue"].home == split.NO_HOME and "pay-prod and shop-prod" in got["queue"].why
    assert got["lost"].home == split.NO_HOME and not got["lost"].sure


def test_a_resource_that_fits_two_states_names_the_likelier_first():
    items = [
        item("pay", "ec2:instance", "pay", "prod"),
        item("shop1", "ec2:instance", "shop", "prod"),
        item("shop2", "ec2:instance", "shop", "prod"),
        item("queue", "sqs:queue"),
    ]
    uses = {"pay": {"queue"}, "shop1": {"queue"}, "shop2": {"queue"}}
    got = split.propose(items, uses, {})["queue"]
    assert got.home == split.NO_HOME
    assert got.why == "Fits shop-prod and pay-prod; most links go to shop-prod"
    got = split.propose(items[:2] + items[3:], {"pay": {"queue"}, "shop1": {"queue"}}, {})
    assert got["queue"].why == "Fits pay-prod and shop-prod"  # a tie names no likelier one


def test_states_that_use_each_other_share_through_a_foundation():
    items = [
        item("sg", "ec2:security-group", "a"),
        item("kms", "kms:key", "b"),
        item("a1", "ec2:instance", "a"),
        item("b1", "ec2:instance", "b"),
    ]
    got = split.propose(items, {"a1": {"kms"}, "b1": {"sg"}}, {})
    assert got["sg"].home == ("foundation", "network", "eu-west-1")
    assert got["kms"].home == ("foundation", "identity", None)


def test_an_environment_takes_nothing_new_on_its_own():
    items = [item("old", "ec2:instance"), item("disk", "ec2:volume")]
    got = split.propose(items, {"disk": {"old"}}, {"old": ("env", "e1")}, {"e1": "shop-prod"})
    assert got["disk"].home == split.NO_HOME and "shop-prod" in got["disk"].why


# ---------------------------------------------------------------- the API


async def scanned(infra, resources=None):
    infra.hub.accounts = [{"id": "aws1", "provider": "aws", "name": "Acme", "scope": "1"}]
    infra.readers["aws"].resources = estate() if resources is None else resources
    await infra.synced()


async def get(infra, path="/api/infra/split"):
    answer = await infra.client.get(path)
    assert answer.status_code == 200, answer.text
    return answer.json()


async def post(infra, path, body=None, status=200):
    answer = await infra.client.post(f"/api/infra{path}", json=body)
    assert answer.status_code == status, answer.text
    return answer.json()


async def proposed(infra) -> dict:
    await post(infra, "/split", status=202)
    await asyncio.wait_for(infra.app.state.splitter.task, 20)
    got = await get(infra)
    assert got["status"] == "ready", got
    return {s["name"]: s for s in got["states"]} | {"": got}


async def members(infra, state_id, query="") -> list[dict]:
    return await get(infra, f"/api/infra/split/states/{state_id}/members{query}")


async def test_split_needs_a_scan_and_something_to_split(infra):
    assert (await get(infra))["status"] == "none"
    infra.hub.accounts = [{"id": "aws1", "provider": "aws", "name": "Acme", "scope": "1"}]
    assert (await post(infra, "/split", status=409))["detail"]["code"] == "no_scan"
    await scanned(infra, [aws("vpc", VPC, ownership="cloud_made")])
    assert (await post(infra, "/split", status=409))["detail"]["code"] == "nothing_to_split"


async def test_propose_review_and_accept(infra):
    await scanned(infra)
    states = await proposed(infra)
    assert set(states) == {"", "foundation-network", "pay-prod", "shop-prod"}
    assert states[""]["no_clear_home"] == 1 and states[""]["left_out"] == 0
    network, shop, pay = states["foundation-network"], states["shop-prod"], states["pay-prod"]
    assert (network["kind"], network["count"], shop["count"]) == ("foundation", 2, 2)
    assert "tag service=shop" in shop["reasons"] and shop["regions"] == ["eu-west-1"]
    code = (await get(infra, "/api/infra/overview"))["code"]
    assert (code["not_yet"], code["cloud_made"], code["total"]) == (6, 1, 7)

    lost = await members(infra, "no_clear_home")
    assert [m["type"] for m in lost] == ["ec2:snapshot"] and lost[0]["sure"] == "less_sure"
    assert await members(infra, shop["id"], "?q=vol&type=ec2:volume&page=1")
    assert await members(infra, shop["id"], "?page=2") == []

    await post(infra, "/split/move", {"resource_ids": [lost[0]["resource_id"]], "to": shop["id"]})
    group = {"state_id": shop["id"], "type": "ec2:snapshot"}
    after = await post(infra, "/split/move", {"group": group, "to": "left_out"})
    assert after["left_out"] == 1 and after["no_clear_home"] == 0

    answer = await infra.client.patch(
        f"/api/infra/split/states/{shop['id']}", json={"name": "pay-prod"}
    )
    assert answer.json()["detail"]["code"] == "name_taken"
    answer = await infra.client.patch(
        f"/api/infra/split/states/{shop['id']}", json={"name": "web-prod"}
    )
    assert answer.status_code == 200

    parts = await post(infra, f"/split/states/{shop['id']}/split", {"by": "type"})
    pieces = [s for s in parts["states"] if s["name"].startswith("web-prod-")]
    assert len(pieces) > 1 and sum(s["count"] for s in pieces) == 2
    ids = [s["id"] for s in pieces]
    merged = await post(infra, "/split/merge", {"state_ids": ids, "name": "web-prod"})
    assert {s["name"]: s["count"] for s in merged["states"]}["web-prod"] == 2

    infra.hub.audit_down = True
    await post(infra, "/split/accept", {"all": True}, status=503)
    assert not (await get(infra, "/api/infra/environments"))["environments"]
    infra.hub.audit_down = False

    done = await post(infra, "/split/accept", {"all": True})
    assert done["status"] == "ready" and all(s["accepted"] for s in done["states"])
    built = (await get(infra, "/api/infra/environments"))["environments"]
    assert {(e["service"], e["name"]) for e in built} >= {
        ("foundation", "network"),
        ("pay", "prod"),
    }
    assert all(e["protected"] for e in built if e["name"] == "prod")
    refused = await post(
        infra, "/split/move", {"group": {"state_id": pay["id"]}, "to": "left_out"}, status=409
    )
    assert refused["detail"]["code"] == "accepted"

    again = await proposed(infra)  # accepted states and what was left out stay
    assert again["pay-prod"]["environment_id"] and again[""]["left_out"] == 1


async def test_a_changed_scan_puts_it_out_of_date_and_review_waits(infra):
    await scanned(infra)
    shop = (await proposed(infra))["shop-prod"]
    await infra.synced()  # the same resources: still current
    assert (await get(infra))["status"] == "ready"
    await scanned(infra, [*estate(), aws("volume", "vol-0ffffffffffffffff")])
    assert (await get(infra))["status"] == "out_of_date"
    refused = await post(infra, "/split/accept", {"state_ids": [shop["id"]]}, status=409)
    assert refused["detail"]["code"] == "out_of_date"
    await proposed(infra)


async def test_removing_the_environment_opens_the_state_and_a_gone_account_takes_all(infra):
    await scanned(infra)
    shop = (await proposed(infra))["shop-prod"]
    done = await post(infra, "/split/accept", {"state_ids": [shop["id"]]})
    env = next(s["environment_id"] for s in done["states"] if s["id"] == shop["id"])
    answer = await infra.client.delete(f"/api/infra/environments/{env}")
    assert answer.status_code < 300, answer.text
    assert not any(s["accepted"] for s in (await get(infra))["states"])
    await infra.app.state.syncer.forget_unlisted(set())  # the sync loop, login removed
    infra.hub.accounts = []
    got = await get(infra)
    assert got["status"] == "none" and got["states"] == []


async def test_proposing_again_keeps_what_an_environment_took_meanwhile(infra):
    await scanned(infra)
    shop = (await proposed(infra))["shop-prod"]
    taken = (await members(infra, shop["id"]))[0]["resource_id"]
    added = await infra.client.post(
        "/api/infra/environments", json={"service": "x", "name": "y", "account_id": "aws1"}
    )
    assert added.status_code == 201, added.text
    async with infra.app.state.sessionmaker() as session:  # as a sync after Build adopts it
        (await session.get(Resource, taken)).environment_id = added.json()["id"]
        await session.commit()
    again = await proposed(infra)
    assert again["x-y"]["count"] == 1 and again["x-y"]["accepted"]
    assert [m["resource_id"] for m in await members(infra, again["x-y"]["id"])] == [taken]


async def test_a_failed_proposal_over_changed_resources_is_out_of_date(infra, monkeypatch):
    await scanned(infra)
    shop = (await proposed(infra))["shop-prod"]
    await scanned(infra, [*estate(), aws("volume", "vol-0ffffffffffffffff")])
    monkeypatch.setattr(split, "propose", lambda *a: 1 / 0)
    await post(infra, "/split", status=202)
    await asyncio.wait_for(infra.app.state.splitter.task, 20)
    assert (await get(infra))["status"] == "out_of_date"
    refused = await post(infra, "/split/accept", {"state_ids": [shop["id"]]}, status=409)
    assert refused["detail"]["code"] == "out_of_date"


async def patch(infra, state_id, name, status=200):
    answer = await infra.client.patch(f"/api/infra/split/states/{state_id}", json={"name": name})
    assert answer.status_code == status, answer.text
    return answer.json()


async def test_proposing_again_keeps_renames_merges_splits_and_moves(infra):
    await scanned(infra)
    states = await proposed(infra)
    shop, pay, network = states["shop-prod"], states["pay-prod"], states["foundation-network"]
    [lost] = await members(infra, "no_clear_home")
    await patch(infra, shop["id"], "web-prod")
    await post(infra, "/split/move", {"resource_ids": [lost["resource_id"]], "to": pay["id"]})
    subnet = next(m for m in await members(infra, network["id"]) if m["type"] == "ec2:subnet")
    assert subnet["native_id"].endswith(SUBNET) and subnet["region"] == "eu-west-1"
    await post(
        infra, "/split/move", {"resource_ids": [subnet["resource_id"]], "to": "no_clear_home"}
    )

    await scanned(infra, [*estate(), aws("volume", "vol-0ffffffffffffffff", uses=[SUBNET])])
    again = await proposed(infra)
    assert again["web-prod"]["id"] == shop["id"] and again["web-prod"]["count"] == 2
    assert "edited by you" in again["web-prod"]["reasons"]
    assert again["pay-prod"]["id"] == pay["id"] and again["pay-prod"]["count"] == 2
    assert "shop-prod" not in again
    assert subnet["resource_id"] in [
        m["resource_id"] for m in await members(infra, "no_clear_home")
    ]

    parts = await post(infra, f"/split/states/{shop['id']}/split", {"by": "type"})
    ids = sorted(s["id"] for s in parts["states"] if s["name"].startswith("web-prod-"))
    again = await proposed(infra)
    assert ids == sorted(s["id"] for n, s in again.items() if n.startswith("web-prod-"))
    await post(infra, "/split/merge", {"state_ids": ids, "name": "all-web"})
    assert (await proposed(infra))["all-web"]["count"] == 2


async def whys(infra, states) -> list[str]:
    return [m["why"] for s in states for m in await members(infra, s["id"])]


async def test_whys_and_counts_name_the_states_as_they_are_now(infra):
    far = replace(aws("instance", "i-0000000000000fff9", SHOP), region="us-east-1")
    await scanned(infra, [*estate(), far])
    states = await proposed(infra)
    shop = states["shop-prod-eu-west-1"]
    assert "shop-prod-us-east-1" in states and shop["environment_name"] == "shop/prod-eu-west-1"
    said = await whys(infra, states[""]["states"])
    assert "Needs a resource of shop-prod-eu-west-1" in said
    assert "Shared by pay-prod and shop-prod-eu-west-1" in said
    assert not [w for w in said if re.search(r"shop-prod(?![\w-])", w)]  # no state has that name
    assert shop["reasons"][:3] == ["tag service=shop", "tag env=prod", "1 follow links"]

    parts = await post(infra, f"/split/states/{shop['id']}/split", {"by": "type"})
    pieces = {s["name"]: s for s in parts["states"] if s["name"].startswith("shop-prod-eu-west-1-")}
    for piece in pieces.values():  # counted from each piece's own members
        linked = sum(not w.startswith("Tag ") for w in await whys(infra, [piece]))
        assert ("1 follow links" in piece["reasons"]) == (linked == 1), piece
    assert sum("1 follow links" in p["reasons"] for p in pieces.values()) == 1

    volume = next(n for n, p in pieces.items() if "follow" in str(p["reasons"]))
    await patch(infra, pieces[volume]["id"], "disks")
    renamed = (await get(infra))["states"]
    assert not [w for w in await whys(infra, renamed) if volume in w]
    assert next(s for s in renamed if s["name"] == "disks")["environment_name"] == "disks/default"


async def test_names_are_plain_and_unique_whatever_the_case(infra):
    await scanned(infra)
    states = await proposed(infra)
    shop = states["shop-prod"]
    for bad in ("../../etc", "Payments DR!", "no_clear_home", "PAY-PROD", "a" * 91):
        await patch(infra, shop["id"], bad, status=422)
    async with infra.app.state.sessionmaker() as session:  # a name from a capitalised tag
        (await session.get(SplitState, states["pay-prod"]["id"])).name = "Web-Prod"
        await session.commit()
    assert (await patch(infra, shop["id"], "web-prod", 409))["detail"]["code"] == "name_taken"


async def test_an_accepted_state_stays_says_what_is_gone_and_new_ones_get_a_clear_name(infra):
    await scanned(infra)
    states = await proposed(infra)
    await post(infra, "/split/accept", {"state_ids": [states["shop-prod"]["id"]]})
    code = (await get(infra, "/api/infra/overview"))["code"]
    assert (code["states_to_review"], code["states_to_write"], code["left_out"]) == (2, 1, 0)

    kept = [f for f in estate() if (f.tags or {}) != SHOP and not f.name.startswith("vol-")]
    await scanned(infra, [*kept, aws("instance", "i-0000000000000ccc3", SHOP, uses=[SUBNET])])
    again = await proposed(infra)
    old = again["shop-prod"]
    assert (old["count"], old["gone"], old["accepted"]) == (0, 2, True)
    assert "more of shop-prod (accepted)" in again["shop-prod-2"]["reasons"]  # short: a chip

    await infra.app.state.syncer.forget_unlisted(set())  # login removed: accepted states stay
    infra.hub.accounts = [{"id": "aws1", "provider": "aws", "name": "Acme", "scope": "1"}]
    got = await get(infra)
    assert [(s["name"], s["gone"]) for s in got["states"]] == [("shop-prod", 0)]


def test_an_accepted_foundation_is_not_a_second_home():
    items = [
        item("cluster", "eks:cluster", "platform"),
        item("role", "iam:role"),
        item("nodes", "eks:nodegroup"),
    ]
    got = split.propose(items, {"nodes": {"cluster", "role"}}, {"role": ("env", "f1")}, {}, {"f1"})
    assert got["nodes"].home == ("service", "platform", None, "eu-west-1")


async def test_move_to_a_new_state_and_undo_accept(infra):
    await scanned(infra)
    states = await proposed(infra)
    shop, pay = states["shop-prod"], states["pay-prod"]
    one = (await members(infra, shop["id"]))[0]["resource_id"]
    for bad in ("Bad Name", "PAY-PROD", "a" * 91):
        await post(infra, "/split/move", {"resource_ids": [one], "to": "new", "new_name": bad}, 422)
    await post(infra, "/split/move", {"resource_ids": [one], "to": "new"}, 422)
    clash = {"resource_ids": [one], "to": "new", "new_name": "Pay-Prod".lower()}
    assert (await post(infra, "/split/move", clash, 409))["detail"]["code"] == "name_taken"
    done = await post(
        infra, "/split/move", {"resource_ids": [one], "to": "new", "new_name": "extra"}
    )
    extra = next(s for s in done["states"] if s["name"] == "extra")
    assert not extra["accepted"] and extra["id"] not in {shop["id"], pay["id"]}
    assert [m["resource_id"] for m in await members(infra, extra["id"])] == [one]
    await post(infra, f"/split/states/{extra['id']}/undo", None, 409)  # not accepted
    await post(infra, "/split/accept", {"state_ids": [extra["id"]]})
    env_id = next(s for s in (await get(infra))["states"] if s["id"] == extra["id"])[
        "environment_id"
    ]
    async with infra.app.state.sessionmaker() as session:
        row = await session.get(Environment, env_id)
        row.code = {"main.tf": "# written from the cloud"}
        await session.commit()
    refused = await post(infra, f"/split/states/{extra['id']}/undo", None, 409)
    assert refused["detail"]["code"] == "applied"
    async with infra.app.state.sessionmaker() as session:
        row = await session.get(Environment, env_id)
        row.code = None
        await session.commit()
    back = await post(infra, f"/split/states/{extra['id']}/undo")
    assert not any(s["accepted"] for s in back["states"])
    assert (await get(infra, "/api/infra/environments"))["environments"] == []


async def test_a_rename_never_rewrites_a_tag(infra):
    await scanned(infra)
    shop = (await proposed(infra))["shop-prod"]
    await patch(infra, shop["id"], "shop")
    await patch(infra, shop["id"], "web")  # "shop" is also the tag's value
    assert "Tag service=shop, env=prod" in [m["why"] for m in await members(infra, shop["id"])]
