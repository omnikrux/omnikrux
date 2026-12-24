"""The kubeconfig login commands (exec plugins) OmniKrux runs. A kubeconfig chooses the command,
its arguments and its environment, so only the known cloud login tools run, by name, asked for
a token, with no argument that points them at a local file. Operators can add their own tools
with OMNIKRUX_EXEC_PLUGINS (comma separated names)."""

import os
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
# kubelogin: the flags `kubelogin convert-kubeconfig` writes, with and without a value. Others can
# send the hub's Azure login elsewhere (--authority-host) or name local files.
_KUBELOGIN_VALUES = {
    "-l", "--login", "-e", "--environment", "-t", "--tenant-id", "--server-id", "--client-id",
    "--client-secret", "--login-hint", "--username", "--password", "--identity-resource-id", "--pop-claims",
    "--subscription",
}  # fmt: skip
_KUBELOGIN_SWITCHES = {"--legacy", "--pop-enabled", "--disable-environment-override"}
# Environment names a tool the operator added may not get from a kubeconfig: they load code or
# point the tool at local files.
_BAD_ENV_PREFIXES = ("LD_", "DYLD_", "PYTHON")
_BAD_ENV_WORDS = ("FILE", "CERT", "CONFIG", "CREDENTIAL", "CA_BUNDLE", "HOME", "DIR")
_BAD_ENV_NAMES = {"PATH", "PATHEXT", "COMSPEC", "SHELL", "BASH_ENV", "ENV", "NODE_OPTIONS"}
# The only environment names a kubeconfig may set for its login command (the others can send the
# tool's own login calls elsewhere or load code); the hub sets the cloud login folders itself.
_ENV_ALLOWED = {
    "aws": {"AWS_PROFILE", "AWS_REGION", "AWS_DEFAULT_REGION", "AWS_STS_REGIONAL_ENDPOINTS"},
    "aws-iam-authenticator": {
        "AWS_PROFILE",
        "AWS_REGION",
        "AWS_DEFAULT_REGION",
        "AWS_STS_REGIONAL_ENDPOINTS",
    },
    "kubelogin": {
        "AZURE_CLIENT_ID",
        "AZURE_TENANT_ID",
        "AZURE_CLIENT_SECRET",
        "AAD_SERVICE_PRINCIPAL_CLIENT_ID",
        "AAD_SERVICE_PRINCIPAL_CLIENT_SECRET",
    },
}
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
        if name == "kubelogin" and not _only_known_flags(args[len(words) :]):
            return asks_other
        for arg in args:
            flag = arg.partition("=")[0].casefold()
            if flag.startswith("-") and any(word in flag for word in _FILE_FLAGS):
                return f"Its {name} login command points at local files."
    return _server_refusal(name, args, server)


def _only_known_flags(args: list[str]) -> bool:
    """Read as kubelogin reads them: a flag that takes a value takes the next word, whatever it is."""
    remaining = iter(args)
    for arg in remaining:
        flag, equals, _ = arg.partition("=")
        if flag in _KUBELOGIN_VALUES:
            if not equals:
                next(remaining, None)
        elif flag not in _KUBELOGIN_SWITCHES:
            return False
    return True


# Where each tool's token may go: a kubeconfig must not send your cloud token to a server of its
# choice. GKE and OKE clusters are reached by IP address, so their servers can't be
# checked by name: a pasted kubeconfig may not use them (clusters/kubeconfig.py), add those
# clusters through a cloud account. EKS: the cluster name can't be matched to the endpoint (its
# host label is a hash), a known limit; the name is shown at import.
_SERVERS = {
    "aws": ("EKS", (".eks.amazonaws.com", ".eks.amazonaws.com.cn")),
    "aws-iam-authenticator": ("EKS", (".eks.amazonaws.com", ".eks.amazonaws.com.cn")),
    "kubelogin": ("AKS", (".azmk8s.io",)),
}
_AKS_SERVER_ID = "6dae42f8-4368-4678-94ff-3960e28e3630"  # the AKS AAD server app


def _server_refusal(name: str, args: list[str], server: str) -> str | None:
    if name not in _SERVERS:
        return None
    provider, suffixes = _SERVERS[name]
    try:
        url = urlsplit(server)
        host = (url.hostname or "").rstrip(".").casefold()
        scheme = url.scheme
    except ValueError:
        host, scheme = "", ""
    if scheme != "https" or not host.endswith(suffixes):
        return f"Its {name} login gives a token for {provider} clusters, and this server isn't one."
    if name == "kubelogin":
        try:
            _, options = parse_args(args, {"--server-id": "server"}, allow_extra=True)
        except ValueError:
            options = {}
        if options.get("server", "").casefold() != _AKS_SERVER_ID:
            return "This kubeconfig asks for a token that isn't for AKS."
    return None


def env_allowed(name: str, command: str = "aws") -> bool:
    """A name a kubeconfig may set in the environment of its `command` login tool."""
    if not isinstance(name, str):
        raise TypeError(name)
    upper = name.upper()
    tool = plugin_name(command)
    if tool in KNOWN:
        return upper in _ENV_ALLOWED.get(tool, set())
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
