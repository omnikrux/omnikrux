"""StreamSessions: removing a cluster never waits unbounded for a node-shell cleanup."""

import asyncio

import pytest

from omnikrux import stream_sessions
from omnikrux.stream_sessions import StreamSessions


class Registry:
    async def get(self, cluster_id):
        raise KeyError(cluster_id)


async def test_removal_waits_for_node_shell_cleanup_only_so_long(monkeypatch, caplog):
    monkeypatch.setattr(stream_sessions, "CLEANUP_SECONDS", 0.1, raising=False)
    sessions = StreamSessions(Registry())
    stuck = await sessions.register("c1", cleanup_pod=True)  # its cleanup never finishes

    async def remove():
        async with sessions.removing(cluster_id="c1"):
            return "removed"

    assert await asyncio.wait_for(remove(), 2) == "removed"
    assert "still closing" in caplog.text
    sessions.release(stuck)


async def test_a_slow_lookup_does_not_serialize_registrations_and_removal_still_wins():
    import time

    from omnikrux.stream_sessions import StreamSessions, StreamStopped

    class Slow:
        async def get(self, cluster_id):
            await asyncio.sleep(0.5)
            raise KeyError(cluster_id)

    sessions = StreamSessions(Slow())  # type: ignore[arg-type]
    started = time.monotonic()
    got = await asyncio.gather(*(sessions.register(f"c{i}") for i in range(3)))
    assert time.monotonic() - started < 0.9
    for session in got:
        sessions.release(session)

    async with sessions.removing(cluster_id="gone"):
        with pytest.raises(StreamStopped):
            await sessions.register("gone")


async def test_an_unreachable_hub_refuses_the_stream_with_a_message():
    from omnikrux.kube.tokens import ClusterUnavailable
    from omnikrux.stream_sessions import StreamSessions, StreamStopped

    class Down:
        async def get(self, cluster_id):
            raise ClusterUnavailable("The hub is not reachable, try again.")

    with pytest.raises(StreamStopped) as stopped:
        await StreamSessions(Down()).register("c1")  # type: ignore[arg-type]
    assert stopped.value.message == "The hub is not reachable, try again."
