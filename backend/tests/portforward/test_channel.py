"""PortForwardChannel against the fake API's port-forward WebSocket."""

import asyncio
import logging

import pytest
from aiohttp import web
from kubernetes_asyncio.client.exceptions import ApiException

from omnikrux.kube.connections import ClusterConnections
from omnikrux.portforward.channel import ForwardError, PortForwardChannel
from tests.fakekube import kubeconfig_for, status_body
from tests.portforward.conftest import SECONDS, until

REFUSED = (
    "Nothing in pod web-1 is listening on port 8080 (connection refused). "
    "Check the port number, or wait for the app in the pod to start, then connect again."
)

# What the kubelet's error channel says when nothing in the pod listens on the port.
KUBELET_REFUSED = (
    "error forwarding port 8080 to pod 3f1c, uid : failed to execute portforward in network "
    'namespace "/var/run/netns/cni-1": failed to connect to localhost:8080 inside namespace '
    '"3f1c", IPv4: dial tcp4 127.0.0.1:8080: connect: connection refused IPv6 dial tcp6 '
    "[::1]:8080: connect: connection refused "
)


class OneCluster:
    def __init__(self, fake):
        self.fake = fake

    async def get_kubeconfig(self, cluster_id: str) -> dict:
        if cluster_id != "c1":
            raise KeyError(cluster_id)
        return kubeconfig_for(self.fake)


def open_channel(fake, pod: str = "web-1", port: int = 8080, cluster: str = "c1"):
    connections = ClusterConnections(OneCluster(fake))
    return PortForwardChannel.open(connections, cluster, "demo", pod, port)


async def test_channel_strips_port_prefix_and_relays(fake_api):
    channel = await open_channel(fake_api)
    try:
        # Each channel opens with 8080 as two bytes (b"\x90\x1f"): never part of the data.
        await channel.write(b"hello")
        assert await asyncio.wait_for(channel.read(), SECONDS) == b"hello"
        await channel.write(b"again")
        assert await asyncio.wait_for(channel.read(), SECONDS) == b"again"
    finally:
        await channel.close()
    assert fake_api.forwards == [
        {"namespace": "demo", "pod": "web-1", "ports": [8080], "protocol": "v4.channel.k8s.io"}
    ]
    await until(lambda: fake_api.forwards_open == 0)
    await channel.close()  # safe to repeat


async def test_channel_error_frame_plain(fake_api):
    fake_api.forward_fail = KUBELET_REFUSED
    channel = await open_channel(fake_api)
    try:
        with pytest.raises(ForwardError) as refused:
            await asyncio.wait_for(channel.read(), SECONDS)
    finally:
        await channel.close()
    assert refused.value.message == REFUSED

    async def message_for(text: str) -> str:
        fake_api.forward_fail = text
        channel = await open_channel(fake_api)
        try:
            with pytest.raises(ForwardError) as failed:
                await asyncio.wait_for(channel.read(), SECONDS)
        finally:
            await channel.close()
        return failed.value.message

    assert await message_for("dial tcp4 127.0.0.1:8080: i/o timeout") == (
        "Port 8080 in pod web-1 didn't answer in time. "
        "Check that the app in the pod is healthy, then connect again."
    )
    # Anything else: cause and next step, never the kubelet's raw text.
    assert await message_for('failed to execute portforward in network namespace "/x"') == (
        "The cluster couldn't reach port 8080 in pod web-1. "
        "Check that the pod is running and listens on that port, then connect again."
    )


async def test_channel_open_refused_for_missing_pod_or_cluster(fake_api):
    with pytest.raises(ApiException) as missing:
        await open_channel(fake_api, pod="gone")
    assert missing.value.status == 404
    with pytest.raises(KeyError):
        await open_channel(fake_api, cluster="other")


@pytest.mark.parametrize("result", ["data", "handshake", "error-frame"])
async def test_cloud_port_forward_errors_hide_echoed_bearer(
    result, cloud_cluster, fake_api, monkeypatch, caplog
):
    app, cluster, _ = cloud_cluster
    host = "private-forward-api.example.test"
    tokens = []
    route = fake_api._route

    async def forward(request):
        if request.path.endswith("/portforward"):
            bearer = request.headers["Authorization"]
            assert bearer.startswith("Bearer ")
            tokens.append(bearer.removeprefix("Bearer "))
            message = f"https://{host} refused {bearer}"
            if result == "handshake":
                return web.json_response(status_body(422, "Invalid", message), status=422)
            if result == "error-frame":
                fake_api.forward_fail = message
        return await route(request)

    monkeypatch.setattr(fake_api, "_route", forward)

    async def open_cloud():
        return await PortForwardChannel.open(
            app.state.connections, cluster.id, "demo", "web-1", 8080
        )

    with caplog.at_level(logging.DEBUG):
        if result == "handshake":
            with pytest.raises(ApiException) as exc_info:
                await open_cloud()
            assert exc_info.value.status == 422
            assert exc_info.value.__cause__ is None
            published = str(exc_info.value)
        else:
            channel = await open_cloud()
            try:
                if result == "error-frame":
                    with pytest.raises(ForwardError) as exc_info:
                        await asyncio.wait_for(channel.read(), SECONDS)
                    published = exc_info.value.message
                else:
                    await channel.write(b"workload bytes")
                    assert await asyncio.wait_for(channel.read(), SECONDS) == b"workload bytes"
                    published = ""
            finally:
                await channel.close()

    assert tokens
    for sensitive in [*tokens, host]:
        assert sensitive not in published
        assert sensitive not in caplog.text


async def test_close_gives_up_on_a_stuck_stream_and_aborts_the_transport(monkeypatch):
    from contextlib import AsyncExitStack

    from omnikrux.portforward import channel as channel_module

    monkeypatch.setattr(channel_module, "CLOSE_SECONDS", 0.05)
    aborted = []

    class Transport:
        def abort(self):
            aborted.append(True)

    class Ws:
        class _writer:  # noqa: N801
            transport = Transport()

    async def never():
        await asyncio.sleep(60)

    stack = AsyncExitStack()
    stack.push_async_callback(never)
    stuck = PortForwardChannel(Ws(), stack, "web-1", 8080)  # type: ignore[arg-type]
    await asyncio.wait_for(stuck.close(), 2)
    assert aborted == [True]
