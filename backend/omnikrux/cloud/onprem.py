"""Clouds that run on the user's own network (Proxmox, VMware): the typed address, the
private-host allow list, trust in the server's own CA certificate, the Proxmox API token and
the vCenter session.
There is no way to skip the certificate check."""

import asyncio
import ipaddress
import ssl
from contextlib import asynccontextmanager, suppress
from functools import lru_cache
from urllib.parse import urlsplit

from omnikrux import blocked_hosts
from omnikrux.cloud.adapters import (
    AccountIdentity,
    CliLoginInfo,
    ClusterAccess,
    DiscoveryResult,
)
from omnikrux.cloud.http import CloudError, CloudHttp
from omnikrux.cloud.token import NO_CLUSTERS
from omnikrux.cloud.types import AccountConfig, CloudClusterRef, DiscoveredCluster
from omnikrux.kube.tokens import TokenFetch

# provider: the port its API listens on when the address names none
PORTS = {"proxmox": 8006, "vsphere": 443}
# the VI JSON API, in vCenter 8.0 Update 1 and later; it reads snapshots, the REST API does not
VIM = "/sdk/vim25/8.0.1.0"
TOO_OLD = "This needs vCenter 8.0 Update 1 or later, and the address of vCenter, not of a host."
BAD_ADDRESS = "Give the address as https://host or https://host:port, with nothing after it."
BAD_CERTIFICATE = "That CA certificate can't be read: paste the PEM file, from BEGIN to END."
NOT_FOUND = "OmniKrux can't find {host}. Check the address."
NOT_ALLOWED = (
    "{host} is on a private network. To let OmniKrux connect to it, add it to the "
    "OMNIKRUX_ONPREM_HOSTS setting (comma-separated) and restart OmniKrux."
)


def normalize_endpoint(text: str, default_port: int) -> str:
    """`https://Host:8006/` as `https://host:8006`; CloudError for anything else."""
    try:
        parts = urlsplit(text.strip())
        host, port = parts.hostname, parts.port or default_port
    except ValueError:
        raise CloudError(BAD_ADDRESS) from None
    plain = parts.username is None and parts.password is None
    if parts.scheme != "https" or not host or not plain or parts.path.strip("/") or parts.query:
        raise CloudError(BAD_ADDRESS)
    if parts.fragment or not all(c.isalnum() or c in ".-:" for c in host):
        raise CloudError(BAD_ADDRESS)
    return f"https://{f'[{host}]' if ':' in host else host}:{port}"


def _real(address):
    """A NAT64 address counts as global but leads to the IPv4 address inside it."""
    if address in ipaddress.ip_network("64:ff9b::/96"):
        return ipaddress.ip_address(int(address) & 0xFFFFFFFF)
    return address


async def check_host(endpoint: str, allowed: list[str]) -> None:
    """A private or loopback address is reached only when the operator listed the host; the
    link-local and cloud metadata addresses never are.

    shortcut: checked before connecting, not pinned (see blocked_hosts.is_blocked)."""
    host = urlsplit(endpoint).hostname or ""
    if await blocked_hosts.is_blocked(host):
        raise CloudError(blocked_hosts.REFUSED, code="refused_host")
    if host in {name.strip("[]").lower() for name in allowed}:
        return
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, None)
    except (OSError, UnicodeError):
        raise CloudError(NOT_FOUND.format(host=host)) from None
    addresses = [_real(ipaddress.ip_address(str(info[4][0]).split("%", 1)[0])) for info in infos]
    if not all(address.is_global for address in addresses):
        raise CloudError(NOT_ALLOWED.format(host=host), code="refused_host")


@lru_cache(maxsize=32)  # one context per certificate, so connections are reused
def ssl_context(ca_pem: str | None) -> ssl.SSLContext:
    """Trusts only the given CA; the system's authorities when none is given."""
    if not ca_pem:
        return ssl.create_default_context()
    try:
        return ssl.create_default_context(cadata=ca_pem)
    except (ssl.SSLError, ValueError):
        raise CloudError(BAD_CERTIFICATE) from None


def proxmox_headers(token: str) -> dict[str, str]:
    """`token` is `user@realm!name=secret`."""
    return {"Authorization": f"PVEAPIToken={token}"}


@asynccontextmanager
async def vsphere_session(http: CloudHttp, lent: dict, action: str = "sign in"):
    """One vCenter session, logged out at the end: vCenter allows only so many at a time.
    Yields `call(method, path, action, body=None)`, the path as `Type/id/Method`."""
    base = f"{lent['endpoint']}{VIM}"
    context = ssl_context(lent.get("ca_cert"))
    login = {"userName": lent["username"], "password": lent["password"]}
    try:
        _, headers = await http.vim(
            "POST",
            f"{base}/SessionManager/SessionManager/Login",
            action=action,
            json_body=login,
            ssl=context,
        )
    except CloudError as exc:
        if exc.status == 404:
            raise CloudError(TOO_OLD, status=404) from None
        raise
    session = headers.get("vmware-api-session-id")
    if not session:
        raise CloudError(TOO_OLD)
    token = {"vmware-api-session-id": session}

    async def call(method: str, path: str, action: str, body: object = None):
        payload, _ = await http.vim(
            method,
            f"{base}/{path}",
            action=action,
            headers=token,
            json_body=body,
            ssl=context,
        )
        return payload

    try:
        yield call
    finally:
        with suppress(CloudError):  # it expires on its own
            await call("POST", "SessionManager/SessionManager/Logout", "sign out")


class VsphereAdapter:
    """A vCenter user and password. There is no cluster to discover."""

    provider = "vsphere"

    def __init__(self, http: CloudHttp, allowed: list[str]) -> None:
        self._http = http
        self._allowed = allowed

    async def cli_login(self) -> CliLoginInfo:
        raise NotImplementedError("vCenter has no command line login.")

    async def verify(self, account: AccountConfig) -> AccountIdentity:
        settings = account.settings
        endpoint = normalize_endpoint(settings["endpoint"], PORTS["vsphere"])
        settings["endpoint"] = endpoint  # one spelling: it is the account's identity
        ca = (settings.get("ca_cert") or "").strip() or None
        if ca:
            settings["ca_cert"] = ca
        ssl_context(ca)  # a certificate that can't be read is said before anything connects
        await check_host(endpoint, self._allowed)
        async with vsphere_session(self._http, self._login(account)):
            pass
        scope = endpoint.removeprefix("https://").removesuffix(":443")
        return AccountIdentity(scope, settings.get("name") or scope, settings["username"])

    def _login(self, account: AccountConfig) -> dict:
        settings = account.settings
        return {
            "endpoint": settings["endpoint"],
            "username": settings["username"],
            "password": account.secret["password"],
            "ca_cert": settings.get("ca_cert"),
        }

    async def fingerprint(self, account: AccountConfig) -> set[str]:
        return set()

    async def discover(self, account: AccountConfig) -> DiscoveryResult:
        await self.verify(account)  # the account's health check
        return DiscoveryResult([], [])

    async def access(self, account: AccountConfig, found: DiscoveredCluster) -> ClusterAccess:
        raise CloudError(NO_CLUSTERS)

    def token_fetch(self, account: AccountConfig, ref: CloudClusterRef) -> TokenFetch:
        raise CloudError(NO_CLUSTERS)

    async def lend(self, account: AccountConfig) -> dict:
        # asked at every lend: taking a host off the list cuts its account off
        await check_host(account.settings["endpoint"], self._allowed)
        return self._login(account)

    def forget(self, account_id: str) -> None:
        pass  # read when needed, nothing cached


class ProxmoxAdapter:
    provider = "proxmox"

    def __init__(self, http: CloudHttp, allowed: list[str]) -> None:
        self._http = http
        self._allowed = allowed

    async def cli_login(self) -> CliLoginInfo:
        raise NotImplementedError("Proxmox has no command line login.")

    async def verify(self, account: AccountConfig) -> AccountIdentity:
        settings = account.settings
        endpoint = normalize_endpoint(settings["endpoint"], PORTS["proxmox"])
        settings["endpoint"] = endpoint  # one spelling: it is the account's identity
        ca = (settings.get("ca_cert") or "").strip() or None
        if ca:
            settings["ca_cert"] = ca
        context = ssl_context(ca)
        await check_host(endpoint, self._allowed)
        await self._http.json(
            "GET",
            f"{endpoint}/api2/json/version",
            cloud="Proxmox",
            action="check the API token",
            headers=proxmox_headers(f"{settings['token_id']}={account.secret['token']}"),
            ssl=context,
        )
        # shortcut: one cluster under two names counts twice; compare cluster names if that happens
        scope = endpoint.removeprefix("https://")
        return AccountIdentity(scope, settings.get("name") or scope, settings["token_id"])

    async def fingerprint(self, account: AccountConfig) -> set[str]:
        return set()

    async def discover(self, account: AccountConfig) -> DiscoveryResult:
        await self.verify(account)  # the account's health check
        return DiscoveryResult([], [])

    async def access(self, account: AccountConfig, found: DiscoveredCluster) -> ClusterAccess:
        raise CloudError(NO_CLUSTERS)

    def token_fetch(self, account: AccountConfig, ref: CloudClusterRef) -> TokenFetch:
        raise CloudError(NO_CLUSTERS)

    async def lend(self, account: AccountConfig) -> dict:
        settings = account.settings
        # asked at every lend: taking a host off the list cuts its account off
        await check_host(settings["endpoint"], self._allowed)
        return {
            "endpoint": settings["endpoint"],
            "token": f"{settings['token_id']}={account.secret['token']}",
            "ca_cert": settings.get("ca_cert"),
        }

    def forget(self, account_id: str) -> None:
        pass  # read when needed, nothing cached
