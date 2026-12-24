import ipaddress
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import Field, ValidationError, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from omnikrux.cloud.dirs import CloudDirs
from omnikrux.cloud.endpoints import CloudEndpoints

# Host headers the console answers to (DNS-rebinding guard). "*.localhost" allows any subdomain.
DEFAULT_ALLOWED_HOSTS = ("localhost", "127.0.0.1", "[::1]", "*.localhost")

# The apps that join the hub, each with its own join key (OMNIKRUX_JOIN_KEY_<APP>).
JOIN_KEY_APPS = (
    "kubernetes",
    "monitoring",
    "email",
    "calendar",
    "infra",
    "compliance",
    "secops",
    "assistant",
)

_PORT_RANGE = re.compile(r"^\s*(\d{1,5})\s*(?:-\s*(\d{1,5})\s*)?$")


def parse_port_range(value: str) -> range:
    """`30000-30019` (or one port, `30000`) as a range; ValueError in plain words otherwise."""
    match = _PORT_RANGE.match(value)
    if match:
        first = int(match[1])
        last = int(match[2]) if match[2] else first
        if 1 <= first <= last <= 65535:
            return range(first, last + 1)
    raise ValueError(
        "OMNIKRUX_PORT_FORWARD_PORTS must be a range of ports like 30000-30019 (each from 1 to "
        f"65535, the first no larger than the last), not {value!r}."
    )


def parse_bind_address(value: str) -> str:
    """An IPv4 or IPv6 address to listen on; ValueError in plain words otherwise."""
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        raise ValueError(
            "OMNIKRUX_PORT_FORWARD_BIND must be an IP address like 127.0.0.1 or 0.0.0.0, "
            f"not {value!r}."
        ) from None


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="OMNIKRUX_")

    data_dir: Path = Path(".omnikrux-data")
    database_url: str | None = None
    secret_key: str | None = None
    in_container: bool = False
    # Point 127.0.0.1-style kubeconfig servers at host.docker.internal. Unset: on in a container.
    # Turn off with --network host on Linux, where loopback already is the host.
    rewrite_loopback: bool | None = None
    kubeconfig: str | None = None
    static_dir: Path | None = None
    # The hub serves every app's UI bundle from <ui_root>/<app id>/ (an app never serves its own).
    ui_root: Path = Path("/app/ui")
    # OMNIKRUX_DEBUG_IMAGE: the image for debug containers and node shells.
    debug_image: str = (
        "busybox:1.36.1@sha256:73aaf090f3d85aa34ee199857f03fa3a95c8ede2ffd4cc2cdb5b94e566b11662"
    )
    # OMNIKRUX_ALLOWED_HOSTS: comma-separated; "*" turns the Host check off.
    allowed_hosts: Annotated[list[str], NoDecode] = list(DEFAULT_ALLOWED_HOSTS)
    # OMNIKRUX_APP_HOSTS: extra host names an app may be reached at (apps run at their own service
    # name; this is for the rare other setup).
    app_hosts: Annotated[list[str], NoDecode] = []
    # OMNIKRUX_ONPREM_HOSTS: host names or IPs on your own network that a Proxmox or VMware account
    # may reach, comma-separated. Public addresses need no entry.
    onprem_hosts: Annotated[list[str], NoDecode] = []
    # OMNIKRUX_PORT_FORWARD_PORTS: the local ports port-forwards listen on, first-last.
    port_forward_ports: str = "30000-30019"
    # OMNIKRUX_PORT_FORWARD_BIND: the address port-forwards listen on. 127.0.0.1 everywhere, also
    # in the container (safe with --network host); Docker's bridge publishing needs 0.0.0.0.
    port_forward_bind: str = "127.0.0.1"
    # OMNIKRUX_PORT_FORWARD_HOST: the host address compose publishes port-forwards on (127.0.0.2),
    # shown as their address when they listen on every address.
    port_forward_host: str = ""
    azure_dir: Path | None = None
    aws_dir: Path | None = None
    gcloud_dir: Path | None = None
    oci_dir: Path | None = None
    cloud_endpoints: Annotated[str | None, NoDecode] = None
    cloud_discovery_seconds: int = 600
    # OMNIKRUX_AUDIT_KEEP_DAYS: finished audit records older than this many days are deleted
    # once a day. 0: kept for ever. Set, it wins over the retention chosen in Settings; a value
    # under the floor (90 days) is raised to it.
    audit_keep_days: int | None = Field(default=None, ge=0)
    # OMNIKRUX_TRUSTED_PROXIES (hub): the addresses or networks (10.0.0.0/8) of the reverse
    # proxies in front of the hub, comma-separated. Only their X-Forwarded-Proto and
    # X-Forwarded-For count; unset, no one's do.
    trusted_proxies: Annotated[list[str], NoDecode] = []
    # OMNIKRUX_ALERT_ENGINE: false turns off OmniKrux's own alert checks (rules that run in
    # Prometheus or Loki keep running there).
    alert_engine: bool = True
    # OMNIKRUX_HELM_BINARY: the pinned Helm the monitoring installs run (the image sets it).
    # Unset: `helm` on PATH.
    helm_binary: Path | None = None
    # OMNIKRUX_CHARTS_DIR: the folder holding the pinned chart archives (the image sets it).
    charts_dir: Path | None = None
    # OMNIKRUX_JOIN_KEY (apps): this app's own key for the hub's internal routes.
    join_key: str | None = None
    # OMNIKRUX_JOIN_KEY_<APP> (hub): each app's key; the key tells the hub which app is calling.
    join_key_kubernetes: str | None = None
    join_key_monitoring: str | None = None
    join_key_email: str | None = None
    join_key_calendar: str | None = None
    join_key_infra: str | None = None
    join_key_compliance: str | None = None
    join_key_secops: str | None = None
    join_key_assistant: str | None = None
    join_key_agents: str | None = None  # optional (its own compose profile): never asked for
    # OMNIKRUX_HUB_URL (apps): where an app reaches the hub's internal port.
    hub_url: str = "http://127.0.0.1:8081"
    # OMNIKRUX_APP_URL (apps): where the hub reaches this app.
    app_url: str | None = None

    @property
    def app_join_keys(self) -> dict[str, str]:
        """Each app's join key (hub), the ones that are set."""
        keys = {
            app: getattr(self, f"join_key_{app}")
            for app in (*JOIN_KEY_APPS, "compliance", "agents")
        }
        return {app: key for app, key in keys.items() if key}

    @field_validator("allowed_hosts", "app_hosts", "onprem_hosts", "trusted_proxies", mode="before")
    @classmethod
    def _split_hosts(cls, value: object) -> object:
        if isinstance(value, str):
            return [h.strip() for h in value.split(",") if h.strip()]
        return value

    @field_validator("trusted_proxies")
    @classmethod
    def _networks(cls, value: list[str]) -> list[str]:
        for item in value:
            try:
                ipaddress.ip_network(item, strict=False)
            except ValueError:
                raise ValueError(
                    f"OMNIKRUX_TRUSTED_PROXIES takes IP addresses or networks, not {item!r}."
                ) from None
        return value

    @property
    def db_url(self) -> str:
        return self.database_url or f"sqlite+aiosqlite:///{self.data_dir}/omnikrux.db"

    @property
    def loopback_rewrite(self) -> bool:
        return self.in_container if self.rewrite_loopback is None else self.rewrite_loopback

    @property
    def forward_ports(self) -> range:
        """ValueError in plain words for a malformed range (the app refuses to start)."""
        return parse_port_range(self.port_forward_ports)

    @property
    def forward_bind(self) -> str:
        """ValueError in plain words for something that isn't an IP (the app refuses to start)."""
        return parse_bind_address(self.port_forward_bind)

    @property
    def endpoints(self) -> CloudEndpoints:
        if self.cloud_endpoints is None:
            return CloudEndpoints()
        return CloudEndpoints.from_json(self.cloud_endpoints)

    @property
    def cloud_dirs(self) -> CloudDirs:
        if self.in_container:
            defaults = CloudDirs(
                Path("/cloud/azure"), Path("/cloud/aws"), Path("/cloud/gcloud"), Path("/cloud/oci")
            )
        else:
            home = Path.home()
            gcloud_config = os.getenv("CLOUDSDK_CONFIG")
            appdata = os.getenv("APPDATA") if os.name == "nt" else None
            gcloud = Path(appdata) / "gcloud" if appdata else home / ".config" / "gcloud"
            defaults = CloudDirs(
                home / ".azure",
                home / ".aws",
                Path(gcloud_config) if gcloud_config else gcloud,
                home / ".oci",
            )
        return CloudDirs(
            self.azure_dir or defaults.azure,
            self.aws_dir or defaults.aws,
            self.gcloud_dir or defaults.gcloud,
            self.oci_dir or defaults.oci,
        )

    @property
    def kubeconfig_paths(self) -> list[Path]:
        if self.kubeconfig is None:
            default = (
                Path("/kube/config") if self.in_container else Path.home() / ".kube" / "config"
            )
            return [default]
        return [Path(p) for p in self.kubeconfig.split(os.pathsep) if p]


@lru_cache
def get_settings() -> Settings:
    return Settings()


MIN_JOIN_KEY = 32
APP_TITLES = {
    "kubernetes": "Kubernetes",
    "monitoring": "Monitoring",
    "email": "Email",
    "calendar": "Calendar",
    "infra": "Cloud",
    "compliance": "Compliance",
    "secops": "Security",
    "assistant": "OmniKrux assistant",
}
MAKE_KEY = "make each with `openssl rand -hex 32`"


def join_key_problem(settings: Settings) -> str | None:
    """Why the hub can't start with these join keys, in plain words; None when they are fine."""
    keys = settings.app_join_keys
    names = ", ".join(f"OMNIKRUX_JOIN_KEY_{app.upper()}" for app in JOIN_KEY_APPS)
    if not keys and settings.join_key:
        return (
            "each app now has its own join key. Set "
            f"{names} for the hub, and give each app its own one as OMNIKRUX_JOIN_KEY "
            f"({MAKE_KEY}). The single shared OMNIKRUX_JOIN_KEY is no longer used by the hub."
        )
    # Only the keys that are set are checked: an app without a key simply can't join (see
    # `missing_join_keys`), so the hub runs with any subset, or none.
    short = [app for app, key in keys.items() if len(key) < MIN_JOIN_KEY]
    if short:
        missing = ", ".join(f"OMNIKRUX_JOIN_KEY_{app.upper()}" for app in short)
        return f"{missing} must be set to at least {MIN_JOIN_KEY} characters ({MAKE_KEY})."
    if len(set(keys.values())) < len(keys):
        return f"every app needs a different join key: {names} must not repeat."
    return None


def missing_join_keys(settings: Settings) -> str | None:
    """One line naming the apps that have no key and so can't join; None when all have one."""
    keys = settings.app_join_keys
    apps = [a for a in JOIN_KEY_APPS if a not in keys]
    if not apps:
        return None
    titles = [APP_TITLES[a] for a in apps]
    who = titles[0] if len(titles) == 1 else ", ".join(titles[:-1]) + " and " + titles[-1]
    names = (
        " and ".join(f"OMNIKRUX_JOIN_KEY_{a.upper()}" for a in apps)
        if len(apps) < 3
        else (", ".join(f"OMNIKRUX_JOIN_KEY_{a.upper()}" for a in apps))
    )
    return f"No join key for {who}: these apps can't join until {names} are set."


def load_settings(*, join_key: bool = False) -> Settings:
    """The settings a process starts with; a bad value stops it with a plain sentence.
    `join_key`: this process is an app, which can't start without its join key (the hub checks
    its keys with `join_key_problem`)."""
    try:
        settings = get_settings()
    except ValidationError as exc:
        fields = {error["loc"] for error in exc.errors(include_input=False, include_context=False)}
        if ("trusted_proxies",) in fields:
            raise SystemExit(
                "OmniKrux can't start: OMNIKRUX_TRUSTED_PROXIES must list IP addresses or "
                "networks like 10.0.0.0/8, separated by commas."
            ) from None
        if ("cloud_discovery_seconds",) in fields:
            raise SystemExit(
                "OmniKrux can't start: OMNIKRUX_CLOUD_DISCOVERY_SECONDS must be a whole "
                "number of at least 60."
            ) from None
        raise
    if join_key and len(settings.join_key or "") < MIN_JOIN_KEY:
        raise SystemExit(
            f"OmniKrux can't start: OMNIKRUX_JOIN_KEY must be set to at least {MIN_JOIN_KEY} "
            "characters (this app's own key, the same the hub has as "
            f"OMNIKRUX_JOIN_KEY_<APP>). Set it in .env, {MAKE_KEY}."
        )
    return settings
