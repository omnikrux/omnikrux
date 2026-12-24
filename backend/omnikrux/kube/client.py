from base64 import b64encode
from collections.abc import AsyncIterator
from contextlib import contextmanager
from copy import deepcopy
from dataclasses import dataclass
from urllib.parse import urlsplit

import aiohttp
from aiohttp.http_exceptions import HttpProcessingError
from kubernetes_asyncio import client, config
from kubernetes_asyncio.client.exceptions import ApiException
from kubernetes_asyncio.client.rest import RESTResponse
from kubernetes_asyncio.stream import WsApiClient

from omnikrux.kube.safe_status import MAX_STATUS_BYTES, safe_status_body
from omnikrux.kube.tokens import (
    CachedToken,
    CloudAnswerLost,
    CloudClusterUnavailable,
    CloudTokenSource,
    ClusterUnavailable,
    ExecPluginToken,
    RunPlugin,
    TokenSource,
    UnsupportedPluginOutput,
    reject_token,
    require_live_token,
    utcnow,
)

__all__ = ["ClusterUnavailable", "build_configuration", "make_api_client", "make_ws_api_client"]

# Ping every WebSocket stream (exec) this often: proxies and load balancers in front of managed
# API servers drop idle connections, and a missing pong ends the stream as an error.
WS_HEARTBEAT_SECONDS = 30

_CONNECTION_FAILED = "The connection to the cluster failed. Check the network, then try again."


def _disable_redirects(session: aiohttp.ClientSession) -> None:
    request = session.request

    def without_redirects(method, url, **kwargs):
        # The WebSocket upgrade uses the same session request entry point.
        kwargs["allow_redirects"] = False
        return request(method, url, **kwargs)

    session.request = without_redirects


@contextmanager
def _cloud_transport_errors():
    try:
        yield
    except TimeoutError:
        raise TimeoutError("The cluster did not answer.") from None
    except aiohttp.ClientConnectorError:  # never connected: nothing was sent
        raise CloudClusterUnavailable(_CONNECTION_FAILED) from None
    except (aiohttp.ClientError, HttpProcessingError):
        raise CloudAnswerLost(_CONNECTION_FAILED) from None


@dataclass(frozen=True)
class _CloudContent:
    stream: aiohttp.StreamReader

    async def iter_any(self) -> AsyncIterator[bytes]:
        with _cloud_transport_errors():
            async for chunk in self.stream.iter_any():
                yield chunk

    async def readany(self) -> bytes:
        with _cloud_transport_errors():
            return await self.stream.readany()


class _CloudResponse:
    """Read a successful raw response with the cloud transport's diagnostic policy."""

    def __init__(self, response: aiohttp.ClientResponse) -> None:
        self._response = response
        self.status = response.status
        self.reason = response.reason
        self.content = _CloudContent(response.content)

    async def read(self) -> bytes:
        with _cloud_transport_errors():
            return await self._response.read()

    def release(self) -> None:
        self._response.release()

    def close(self) -> None:
        self._response.close()


@dataclass(frozen=True)
class _CloudErrorResponse:
    """The raw callers retain the HTTP status and the reduced Status body (safe_status), and can
    release the already closed response."""

    status: int
    body: bytes = b""
    reason: str = "The cluster refused the request."

    async def read(self) -> bytes:
        return self.body

    def release(self) -> None:
        pass

    close = release


class CloudApiClient(client.ApiClient):
    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        _disable_redirects(self.rest_client.pool_manager)

    async def request(self, method, url, *, _preload_content=True, **kwargs):
        # The generated transport logs preloaded bodies before it checks the status.
        with _cloud_transport_errors():
            response = await super().request(method, url, _preload_content=False, **kwargs)
            if not 200 <= response.status < 300:
                try:
                    body = await self._safe_body(response)
                finally:
                    response.release()
                failure = _CloudErrorResponse(response.status, body)
                if not _preload_content:
                    return failure
                error = ApiException(status=failure.status, reason=failure.reason)
                error.body = body  # ApiClient decodes exception bodies before handing them back.
                raise error
            if not _preload_content:
                return _CloudResponse(response)
            try:
                return RESTResponse(response, await response.read())
            finally:
                response.release()

    async def _safe_body(self, response: aiohttp.ClientResponse) -> bytes:
        """The error's Status without the token this client sent or the cluster's address."""
        raw = b""
        while len(raw) < MAX_STATUS_BYTES and (chunk := await response.content.read(16384)):
            raw += chunk
        configuration = self.configuration
        secrets = [v for v in configuration.api_key.values() if isinstance(v, str)]
        hosts = [urlsplit(configuration.host or "").hostname, configuration.tls_server_name]
        return safe_status_body(raw, secrets=secrets, hosts=[h for h in hosts if h])


class CloudWsApiClient(WsApiClient):
    """A streaming client whose callers use safe cloud error diagnostics."""

    def __init__(self, **kwargs):
        super().__init__(**kwargs)
        _disable_redirects(self.rest_client.pool_manager)


def kubeconfig_user(kubeconfig: dict) -> dict:
    users = kubeconfig.get("users") or []
    active = kubeconfig.get("current-context")
    for entry in kubeconfig.get("contexts") or []:
        if entry.get("name") == active:
            name = (entry.get("context") or {}).get("user")
            return next((u.get("user") or {} for u in users if u.get("name") == name), {})
    return (users[0].get("user") or {}) if users else {}


def kubeconfig_server(kubeconfig: dict) -> str:
    """The API server address of the kubeconfig's current context."""
    clusters = kubeconfig.get("clusters") or []
    active = kubeconfig.get("current-context")
    name = next(
        (
            (entry.get("context") or {}).get("cluster")
            for entry in kubeconfig.get("contexts") or []
            if entry.get("name") == active
        ),
        None,
    )
    cluster = next((c for c in clusters if c.get("name") == name), clusters[0] if clusters else {})
    return str((cluster.get("cluster") or {}).get("server") or "")


def without_login(kubeconfig: dict) -> tuple[dict, dict]:
    """A copy without the user's own login (a bearer token replaces it), and its user entry."""
    kubeconfig = deepcopy(kubeconfig)
    user = kubeconfig_user(kubeconfig)  # read first: an emptied entry reads as a new dict
    for key in ("exec", "token", "tokenFile", "auth-provider", "username", "password"):
        user.pop(key, None)
    return kubeconfig, user


async def build_configuration(
    kubeconfig: dict, *, token: TokenSource | None = None
) -> client.Configuration:
    """The client Configuration for a kubeconfig; every client the console builds starts here."""
    exec_cfg = kubeconfig_user(kubeconfig).get("exec")
    if token is None and isinstance(exec_cfg, dict):
        token = CachedToken(ExecPluginToken(RunPlugin(exec_cfg)))

    async def refresh(configuration: client.Configuration) -> None:
        assert token is not None
        credential = await token()
        require_live_token(credential, utcnow())
        configuration.api_key["BearerToken"] = credential.value

    configuration = type.__call__(client.Configuration)  # not the process-wide default
    if token is not None:
        kubeconfig, user = without_login(kubeconfig)
        try:
            await refresh(configuration)
        except UnsupportedPluginOutput as credentials:
            # Let the loader materialize the TLS credentials from the successful exec response.
            # Running exec again through the loader could expose the plugin's stderr on failure.
            user["client-certificate-data"] = b64encode(credentials.certificate.encode()).decode()
            user["client-key-data"] = b64encode(credentials.key.encode()).decode()
        else:
            configuration.api_key_prefix["BearerToken"] = "Bearer"
            configuration.refresh_api_key_hook = refresh
    await config.load_kube_config_from_dict(
        config_dict=kubeconfig, client_configuration=configuration
    )
    clusters = kubeconfig.get("clusters") or []
    tls_server_name = (
        ((clusters[0].get("cluster") or {}).get("tls-server-name")) if clusters else None
    )
    if tls_server_name and not configuration.tls_server_name:
        configuration.tls_server_name = tls_server_name
    return configuration


def _reject_on_401(api: client.ApiClient, token: TokenSource | None) -> None:
    """A 401 answer drops the token it was sent with from the token's cache (once), so the next
    request signs in again instead of reusing a token the cluster no longer accepts."""
    if token is None:
        return
    rest = api.rest_client
    request = rest.request

    async def checked(method, url, *args, **kwargs):
        sent = api.configuration.api_key.get("BearerToken")
        try:
            response = await request(method, url, *args, **kwargs)
        except ApiException as exc:
            if exc.status == 401 and sent:
                reject_token(token, sent)
            raise
        if getattr(response, "status", None) == 401 and sent:
            reject_token(token, sent)
        return response

    rest.request = checked


async def make_api_client(
    kubeconfig: dict, *, token: TokenSource | None = None
) -> client.ApiClient:
    api_type = CloudApiClient if isinstance(token, CloudTokenSource) else client.ApiClient
    api = api_type(configuration=await build_configuration(kubeconfig, token=token))
    _reject_on_401(api, token)
    return api


async def make_ws_api_client(kubeconfig: dict, *, token: TokenSource | None = None) -> WsApiClient:
    configuration = await build_configuration(kubeconfig, token=token)
    api_type = CloudWsApiClient if isinstance(token, CloudTokenSource) else WsApiClient
    api = api_type(configuration=configuration, heartbeat=WS_HEARTBEAT_SECONDS)
    _reject_on_401(api, token)
    if token is not None:
        # WsApiClient bypasses REST. Observe the HTTP upgrade response before aiohttp
        # validates it, retaining aiohttp's own awaitable/context-manager lifecycle.
        async def on_upgrade_response(session, context, params):
            response = params.response
            if response.status == 401:
                headers = response.request_info.headers
                if headers.get("Upgrade", "").lower() == "websocket":
                    scheme, _, value = headers.get("Authorization", "").partition(" ")
                    if scheme.lower() == "bearer" and value:
                        reject_token(token, value)

        trace = aiohttp.TraceConfig()
        trace.on_request_end.append(on_upgrade_response)
        trace.freeze()
        api.rest_client.pool_manager.trace_configs.append(trace)
    if configuration.tls_server_name:
        # kubernetes_asyncio sets the certificate name on plain requests but not on WebSocket
        # ones, so a rewritten loopback server (kind in the container) would fail verification.
        session = api.rest_client.pool_manager
        ws_connect = session.ws_connect

        def ws_connect_as(url, **kwargs):
            return ws_connect(url, server_hostname=configuration.tls_server_name, **kwargs)

        session.ws_connect = ws_connect_as
    return api
