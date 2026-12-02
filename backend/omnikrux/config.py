import ipaddress
import os
import re
from functools import lru_cache
from pathlib import Path
from typing import Annotated

from pydantic import ValidationError, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from omnikrux.cloud.dirs import CloudDirs
from omnikrux.cloud.endpoints import CloudEndpoints

# Host headers the console answers to (DNS-rebinding guard). "*.localhost" allows any subdomain.
DEFAULT_ALLOWED_HOSTS = ("localhost", "127.0.0.1", "[::1]", "*.localhost")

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
    # OMNIKRUX_DEBUG_IMAGE: the image for debug containers and node shells.
    debug_image: str = "busybox:1.36"
    # OMNIKRUX_ALLOWED_HOSTS: comma-separated; "*" turns the Host check off.
    allowed_hosts: Annotated[list[str], NoDecode] = list(DEFAULT_ALLOWED_HOSTS)
    # OMNIKRUX_PORT_FORWARD_PORTS: the local ports port-forwards listen on, first-last.
    port_forward_ports: str = "30000-30019"
    # OMNIKRUX_PORT_FORWARD_BIND: the address port-forwards listen on. 127.0.0.1 everywhere, also
    # in the container (safe with --network host); Docker's bridge publishing needs 0.0.0.0.
    port_forward_bind: str = "127.0.0.1"
    azure_dir: Path | None = None
    aws_dir: Path | None = None
    gcloud_dir: Path | None = None
    oci_dir: Path | None = None
    cloud_endpoints: Annotated[str | None, NoDecode] = None
    cloud_discovery_seconds: int = 600
    # OMNIKRUX_ALERT_ENGINE: false turns off OmniKrux's own alert checks (rules that run in
    # Prometheus or Loki keep running there).
    alert_engine: bool = True
    # OMNIKRUX_HELM_BINARY: the pinned Helm the monitoring installs run (the image sets it).
    # Unset: `helm` on PATH.
    helm_binary: Path | None = None
    # OMNIKRUX_CHARTS_DIR: the folder holding the pinned chart archives (the image sets it).
    charts_dir: Path | None = None
    # OMNIKRUX_JOIN_KEY: the shared key the hub and its apps use on their internal routes.
    join_key: str | None = None
    # OMNIKRUX_HUB_URL (apps): where an app reaches the hub's internal port.
    hub_url: str = "http://127.0.0.1:8081"
    # OMNIKRUX_APP_URL (apps): where the hub reaches this app.
    app_url: str | None = None

    @field_validator("allowed_hosts", mode="before")
    @classmethod
    def _split_hosts(cls, value: object) -> object:
        if isinstance(value, str):
            return [h.strip() for h in value.split(",") if h.strip()]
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


def load_settings(*, join_key: bool = False) -> Settings:
    """The settings a process starts with; a bad value stops it with a plain sentence.
    `join_key`: this process is the hub or an app, which can't start without the join key."""
    try:
        settings = get_settings()
    except ValidationError as exc:
        fields = {error["loc"] for error in exc.errors(include_input=False, include_context=False)}
        if ("cloud_discovery_seconds",) in fields:
            raise SystemExit(
                "OmniKrux can't start: OMNIKRUX_CLOUD_DISCOVERY_SECONDS must be a whole "
                "number of at least 60."
            ) from None
        raise
    if join_key and len(settings.join_key or "") < MIN_JOIN_KEY:
        raise SystemExit(
            f"OmniKrux can't start: OMNIKRUX_JOIN_KEY must be set to at least {MIN_JOIN_KEY} "
            "characters, the same for the hub and every app (make one with "
            "`openssl rand -hex 32`)."
        )
    return settings
