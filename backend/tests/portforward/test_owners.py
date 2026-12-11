"""Owned forwards: only their owner lists and stops them, and they close once the hub says the
owner signed out or their grants changed, or once the hub stays silent too long."""

from dataclasses import asdict, replace

from omnikrux.portforward import manager
from omnikrux.security.identity import Grant, Identity
from tests.portforward.conftest import refused


def owner(ref: str, *grants: Grant, id: str = "p1") -> Identity:
    grants = grants or (Grant("operator", "kubernetes"),)
    return Identity("user", id, "Pat", "pat@example.test", "sso", grants, ref=ref)


async def test_only_the_owner_lists_and_stops_a_forward(env):
    pat, sam = owner("r1"), owner("r2", id="p2")
    out = await env.forwards.start(env.request(), pat.actor, identity=pat)

    assert [f.id for f in env.forwards.list(pat)] == [out.id]
    assert env.forwards.list(sam) == []
    try:
        await env.forwards.stop(out.id, sam.actor, identity=sam)
        raise AssertionError("someone else stopped it")
    except KeyError:
        pass
    await env.forwards.stop(out.id, pat.actor, identity=pat)
    assert env.forwards.list() == []


async def test_forwards_close_when_the_owner_signs_out_or_grants_change(env):
    kept, signed_out, changed = owner("keep"), owner("gone"), owner("changed")
    answers = {
        "keep": [asdict(g) for g in kept.grants],
        "gone": None,
        "changed": [asdict(Grant("viewer", "kubernetes"))],
    }
    asked: list[list[str]] = []

    async def hub(refs):
        asked.append(refs)
        return answers

    env.forwards._check_owners = hub
    keep = await env.forwards.start(env.request(), kept.actor, identity=kept)
    gone = await env.forwards.start(env.request(), signed_out.actor, identity=signed_out)
    await env.forwards.check_owners()
    assert await refused(gone.local_port)
    await env.forwards.start(env.request(), changed.actor, identity=changed)  # only 2 ports
    await env.forwards.check_owners()

    assert asked == [["gone", "keep"], ["changed", "keep"]]
    assert [f.id for f in env.forwards.list()] == [keep.id]
    messages = [r.message for r in await env.records() if r.outcome == "ended"]
    assert messages == [manager.OWNER_GONE, manager.OWNER_GONE]


async def test_a_silent_hub_keeps_forwards_only_for_a_while(env, monkeypatch):
    clock = [1000.0]
    monkeypatch.setattr(manager.time, "monotonic", lambda: clock[0])

    async def away(refs):
        raise OSError("hub down")

    env.forwards._check_owners = away
    pat = owner("r1")
    out = await env.forwards.start(env.request(), pat.actor, identity=pat)
    env.forwards._confirmed = clock[0]

    clock[0] += manager.TRUST_SECONDS - 1
    await env.forwards.check_owners()
    assert [f.id for f in env.forwards.list()] == [out.id]

    clock[0] += 2
    await env.forwards.check_owners()
    assert env.forwards.list() == []
    assert manager.HUB_SILENT in {r.message for r in await env.records()}


async def test_unowned_forwards_are_never_sent_to_the_hub(env):
    async def hub(refs):
        raise AssertionError("asked about nobody")

    env.forwards._check_owners = hub
    await env.forwards.start(env.request(), "local")  # the all-in-one process: no identity
    await env.forwards.start(env.request(), "pat", identity=replace(owner("r"), ref=None))
    await env.forwards.check_owners()
    assert len(env.forwards.list()) == 2
