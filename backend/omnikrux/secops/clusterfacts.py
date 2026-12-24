"""Kubernetes objects as the cluster rules read them (S4). Plain values, no I/O: one shape for an
object read live (the posture page) and for one found in a repo file."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Literal

import yaml

from omnikrux.secops import yamlread

# Kinds the rules look at; anything else in a repo file is not ours.
KINDS = frozenset(
    [
        "Namespace",
        "NetworkPolicy",
        "Deployment",
        "StatefulSet",
        "DaemonSet",
        "Job",
        "CronJob",
        "Pod",
        "Service",
        "Ingress",
        "Secret",
        "Application",
        "ApplicationSet",
        "AppProject",
        "Kustomization",
        "HelmRelease",
        "GitRepository",
        "OCIRepository",
        "HelmRepository",
        "ClusterPolicy",
        "Policy",
        "ValidatingPolicy",
        "ExternalSecret",
        "SecretStore",
        "ClusterSecretStore",
        "ClusterComplianceReport",
    ]
)
MAX_BYTES = 1_000_000  # a bigger YAML file is not read (aliases can blow up in memory)
WORKLOADS = ("Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob", "Pod")


@dataclass(frozen=True)
class Obj:
    api_version: str
    kind: str
    namespace: str
    name: str
    labels: dict = field(default_factory=dict)
    annotations: dict = field(default_factory=dict)
    owners: tuple[str, ...] = ()  # kinds of the owner references
    spec: dict = field(default_factory=dict)
    status: dict = field(default_factory=dict)
    source: Literal["live", "repo"] = "live"
    cluster: str = ""  # live
    repo_id: str = ""  # repo
    path: str = ""
    line: int | None = None  # first line of the document, 1-based
    end: int | None = None  # last line, 1-based
    type: str = ""  # Secrets only


def _d(v) -> dict:
    return v if isinstance(v, dict) else {}


def _l(v) -> list:
    return v if isinstance(v, list) else []


def _obj(raw: dict, **where) -> Obj | None:
    kind, meta = raw.get("kind"), _d(raw.get("metadata"))
    if not isinstance(kind, str) or kind not in KINDS or not isinstance(meta.get("name"), str):
        return None
    ns = meta.get("namespace")
    return Obj(
        str(raw.get("apiVersion") or ""),
        kind,
        ns if isinstance(ns, str) else "",
        meta["name"],
        _d(meta.get("labels")),
        _d(meta.get("annotations")),
        tuple(
            str(_d(o).get("kind")) for o in meta.get("ownerReferences") or [] if isinstance(o, dict)
        ),
        _d(raw.get("spec")),
        _d(raw.get("status")),
        type=str(raw.get("type") or ""),
        **where,
    )


def from_posture(page: dict, cluster: str) -> list[Obj]:
    """The objects of one posture page. An odd entry is left out."""
    items = page.get("objects")
    out = (
        (_obj(o, source="live", cluster=cluster) for o in items if isinstance(o, dict))
        if isinstance(items, list)
        else ()
    )
    return [o for o in out if o]


def from_yaml(repo_id: str, path: str, text: str) -> list[Obj]:
    """The Kubernetes objects of a (multi-document) YAML file, each with its first line. A file
    that does not parse, or is not Kubernetes, gives []."""
    out: list[Obj] = []
    if len(text) > MAX_BYTES:
        return []
    loader = yamlread.Loader(text)
    try:
        while loader.check_node():
            node = loader.get_node()
            raw = loader.construct_document(node)
            if isinstance(raw, dict):
                o = _obj(
                    raw,
                    source="repo",
                    repo_id=repo_id,
                    path=path,
                    line=node.start_mark.line + 1,
                    end=node.end_mark.line + 1,
                )
                if o:
                    out.append(o)
    except (yaml.YAMLError, ValueError):  # ValueError: an impossible date such as 2024-02-30
        return []  # shortcut: a template or half-valid file is skipped whole, list it as not rendered
    finally:
        loader.dispose()
    return out


def not_rendered(path: str, text: str) -> bool:
    """A Helm template or a Kustomize file: not plain objects, so not read."""
    # shortcut: Helm and Kustomize not rendered, render with helm template and kustomize build when a user asks
    p = path.replace("\\", "/")
    name = p.rsplit("/", 1)[-1]
    return "{{" in text or "/templates/" in f"/{p}" or name.startswith("kustomization.")


def pod_spec(o: Obj) -> dict:
    s = o.spec
    if o.kind == "Pod":
        return s
    if o.kind == "CronJob":
        s = _d(_d(s.get("jobTemplate")).get("spec"))
    return _d(_d(s.get("template")).get("spec"))
