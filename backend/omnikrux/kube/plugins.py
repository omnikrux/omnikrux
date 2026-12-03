"""The kubeconfig login commands (exec plugins) OmniKrux runs. A kubeconfig chooses the command,
its arguments and its environment, so only the known cloud login tools run, by name, asked for
a token, with no argument that points them at a local file. Operators can add their own tools
with OMNIKRUX_EXEC_PLUGINS (comma separated names)."""

import os
import re
from collections.abc import Mapping
from pathlib import PureWindowsPath
from urllib.parse import urlsplit

EKS = ("eks", "get-token")
AUTHENTICATOR = ("token",)
OKE = ("ce", "cluster", "generate-token")
AWS_OPTIONS = {"--profile": "profile", "--region": "region"}
EKS_OPTIONS = {
    **AWS_OPTIONS,
    "--cluster-name": "cluster",
    "--cluster-id": "cluster",
    "--role-arn": "role",
    "--role": "role",
    "--output": "output",
}
AUTHENTICATOR_OPTIONS = {**AWS_OPTIONS, "-i": "cluster", "-r": "role"}
OCI_OPTIONS = {
    "--cluster-id": "cluster",
    "--region": "region",
    "--profile": "profile",
    "--auth": "auth",
}
# Each known tool and the words that ask it for a token.
KNOWN = {
    "aws": EKS,
    "aws-iam-authenticator": AUTHENTICATOR,
    "oci": OKE,
    "kubelogin": ("get-token",),
    "gke-gcloud-auth-plugin": (),
}
# The tools whose every argument is known: anything else is refused.
_STRICT = {"aws": EKS_OPTIONS, "aws-iam-authenticator": AUTHENTICATOR_OPTIONS, "oci": OCI_OPTIONS}
# Flag names of the other known tools that read or write local files.
_FILE_FLAGS = ("file", "cert", "cache", "config")
# Environment names a kubeconfig may not set for its login command: they load code or point
# the tool at local files (the hub sets the cloud login folders itself).
_BAD_ENV_PREFIXES = ("LD_", "DYLD_", "PYTHON")
_BAD_ENV_WORDS = ("FILE", "CERT", "CONFIG", "CREDENTIAL", "CA_BUNDLE", "HOME", "DIR")
_BAD_ENV_NAMES = {"PATH", "PATHEXT", "COMSPEC", "SHELL", "BASH_ENV", "ENV", "NODE_OPTIONS"}
# What the login command gets from the hub's own environment: enough to run, find its tools
# and reach the network; never the console's settings.
_BASE_ENV = {
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "LANG",
    "TZ",
    "TMPDIR",
    "TEMP",
    "TMP",
    "HTTP_PROXY",
    "HTTPS_PROXY",
    "NO_PROXY",
    "SSL_CERT_FILE",
    "SSL_CERT_DIR",
    "SYSTEMROOT",
    "SYSTEMDRIVE",
    "WINDIR",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "PROGRAMDATA",
    "COMSPEC",
    "PATHEXT",
}
_BASE_ENV_PREFIXES = ("LC_", "AWS_", "AZURE_", "AAD_", "CLOUDSDK_", "GOOGLE_", "OCI_")


def parse_args(
    args: list[str], names: dict[str, str], *, allow_extra: bool = False
) -> tuple[tuple[str, ...], dict[str, str]]:
    """The positional words and the known options of `args`; ValueError for an unknown flag."""
    positionals = []
    options = {}
    remaining = iter(args)
    for arg in remaining:
        flag, equals, value = arg.partition("=")
        if flag in names:
            name = names[flag]
            if not equals:
                value = next(remaining, "")
            if not value or value.startswith("-") or name in options:
                raise ValueError
            options[name] = value
        elif not allow_extra:
            if arg.startswith("-"):
                raise ValueError
            positionals.append(arg)
    return tuple(positionals), options


def plugin_name(command: str) -> str:
    return PureWindowsPath(command).name.casefold().removesuffix(".exe")


def allowed_plugins() -> set[str]:
    extra = os.environ.get("OMNIKRUX_EXEC_PLUGINS", "")
    return set(KNOWN) | {plugin_name(name.strip()) for name in extra.split(",") if name.strip()}


def refusal(exec_cfg: object, server: str) -> str | None:
    """Why this login command must not run for a cluster at `server`, in plain words that never
    quote the kubeconfig; None when it may run."""
    if not isinstance(exec_cfg, dict):
        return "Its login command settings can't be read."
    command = exec_cfg.get("command")
    if not isinstance(command, str) or not command:
        return "Its login command is missing."
    known = ", ".join(KNOWN)
    if "/" in command or "\\" in command:
        return (
            "Its login command names a program by path. OmniKrux runs only these login tools, "
            f"by name: {known}."
        )
    name = plugin_name(command)
    if name not in allowed_plugins():
        return (
            f"It signs in with a login command OmniKrux does not run. Known tools: {known}. "
            "An operator can allow another one with OMNIKRUX_EXEC_PLUGINS."
        )
    args = exec_cfg.get("args") or []
    if not isinstance(args, list) or not all(isinstance(arg, str) for arg in args):
        return "Its login command arguments can't be read."
    if name not in KNOWN:  # added by the operator: theirs to vouch for
        return None
    asks_other = f"Its {name} login command asks for something other than a token."
    if name in _STRICT:
        try:
            invoked, _ = parse_args(args, _STRICT[name])
        except ValueError:
            return asks_other
        if invoked != KNOWN[name]:
            return asks_other
    else:
        words = KNOWN[name]
        if tuple(args[: len(words)]) != words:
            return asks_other
        for arg in args:
            flag = arg.partition("=")[0].casefold()
            if flag.startswith("-") and any(word in flag for word in _FILE_FLAGS):
                return f"Its {name} login command points at local files."
    return _server_refusal(name, args, server)


# Where each tool's token may go: a kubeconfig must not send your cloud token to a server of its
# choice. shortcut: GKE and OKE clusters are reached by IP address, so their servers can't be
# checked by name; upgrade when OmniKrux can ask the cloud for the cluster's own endpoint.
_SERVERS = {
    "aws": ("EKS", (".eks.amazonaws.com", ".eks.amazonaws.com.cn")),
    "aws-iam-authenticator": ("EKS", (".eks.amazonaws.com", ".eks.amazonaws.com.cn")),
    "kubelogin": ("AKS", (".azmk8s.io",)),
}
_APP_ID = re.compile(r"[0-9a-f]{8}(-[0-9a-f]{4}){3}-[0-9a-f]{12}", re.IGNORECASE)


def _server_refusal(name: str, args: list[str], server: str) -> str | None:
    if name not in _SERVERS:
        return None
    provider, suffixes = _SERVERS[name]
    try:
        url = urlsplit(server)
        host = (url.hostname or "").rstrip(".").casefold()
    except ValueError:
        host = ""
    if url.scheme != "https" or not host.endswith(suffixes):
        return f"Its {name} login gives a token for {provider} clusters, and this server isn't one."
    if name == "kubelogin":
        try:
            _, options = parse_args(args, {"--server-id": "server"}, allow_extra=True)
        except ValueError:
            options = {}
        if not _APP_ID.fullmatch(options.get("server", "")):
            return "Its kubelogin login command must ask for a token for the cluster itself."
    return None


def env_allowed(name: str) -> bool:
    """A name a kubeconfig may set in its login command's environment."""
    if not isinstance(name, str):
        raise TypeError(name)
    upper = name.upper()
    return not (
        upper in _BAD_ENV_NAMES
        or upper.startswith(_BAD_ENV_PREFIXES)
        or any(word in upper for word in _BAD_ENV_WORDS)
    )


def base_env(environ: Mapping[str, str]) -> dict[str, str]:
    """The part of the hub's environment a login command gets."""
    return {
        name: value
        for name, value in environ.items()
        if not name.upper().startswith("OMNIKRUX_")
        and (name.upper() in _BASE_ENV or name.upper().startswith(_BASE_ENV_PREFIXES))
    }
