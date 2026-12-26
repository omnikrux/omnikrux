"""The hub: the one published port, the shell, the clusters, cloud accounts, settings and audit.

It forwards each app's paths to the app's own process (`omnikrux.hub.proxy`) and lends apps
what they need to reach a cluster themselves (`omnikrux.hub.internal`). It imports no app."""

HUB_VERSION = "0.3.0"
PUBLIC_PORT = 8080
INTERNAL_PORT = 8081

# The apps OmniKrux knows, in the order the shell lists them.
KNOWN_APPS = {
    "kubernetes": "Kubernetes",
    "monitoring": "Monitoring",
    "email": "Email",
    "calendar": "Calendar",
    "infra": "Cloud",
    "compliance": "Compliance",
    "secops": "Security",
    "assistant": "OmniKrux assistant",
    "agents": "Agent terminal",
}
# Apps for OmniKrux administrators only: no grants of their own (an admin on OmniKrux opens them),
# never offered as a role, and not listed as missing while their compose profile is off.
ADMIN_APPS = {"agents"}

# What each app may ask of accounts and which browser paths it may serve; a heartbeat outside
# these is refused, so a compromised app can't borrow or route what isn't its own.
APP_NEEDS = {
    "kubernetes": set(),
    "monitoring": set(),
    "email": {"mail.read", "mail.send", "calendar"},
    "calendar": {"calendar"},
    "infra": set(),
    "compliance": set(),
    "secops": set(),
    "assistant": set(),
    "agents": set(),
}
APP_PREFIXES = {
    "kubernetes": (
        "/api/watch",
        "/api/resources",
        "/api/kinds",
        "/api/logs",
        "/api/exec",
        "/api/actions",
        "/api/metrics",
        "/api/port-forwards",
        "/api/clusters/*/",
        "/api/kubernetes",  # its assistant pack (`appkit_assistant.pack_path`)
    ),
    "monitoring": ("/api/monitoring", "/api/actions/monitoring-"),
    "email": ("/api/email",),
    "calendar": ("/api/calendar",),
    "infra": ("/api/infra",),
    "compliance": ("/api/compliance",),
    "secops": ("/api/secops",),
    "assistant": ("/api/assistant",),
    "agents": ("/api/agents",),
}
# What each app answers when the hub asks for a person (`omnikrux.hub.across`, the X71 contract).
# Static, so an app that is down still counts and shows as not answered, never as having nothing.
# shortcut: known apps only, add a heartbeat field when a third party app wants to share.
APP_SHARES = {
    "kubernetes": {"attention", "search", "related"},
    "monitoring": {"attention", "related"},
    "email": {"search", "attention"},
    "calendar": {"attention", "agenda", "search", "related", "work"},
    "infra": {"attention", "related"},
    "compliance": {"attention", "agenda", "search", "related", "work"},
    "secops": {"attention", "search", "related", "work"},
    "assistant": {"attention"},
    "agents": set(),
}


def grant_app(app_id: str) -> str:
    """The app whose grants open `app_id`: OmniKrux itself for an admin-only app."""
    return "omnikrux" if app_id in ADMIN_APPS else app_id


# The apps the hub lends cloud credentials to (`/internal/cloud/...`).
CLOUD_APPS = {"infra"}

# Browser paths only the hub answers; no app may claim them.
HUB_PATHS = (
    "/api/health",
    "/api/hub",
    "/api/clusters",
    "/api/cloud",
    "/api/settings",
    "/api/audit",
    "/api/changes",
)
# An app may serve paths below one cluster by declaring "/api/clusters/*/<name>" ("*": any one
# path segment, the cluster id), except the hub's own ones below a cluster.
CLUSTER_SCOPED = "/api/clusters/*/"
HUB_CLUSTER_PATHS = ("retry", "uses")


def prefix_matches(prefix: str, path: str) -> bool:
    """`path` starts with `prefix`, where a `*` segment of the prefix stands for any one segment."""
    if "*" not in prefix:
        return path.startswith(prefix)
    *whole, last = prefix.split("/")
    have = path.split("/")
    return (
        len(have) > len(whole)
        and all(w == h or (w == "*" and h != "") for w, h in zip(whole, have, strict=False))
        and have[len(whole)].startswith(last)
    )


def version_key(version: str) -> tuple[int, ...]:
    """`1.10.0` sorts after `1.9.0`; anything after a `-` or `+` is ignored."""
    core = version.split("-", 1)[0].split("+", 1)[0]
    return tuple(int(part) for part in core.split("."))
