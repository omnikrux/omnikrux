"""One TCP connection's stream to a port in a pod, over Kubernetes' port-forward WebSocket.

The API server hands the stream to the kubelet, which speaks the `v4.channel.k8s.io` framing:
every binary frame starts with a channel byte. One port is forwarded per stream, so there are
two channels: 0 carries the data both ways and 1 carries the kubelet's error text. Each opens
with the port number (2 bytes, little endian), which is not data. The kubelet dials the pod's
port once per stream, so every local connection gets a stream of its own."""

import asyncio
import contextlib
import logging
from contextlib import AsyncExitStack
from typing import Self

import aiohttp
from kubernetes_asyncio.client import CoreV1Api

from omnikrux.kube.client import CloudWsApiClient
from omnikrux.kube.connections import ClusterConnections, open_kube_websocket

log = logging.getLogger(__name__)

DATA, ERROR = 0, 1
PROTOCOL = "v4.channel.k8s.io"
PORT_PREFIX = 2  # bytes of port number that open each channel
CONNECT_SECONDS = 30  # for the WebSocket handshake
CLOSE_SECONDS = 5  # for the stream to close before its transport is aborted
MAX_LOGGED = 300  # characters of the kubelet's own text kept in the server log
CLOSED = (aiohttp.WSMsgType.CLOSE, aiohttp.WSMsgType.CLOSING, aiohttp.WSMsgType.CLOSED)


class ForwardError(Exception):
    """The stream to the pod's port failed; `message` says why in plain words."""

    def __init__(self, message: str):
        super().__init__(message)
        self.message = message


def error_message(text: str, pod: str, port: int, *, cloud: bool = False) -> str:
    """Classify the failure. File and upload clusters retain kubelet details in the server log."""
    if "connection refused" in text:
        return (
            f"Nothing in pod {pod} is listening on port {port} (connection refused). "
            "Check the port number, or wait for the app in the pod to start, then connect again."
        )
    if not cloud:
        log.info(
            "port-forward to pod %s port %d failed: %s",
            pod,
            port,
            " ".join(text.split())[:MAX_LOGGED],
        )
    if "timeout" in text or "timed out" in text:
        return (
            f"Port {port} in pod {pod} didn't answer in time. "
            "Check that the app in the pod is healthy, then connect again."
        )
    return (
        f"The cluster couldn't reach port {port} in pod {pod}. "
        "Check that the pod is running and listens on that port, then connect again."
    )


class PortForwardChannel:
    """One stream to one port, opened with `open` and owning its client; `close` releases both."""

    def __init__(
        self,
        ws: aiohttp.ClientWebSocketResponse,
        resources: AsyncExitStack,
        pod: str,
        port: int,
        *,
        cloud: bool = False,
    ):
        self._ws = ws
        self._resources = resources
        self._pod = pod
        self._port = port
        self._cloud = cloud
        self._prefix = {DATA: PORT_PREFIX, ERROR: PORT_PREFIX}  # port bytes still to drop

    @classmethod
    async def open(
        cls, connections: ClusterConnections, cluster: str, namespace: str, pod: str, port: int
    ) -> Self:
        """Unknown cluster: KeyError. A refused handshake: ApiException with its status (404:
        the pod is gone)."""
        async with AsyncExitStack() as stack:
            api = await stack.enter_async_context(connections.ws_api(cluster))
            cloud = isinstance(api, CloudWsApiClient)
            connecting = await CoreV1Api(api).connect_get_namespaced_pod_portforward(
                pod,
                namespace,
                ports=port,
                _preload_content=False,
                _headers={"sec-websocket-protocol": PROTOCOL},
            )
            ws = await open_kube_websocket(
                stack,
                connecting,
                action="open the port-forward connection",
                cloud=cloud,
                timeout=CONNECT_SECONDS,
            )
            return cls(ws, stack.pop_all(), pod, port, cloud=cloud)

    def _payload(self, channel: int, data: bytes) -> bytes:
        """`data` without what is left of the channel's port prefix."""
        drop = min(self._prefix[channel], len(data))
        self._prefix[channel] -= drop
        return data[drop:]

    async def write(self, data: bytes) -> None:
        """Send bytes to the pod's port. A closed or broken stream is reported by `read`."""
        if self._ws.closed:
            return
        with contextlib.suppress(ConnectionError, aiohttp.ClientError):
            await self._ws.send_bytes(bytes([DATA]) + data)

    async def read(self) -> bytes | None:
        """The next bytes from the pod's port; None once the stream has ended. ForwardError when
        the kubelet reports an error or the stream breaks."""
        while True:
            msg = await self._ws.receive()
            if msg.type == aiohttp.WSMsgType.ERROR:
                raise ForwardError(
                    f"The connection to pod {self._pod} broke ({type(msg.data).__name__}), "
                    "most likely the network between the console and the cluster. "
                    "Connect again."
                )
            if msg.type in CLOSED:
                return None
            if msg.type not in (aiohttp.WSMsgType.BINARY, aiohttp.WSMsgType.TEXT):
                continue
            frame = msg.data if isinstance(msg.data, bytes) else msg.data.encode()
            if not frame or frame[0] not in self._prefix:
                continue  # another port's channel: there is none
            channel = frame[0]
            data = self._payload(channel, frame[1:])
            if not data:
                continue
            if channel == ERROR:
                text = data.decode("utf-8", "replace")
                raise ForwardError(error_message(text, self._pod, self._port, cloud=self._cloud))
            return data

    async def close(self) -> None:
        """Close the socket and the client; abort the transport if the API side is stuck."""
        try:
            async with asyncio.timeout(CLOSE_SECONDS):
                await self._resources.aclose()  # safe to repeat
        except TimeoutError:
            self._abort()
        except asyncio.CancelledError:
            self._abort()
            raise

    def _abort(self) -> None:
        with contextlib.suppress(AttributeError):
            self._ws._writer.transport.abort()
