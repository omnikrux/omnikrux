from dataclasses import dataclass, field
from typing import Literal, Protocol

from omnikrux.cloud.dirs import CloudDirs
from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.cloud.http import CloudHttp
from omnikrux.cloud.types import AccountConfig, CloudClusterRef, CloudProvider, DiscoveredCluster
from omnikrux.kube.tokens import TokenFetch

DISCOVERY_TIMEOUT_SECONDS = 60


class PartialDiscoveryAdapter:
    """The adapter owns the check deadline so it can return completed regions on timeout."""


@dataclass(frozen=True)
class AccountIdentity:
    scope: str
    name: str
    principal: str


@dataclass
class DiscoveryResult:
    clusters: list[DiscoveredCluster]
    problems: list[str]
    # said to the person, but the list of clusters is still complete
    notes: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class ClusterAccess:
    server: str
    ca_data: str | None


@dataclass(frozen=True)
class Choice:
    value: str
    label: str


@dataclass(frozen=True)
class CliLoginInfo:
    provider: CloudProvider
    path: str
    state: Literal["found", "missing", "unreadable"]
    note: str | None
    choices: list[Choice]


class ProviderAdapter(Protocol):
    provider: CloudProvider

    async def cli_login(self) -> CliLoginInfo: ...

    async def verify(self, account: AccountConfig) -> AccountIdentity: ...

    async def discover(self, account: AccountConfig) -> DiscoveryResult: ...

    async def access(self, account: AccountConfig, found: DiscoveredCluster) -> ClusterAccess: ...

    def token_fetch(self, account: AccountConfig, ref: CloudClusterRef) -> TokenFetch: ...

    async def lend(self, account: AccountConfig) -> dict:
        """Credentials for one run of the Cloud app: short-lived, except for token clouds."""
        ...

    def forget(self, account_id: str) -> None: ...


def make_adapters(
    http: CloudHttp, endpoints: CloudEndpoints, dirs: CloudDirs, onprem_hosts: list[str] = ()
) -> dict[CloudProvider, ProviderAdapter]:
    from omnikrux.cloud.aws import AwsAdapter
    from omnikrux.cloud.azure import AzureAdapter
    from omnikrux.cloud.gcp import GcpAdapter
    from omnikrux.cloud.oci import OciAdapter
    from omnikrux.cloud.onprem import ProxmoxAdapter, VsphereAdapter
    from omnikrux.cloud.token import TokenAdapter

    return {
        "azure": AzureAdapter(http, endpoints, dirs.azure),
        "aws": AwsAdapter(endpoints, dirs.aws),
        "gcp": GcpAdapter(http, endpoints, dirs.gcloud),
        "oci": OciAdapter(http, endpoints, dirs.oci),
        "hetzner": TokenAdapter("hetzner", http, endpoints),
        "digitalocean": TokenAdapter("digitalocean", http, endpoints),
        "cloudflare": TokenAdapter("cloudflare", http, endpoints),
        "proxmox": ProxmoxAdapter(http, list(onprem_hosts)),
        "vsphere": VsphereAdapter(http, list(onprem_hosts)),
    }
