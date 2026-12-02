"""The hub: the one published port, the shell, the clusters, cloud accounts, settings and audit.

It forwards each app's paths to the app's own process (`omnikrux.hub.proxy`) and lends apps
what they need to reach a cluster themselves (`omnikrux.hub.internal`). It imports no app."""

HUB_VERSION = "0.1.0"
PUBLIC_PORT = 8080
INTERNAL_PORT = 8081

# The apps OmniKrux knows, in the order the shell lists them.
KNOWN_APPS = {"kubernetes": "Kubernetes", "monitoring": "Monitoring"}

# Browser paths only the hub answers; no app may claim them.
HUB_PATHS = (
    "/api/health",
    "/api/hub",
    "/api/clusters",
    "/api/cloud",
    "/api/settings",
    "/api/audit",
)


def version_key(version: str) -> tuple[int, ...]:
    """`1.10.0` sorts after `1.9.0`; anything after a `-` or `+` is ignored."""
    core = version.split("-", 1)[0].split("+", 1)[0]
    return tuple(int(part) for part in core.split("."))
