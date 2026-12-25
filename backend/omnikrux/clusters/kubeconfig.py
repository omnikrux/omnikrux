import copy
import logging
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit, urlunsplit

import yaml

from omnikrux.clusters.models import Environment, Provider
from omnikrux.kube import plugins
from omnikrux.yaml_aliases import AliasFound, NoAliases

log = logging.getLogger(__name__)

LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "0.0.0.0", "::1"}
DOCKER_HOST = "host.docker.internal"


class KubeconfigError(ValueError):
    """The text isn't a usable kubeconfig. The message never quotes the file (it may hold tokens);
    `error_type` names the underlying parser error, for logs."""

    def __init__(self, message: str, *, error_type: str | None = None):
        super().__init__(message)
        self.error_type = error_type


class KubeconfigRefused(KubeconfigError):
    """A context OmniKrux won't keep: a login command it doesn't run, or a pasted kubeconfig
    that points at local files. The message is plain words that never quote the file."""


class _PastedLoader(NoAliases, yaml.SafeLoader):
    pass


# Fields that make the client read a local file (path forms; the `-data` forms are inline).
USER_FILES = ("tokenFile", "client-certificate", "client-key")
CLUSTER_FILES = ("certificate-authority",)


@dataclass(frozen=True)
class ParsedContext:
    context_name: str
    server: str
    provider: Provider
    environment: Environment
    exec_command: str | None
    standalone: dict
    original_server: str | None = None  # the kubeconfig's own address, when `server` was rewritten


@dataclass(frozen=True)
class ParsedKubeconfig:
    contexts: list[ParsedContext]  # the usable ones
    declared: int  # entries in the file's `contexts` list, usable or not


def _basename(command: str | None) -> str:
    if not command:
        return ""
    return command.replace("\\", "/").rsplit("/", 1)[-1]


def detect_provider(context_name: str, server: str, exec_command: str | None) -> Provider:
    host = (urlsplit(server).hostname or "").lower()
    exe = _basename(exec_command)
    if host.endswith(".azmk8s.io") or exe == "kubelogin":
        return Provider.AKS
    if host.endswith(".eks.amazonaws.com") or exe in {"aws", "aws-iam-authenticator"}:
        return Provider.EKS
    if context_name.startswith("gke_") or exe == "gke-gcloud-auth-plugin":
        return Provider.GKE
    if host.endswith(".oraclecloud.com") or exe == "oci":
        return Provider.OKE
    if context_name.startswith("kind-"):
        return Provider.KIND
    return Provider.ONPREM


def guess_environment(name: str, provider: Provider) -> Environment:
    if provider is Provider.KIND:
        return Environment.DEVELOPMENT
    lowered = name.lower()
    if "prod" in lowered or "prd" in lowered:
        return Environment.PRODUCTION
    if any(token in lowered for token in ("dev", "test", "sandbox", "local")):
        return Environment.DEVELOPMENT
    return Environment.UNKNOWN


def to_docker_host(cluster: dict) -> dict:
    """`cluster` with a loopback server address pointed at the Docker host instead."""
    parts = urlsplit(cluster.get("server", ""))
    host = parts.hostname
    if host is None or host not in LOOPBACK_HOSTS:
        return cluster
    netloc = DOCKER_HOST if parts.port is None else f"{DOCKER_HOST}:{parts.port}"
    out = copy.deepcopy(cluster)
    out["server"] = urlunsplit((parts.scheme, netloc, parts.path, parts.query, parts.fragment))
    out.setdefault("tls-server-name", host)
    return out


def _name(value: object) -> str | None:
    """A kubeconfig name as text: YAML reads `2024` as an int. None for lists, maps and nulls."""
    if isinstance(value, str):
        return value
    if isinstance(value, int | float):  # bool included: `yes` is a valid if odd name
        return str(value)
    return None


def _by_name(items: object, key: str) -> dict[str, dict]:
    out: dict[str, dict] = {}
    for item in items if isinstance(items, list) else []:
        if (
            isinstance(item, dict)
            and (name := _name(item.get("name"))) is not None
            and isinstance(item.get(key), dict)
        ):
            out[name] = item[key]
    return out


def parse_kubeconfig(text: str, *, rewrite_loopback: bool) -> list[ParsedContext]:
    """One `ParsedContext` per usable context of a pasted kubeconfig. A context that can't be
    read is skipped with a warning naming it, so one bad entry never drops the rest of the file;
    a refused one (`KubeconfigRefused`) refuses the whole paste."""
    return parse_kubeconfig_file(text, rewrite_loopback=rewrite_loopback).contexts


def parse_kubeconfig_file(
    text: str, *, rewrite_loopback: bool, folder: Path | None = None
) -> ParsedKubeconfig:
    """`parse_kubeconfig`, plus how many contexts the file declared. `folder`: the kubeconfig is
    the operator's own file in this folder, whose file paths may point inside it; a refused
    context is then skipped with a warning. None: pasted, so no local file paths at all."""
    try:
        # A mounted file is the operator's own, so only a paste is refused its aliases.
        doc = yaml.load(text, Loader=_PastedLoader if folder is None else yaml.SafeLoader)
    except AliasFound:
        raise KubeconfigRefused(
            "YAML anchors and aliases are not supported in a pasted kubeconfig. "
            "Write the values out and add it again."
        ) from None
    except yaml.YAMLError as exc:
        # Position only: the YAML error's own text quotes the offending line, which may hold a token.
        mark = getattr(exc, "problem_mark", None)
        where = f" at line {mark.line + 1}, column {mark.column + 1}" if mark is not None else ""
        raise KubeconfigError(
            f"Not a kubeconfig: invalid YAML{where}", error_type=type(exc).__name__
        ) from None
    except Exception as exc:  # noqa: BLE001 (a bad tag's error quotes the value: type only)
        raise KubeconfigError(
            "Not a kubeconfig: invalid YAML", error_type=type(exc).__name__
        ) from None
    if not isinstance(doc, dict) or not isinstance(doc.get("contexts"), list):
        raise ValueError("Not a kubeconfig: missing 'contexts' list")  # noqa: TRY004

    clusters = _by_name(doc.get("clusters"), "cluster")
    users = _by_name(doc.get("users"), "user")
    out: list[ParsedContext] = []
    for entry in doc["contexts"]:
        if not isinstance(entry, dict) or not isinstance(entry.get("context"), dict):
            continue
        if (name := _name(entry.get("name"))) is None:
            continue
        try:
            parsed = _parse_context(
                name,
                entry["context"],
                clusters,
                users,
                rewrite_loopback=rewrite_loopback,
                folder=folder,
            )
        except KubeconfigRefused as exc:
            if folder is None:
                raise KubeconfigRefused(f"The context {name!r} can't be added. {exc}") from None
            log.warning("Skipping kubeconfig context %r: %s", name, exc)
            continue
        except Exception as exc:  # noqa: BLE001 (logged below by type only)
            # The type only: messages can quote kubeconfig values.
            log.warning(
                "Skipping kubeconfig context %r: it could not be read (%s)",
                name,
                type(exc).__name__,
            )
            continue
        if parsed is not None:
            out.append(parsed)
    return ParsedKubeconfig(out, declared=len(doc["contexts"]))


def _parse_context(
    name: str,
    ctx: dict,
    clusters: dict[str, dict],
    users: dict[str, dict],
    *,
    rewrite_loopback: bool,
    folder: Path | None,
) -> ParsedContext | None:
    cluster_name, user_name = _name(ctx.get("cluster")), _name(ctx.get("user"))
    cluster = clusters.get(cluster_name) if cluster_name is not None else None
    user = users.get(user_name) if user_name is not None else None
    if cluster is None or user is None:
        return None
    original = cluster.get("server", "")
    if rewrite_loopback:
        cluster = to_docker_host(cluster)
    cluster = copy.deepcopy(cluster)
    user = copy.deepcopy(user)
    _local_files(cluster, user, folder)
    server = cluster.get("server", "")
    exec_cfg = user.get("exec")
    exec_command = _name(exec_cfg.get("command")) if isinstance(exec_cfg, dict) else None
    if exec_command is not None:
        exec_cfg["command"] = exec_command
    if exec_cfg is not None and (reason := plugins.refusal(exec_cfg, server)) is not None:
        raise KubeconfigRefused(reason)
    provider = detect_provider(name, server, exec_command)
    standalone = copy.deepcopy(
        {
            "apiVersion": "v1",
            "kind": "Config",
            "current-context": name,
            "clusters": [{"name": cluster_name, "cluster": cluster}],
            "users": [{"name": user_name, "user": user}],
            "contexts": [
                {"name": name, "context": {**ctx, "cluster": cluster_name, "user": user_name}}
            ],
        }
    )
    return ParsedContext(
        name,
        server,
        provider,
        guess_environment(name, provider),
        exec_command,
        standalone,
        original_server=original if original != server else None,
    )


_CLOUD_ONLY = ("gke-gcloud-auth-plugin", "oci")


def skips_tls(cluster: dict) -> bool:
    """As the Kubernetes client reads it: any true value (a quoted "true" too) turns checks off."""
    return bool(cluster.get("insecure-skip-tls-verify"))


def plain_cluster(kubeconfig: dict, server: str) -> bool:
    """Compliance mode: a cluster entry that skips certificate checks, or is not https (no scheme
    counts: the client may use http), to a server not on this machine."""
    entries = kubeconfig.get("clusters") or []
    cluster = (entries[0].get("cluster") if entries else None) or {}
    host = (urlsplit(server).hostname or "").lower()
    local = host in LOOPBACK_HOSTS or host == "host.docker.internal" or host.endswith(".localhost")
    return not local and (skips_tls(cluster) or urlsplit(server).scheme.lower() != "https")


def pasted_problem(cluster: dict, user: dict) -> str | None:
    """Why a pasted (or uploaded) kubeconfig may not use this cluster entry, beyond local files:
    a proxy it names would see the token, and a gke or oke login can't be pinned to its server
    (those clusters come in through a cloud account). None when fine."""
    exec_cfg = user.get("exec")
    if "proxy-url" in cluster:
        return "It names a proxy (proxy-url), which a pasted kubeconfig may not use."
    if isinstance(exec_cfg, dict):
        if skips_tls(cluster):
            return (
                "It signs in with a login command and skips certificate checks "
                "(insecure-skip-tls-verify), which a pasted kubeconfig may not do."
            )
        if plugins.plugin_name(str(exec_cfg.get("command") or "")) in _CLOUD_ONLY:
            return (
                "A pasted kubeconfig can't sign in through gke or oke. "
                "Add those clusters through a cloud account instead."
            )
    return None


def _local_files(cluster: dict, user: dict, folder: Path | None) -> None:
    """Refuse file paths in a pasted kubeconfig (the client would read any file the hub can and
    send it to the server the file names); in the operator's own file, make each path absolute
    and keep it inside the kubeconfig's folder."""
    if folder is None:
        if "auth-provider" in user:
            raise KubeconfigRefused(
                "It signs in with auth-provider, which a pasted kubeconfig may not use. "
                "Use a login command (exec) or a token instead."
            )
        named = [key for key in USER_FILES if key in user]
        named += [key for key in CLUSTER_FILES if key in cluster]
        if named:
            raise KubeconfigRefused(
                f"It points at local files ({', '.join(named)}), which a pasted kubeconfig may "
                "not. Paste the certificates inline (the -data forms) or a token instead."
            )
        if (problem := pasted_problem(cluster, user)) is not None:
            raise KubeconfigRefused(problem)
        return
    provider = user.get("auth-provider")
    settings = provider.get("config") if isinstance(provider, dict) else None
    for block, keys in (
        (user, USER_FILES),
        (cluster, CLUSTER_FILES),
        (settings if isinstance(settings, dict) else {}, ("idp-certificate-authority",)),
    ):
        for key in keys:
            if key in block:
                block[key] = _inside(folder, block[key], key)


def _inside(folder: Path, value: object, key: str) -> str:
    if not isinstance(value, str) or not value:
        raise KubeconfigRefused(f"Its {key} isn't a file path.")
    base = folder.resolve()
    path = (base / Path(value).expanduser()).resolve()
    if not path.is_relative_to(base):
        raise KubeconfigRefused(
            f"Its {key} points outside the kubeconfig's own folder. Keep the files it names "
            "next to the kubeconfig, or paste them inline (the -data forms)."
        )
    return str(path)


def read_kubeconfig_files(paths: list[Path]) -> list[str]:
    return [p.read_text(encoding="utf-8") for p in paths if p.is_file()]
