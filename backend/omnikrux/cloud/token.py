"""Clouds whose only login is an API token typed into Settings (Hetzner, DigitalOcean, Cloudflare)."""

from omnikrux.cloud.adapters import (
    AccountIdentity,
    CliLoginInfo,
    ClusterAccess,
    DiscoveryResult,
)
from omnikrux.cloud.endpoints import CloudEndpoints
from omnikrux.cloud.http import CloudError, CloudHttp
from omnikrux.cloud.types import (
    AccountConfig,
    CloudClusterRef,
    CloudProvider,
    DiscoveredCluster,
)
from omnikrux.kube.tokens import TokenFetch

NO_CLUSTERS = "This cloud has no managed Kubernetes clusters to add."
# provider: (name shown, endpoint, a small read that proves the token works, lists whose ids
# are unique across the cloud, so they tell one project's token from another's)
TOKEN_CLOUDS = {
    "hetzner": (
        "Hetzner",
        "hetzner_api",
        "/locations",
        ("servers", "networks", "ssh_keys", "firewalls"),
    ),
    "digitalocean": (
        "DigitalOcean",
        "digitalocean_api",
        "/droplets?per_page=1",
        ("droplets", "volumes", "vpcs", "firewalls"),
    ),
    # the account id (checked to be hex when typed in) is the "project" the user gives
    "cloudflare": (
        "Cloudflare",
        "cloudflare_api",
        "/zones?per_page=1&account.id={project}",
        ("zones",),
    ),
}
NEEDS = {
    "digitalocean": " (it needs droplet:read, block_storage:read, vpc:read and firewall:read)",
    "cloudflare": " (it needs Zone: Read on this account)",
}


class TokenAdapter:
    def __init__(self, provider: CloudProvider, http: CloudHttp, endpoints: CloudEndpoints):
        self.provider = provider
        self._cloud, endpoint, self._probe, self._owned = TOKEN_CLOUDS[provider]
        self._base = endpoints.url(endpoint)
        self._http = http

    async def cli_login(self) -> CliLoginInfo:
        raise NotImplementedError("A token cloud has no command line login.")

    async def verify(self, account: AccountConfig) -> AccountIdentity:
        await self._get(account, self._probe.replace("{project}", account.settings["project"]))
        # The API names no project for a token, so the name the user typed is the identity.
        project = account.settings["project"]
        return AccountIdentity(
            project.casefold(), account.settings.get("name") or project, "API token"
        )

    async def _get(self, account: AccountConfig, path: str) -> dict:
        return await self._http.json(
            "GET",
            self._base + path,
            cloud=self._cloud,
            action="check the API token" + NEEDS.get(self.provider, ""),
            headers={"Authorization": f"Bearer {account.secret['token']}"},
        )

    async def fingerprint(self, account: AccountConfig) -> set[str]:
        """What this token's project owns. Empty for a project with nothing in it yet."""
        # shortcut: the first page of each list, enough to share an id with the same project
        if (
            self.provider == "cloudflare"
        ):  # the account id is its identity; a token can reach several
            return set()
        found = set()
        for what in self._owned:
            page = await self._get(account, f"/{what}?per_page=50")
            found.update(
                f"{what}/{item['id']}" for item in page.get("result") or page.get(what, [])
            )
        return found

    async def discover(self, account: AccountConfig) -> DiscoveryResult:
        await self.verify(account)  # the account's health check
        return DiscoveryResult([], [])

    async def access(self, account: AccountConfig, found: DiscoveredCluster) -> ClusterAccess:
        raise CloudError(NO_CLUSTERS)

    def token_fetch(self, account: AccountConfig, ref: CloudClusterRef) -> TokenFetch:
        raise CloudError(NO_CLUSTERS)

    async def lend(self, account: AccountConfig) -> dict:
        """The keys themselves: these clouds mint no short-lived ones. Never stored by the app."""
        lent = dict(account.secret)
        if self.provider == "cloudflare":
            lent["account_id"] = account.settings[
                "project"
            ]  # not a secret: the scan and applies need it
        return lent

    def forget(self, account_id: str) -> None:
        pass  # read when needed, nothing cached
