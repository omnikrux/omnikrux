"""Cluster checks (S4): Argo CD and Flux, access, workloads, network policies, CIS, certificates
and secrets. Pure functions from `Obj` lists and the `security/{cluster}` and `access/{cluster}`
answers to `Hit`s. `check_repo` reads files (no cluster needed); `check_live` reads one cluster.
The same problem found both ways is matched to one finding by the scanner (S4d), using
`Hit.target`: {source, namespace, kind, name, cluster | repo}."""

from __future__ import annotations

import re
from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime, timedelta

from omnikrux.secops.clusterfacts import WORKLOADS, Obj, _d, _l, from_yaml, pod_spec

from .base import Edit, Hit, Severity, find, hit, indent, mask, register, repl

register(
    "any",
    [
        ("clusters.gitops.out-of-sync", "medium", "Argo CD app out of sync for over a day"),
        ("clusters.gitops.unhealthy", "high", "Argo CD app not healthy"),
        ("clusters.gitops.flux-not-ready", "high", "Flux object not ready"),
        ("clusters.gitops.flux-suspended", "low", "Flux object suspended"),
        ("clusters.gitops.no-autosync", "low", "Argo CD app does not sync by itself"),
        ("clusters.gitops.no-prune", "low", "Argo CD auto-sync does not prune"),
        ("clusters.gitops.no-selfheal", "medium", "Production app without self-heal"),
        ("clusters.gitops.no-history", "low", "No revision history kept (revisionHistoryLimit 0)"),
        ("clusters.gitops.branch-target", "medium", "Production follows a branch, not a tag"),
        ("clusters.gitops.image-tag", "low", "Image by tag, not by digest"),
        ("clusters.gitops.project-wildcard", "high", "Argo CD project allows any source or target"),
        ("clusters.gitops.flux-no-healthchecks", "low", "Flux Kustomization has no health checks"),
        ("clusters.access.cluster-admin", "high", "Cluster-admin rights granted"),
        ("clusters.access.secrets-read", "high", "Reads every Secret in the cluster"),
        ("clusters.access.exec", "medium", "Can open a shell in pods"),
        ("clusters.access.default-sa", "medium", "Default service account has rights"),
        ("clusters.workloads.privileged", "high", "Privileged container"),
        ("clusters.workloads.root", "medium", "Container runs as root"),
        ("clusters.workloads.host-path", "high", "Mounts a folder of the node"),
        ("clusters.workloads.host-network", "high", "Uses the node's network"),
        ("clusters.workloads.host-namespace", "high", "Shares the node's process or IPC space"),
        ("clusters.workloads.capabilities", "medium", "Container adds Linux capabilities"),
        ("clusters.workloads.writable-root", "low", "Root file system is writable"),
        ("clusters.network.no-policy", "medium", "Namespace without a network policy"),
        ("clusters.network.no-default-deny", "low", "Namespace without a default deny"),
        ("clusters.cis.control", "medium", "CIS control failing"),
        ("clusters.secrets.cert-expired", "high", "Certificate expired"),
        ("clusters.secrets.cert-expiring", "medium", "Certificate expires within 30 days"),
        ("clusters.secrets.cert-not-ready", "high", "cert-manager certificate not ready"),
        ("clusters.secrets.old", "low", "Secret older than a year"),
        ("clusters.secrets.external-failing", "high", "ExternalSecret failing"),
        ("clusters.secrets.external-stale", "medium", "ExternalSecret not refreshed"),
        ("clusters.secrets.store-not-ready", "high", "Secret store not ready"),
        ("clusters.secrets.bypass", "low", "Secret kept in the cluster, outside the store"),
    ],
    area="clusters",
)

SYSTEM_NS = frozenset({"kube-system", "kube-public", "kube-node-lease"})
ARGO = ("Application", "ApplicationSet")
FLUX = ("Kustomization", "HelmRelease", "GitRepository", "OCIRepository", "HelmRepository")
DAY = timedelta(days=1)
_PROD = re.compile(r"(?<![a-z-])(?:prod|production|prd)(?![a-z])", re.IGNORECASE)
_BRANCHES = {"", "HEAD", "main", "master", "trunk"}


@dataclass(frozen=True)
class ClusterRead:
    """What one scan read of one cluster. `security` and `access` are the relay answers (None when
    not read); `skipped` the kinds the posture read was not allowed to list."""

    id: str
    environment: str = ""  # "production" | "development" | ""
    installed: Mapping[str, bool] = field(default_factory=dict)
    objects: Sequence[Obj] = ()
    skipped: Sequence[str] = ()
    security: dict | None = None
    access: dict | None = None


def _ts(v) -> datetime | None:
    try:
        t = datetime.fromisoformat(str(v))
    except ValueError:
        return None
    return t if t.tzinfo else t.replace(tzinfo=UTC)


def _ago(t: datetime, now: datetime) -> str:
    days = (now - t).days
    return f"{days} days ago" if days != 1 else "1 day ago"


def _where(o: Obj) -> str:
    return "/".join(x for x in (o.cluster, o.namespace, o.kind, o.name) if x)


def _h(cid: str, o: Obj, why: str, evidence: str = "", edits=(), steps: str = "") -> Hit:
    """A Hit about `o`: a repo object gets its file and line, a live one a place."""
    if o.source == "repo":
        h = hit(cid, o.path, (o.line or 1) - 1, why, evidence, edits, steps)
        target = {"source": "repo", "repo": o.repo_id}
    else:
        h = hit(cid, "", None, why, evidence, edits, steps, place=_where(o))
        target = {"source": "live", "cluster": o.cluster}
    target |= {"namespace": o.namespace, "kind": o.kind, "name": o.name}
    return replace(h, target=target)


def _prod(o: Obj, env: str = "") -> bool:
    if env:
        return env == "production"
    return bool(_PROD.search(" ".join((o.path, o.namespace, o.name, str(_dest_ns(o))))))


def _app_spec(o: Obj) -> dict:
    return o.spec if o.kind == "Application" else _d(_d(o.spec.get("template")).get("spec"))


def _dest_ns(o: Obj) -> str:
    return str(_d(_app_spec(o).get("destination")).get("namespace") or "")


# --- edits in YAML text -------------------------------------------------------------------------


def _doc(o: Obj, text: str) -> tuple[list[str], int, int]:
    lines = text.split("\n")
    return lines, (o.line or 1) - 1, min(o.end or len(lines), len(lines))


def _set_true(o: Obj, text: str, key: str) -> Edit | None:
    """`key: true` under `automated:` of the app in `o`'s document: flip `key: false`, else add it
    as the first child. None when the file does not look the way we can edit exactly."""
    lines, lo, hi = _doc(o, text)
    seg = lines[lo:hi]
    i = find(seg, rf"^\s*{key}:\s*false\s*(#.*)?$")
    if i is not None:
        return repl(o.path, text, lo + i, f"{' ' * indent(seg[i])}{key}: true")
    a = find(seg, r"^\s*automated:\s*(#.*)?$")
    if a is None or a + 1 >= len(seg) or indent(seg[a + 1]) <= indent(seg[a]):
        return None
    return repl(
        o.path, text, lo + a, f"{seg[a].rstrip(chr(13))}\n{' ' * indent(seg[a + 1])}{key}: true"
    )


def _history_edit(o: Obj, text: str) -> Edit | None:
    lines, lo, hi = _doc(o, text)
    i = find(lines[lo:hi], r"^\s*revisionHistoryLimit:\s*0\s*(#.*)?$")
    if i is None:
        return None
    return repl(o.path, text, lo + i, f"{' ' * indent(lines[lo + i])}revisionHistoryLimit: 10")


# --- Argo CD and Flux ---------------------------------------------------------------------------


def _sources(o: Obj) -> list[dict]:
    s = _app_spec(o)
    return [_d(x) for x in (_l(s.get("sources")) or [s.get("source")]) if isinstance(x, dict)]


def _ready(o: Obj) -> bool | None:
    for c in map(_d, _l(o.status.get("conditions"))):
        if c.get("type") == "Ready":
            return c.get("status") == "True"
    return None


def _images(o: Obj) -> list[str]:
    s = pod_spec(o)
    return [
        str(c.get("image"))
        for c in map(_d, _l(s.get("containers")) + _l(s.get("initContainers")))
        if c.get("image")
    ]


def _tag_only(ref: str) -> bool:
    return "@sha256:" not in ref and "$" not in ref and "{{" not in ref


def gitops(o: Obj, now: datetime, text: str = "", env: str = "") -> list[Hit]:
    """Checks of one Argo CD, Flux or workload object. `text`: its file, for exact fixes."""
    out: list[Hit] = []
    prod = _prod(o, env)
    if o.kind in ARGO:
        s = _app_spec(o)
        pol = _d(s.get("syncPolicy"))
        auto = pol.get("automated")
        if o.kind == "Application" and o.source == "live":
            sync = _d(o.status.get("sync")).get("status")
            health = _d(o.status.get("health")).get("status")
            hist = _l(o.status.get("history"))
            last = _ts(_d(o.status.get("operationState")).get("finishedAt")) or (
                _ts(_d(hist[-1]).get("deployedAt")) if hist else None
            )
            if sync == "OutOfSync" and last and now - last > DAY:
                out.append(
                    _h(
                        "clusters.gitops.out-of-sync",
                        o,
                        "What runs differs from what Git says, and nobody has synced it. Changes "
                        "made by hand stay, and what Git changed is not live.",
                        f"OutOfSync, last synced {_ago(last, now)}",
                        steps="Open the app in Argo CD, look at the diff, then sync it or fix "
                        "the manifests in Git.",
                    )
                )
            if health in ("Degraded", "Missing"):
                out.append(
                    _h(
                        "clusters.gitops.unhealthy",
                        o,
                        "Argo CD says this app is not running as it should, so what Git "
                        "describes is not what users get.",
                        f"Health: {health}",
                        steps="Open the app in Argo CD and read the failing resource's events.",
                    )
                )
        if o.kind == "Application" or auto is not None or pol:
            if not isinstance(auto, dict):
                out.append(
                    _h(
                        "clusters.gitops.no-autosync",
                        o,
                        "Without auto-sync, drift stays until someone syncs by hand.",
                        "syncPolicy.automated is not set",
                        steps="Add `syncPolicy.automated` (with `prune: true` and "
                        "`selfHeal: true`) if this app should follow Git.",
                    )
                )
            else:
                if not auto.get("prune"):
                    out.append(
                        _h(
                            "clusters.gitops.no-prune",
                            o,
                            "Things removed from Git stay in the cluster.",
                            "automated.prune is off",
                            [_set_true(o, text, "prune")] if text else [],
                            "Set `prune: true` under `syncPolicy.automated`.",
                        )
                    )
                if prod and not auto.get("selfHeal"):
                    out.append(
                        _h(
                            "clusters.gitops.no-selfheal",
                            o,
                            "A change made by hand in production is not undone, so the cluster "
                            "stops matching Git.",
                            "automated.selfHeal is off",
                            [_set_true(o, text, "selfHeal")] if text else [],
                            "Set `selfHeal: true` under `syncPolicy.automated`.",
                        )
                    )
        if s.get("revisionHistoryLimit") == 0 and s["revisionHistoryLimit"] is not False:
            out.append(
                _h(
                    "clusters.gitops.no-history",
                    o,
                    "With no history kept there is nothing to roll back to.",
                    "revisionHistoryLimit: 0",
                    [_history_edit(o, text)] if text else [],
                    "Set `revisionHistoryLimit` to 10 (Argo CD's default).",
                )
            )
        if prod:
            for src in _sources(o):
                rev = str(src.get("targetRevision") or "")
                if not src.get("chart") and rev in _BRANCHES:
                    out.append(
                        _h(
                            "clusters.gitops.branch-target",
                            o,
                            "Whatever lands on the branch goes to production, with no release "
                            "step in between.",
                            f"targetRevision: {rev or '(empty)'}",
                            steps="Point `targetRevision` at a release tag or a commit.",
                        )
                    )
                    break
    if o.kind == "AppProject":
        wide = ["sources"] if "*" in _l(o.spec.get("sourceRepos")) else []
        if any(
            "*" in (_d(x).get("server"), _d(x).get("namespace"))
            for x in _l(o.spec.get("destinations"))
        ):
            wide.append("destinations")
        if wide:
            out.append(
                _h(
                    "clusters.gitops.project-wildcard",
                    o,
                    "A project that allows any source or destination does not limit what its apps "
                    "can deploy or where.",
                    "Allows any: " + ", ".join(wide),
                    steps="List the repositories and the cluster and namespace pairs this "
                    "project really needs under `sourceRepos` and `destinations`.",
                )
            )
    if o.kind in ("Kustomization", "HelmRelease") and o.api_version.startswith(
        ("kustomize.toolkit.fluxcd.io", "helm.toolkit.fluxcd.io")
    ):
        if o.source == "live":
            if _ready(o) is False:
                out.append(
                    _h(
                        "clusters.gitops.flux-not-ready",
                        o,
                        "Flux can't apply this, so the cluster is not following Git here.",
                        "Ready: False",
                        steps="Run `flux get all -A` and `kubectl describe` this object.",
                    )
                )
            if o.spec.get("suspend"):
                out.append(
                    _h(
                        "clusters.gitops.flux-suspended",
                        o,
                        "Flux does not update this while it is suspended; drift stays.",
                        "spec.suspend: true",
                        steps="Run `flux resume` on it once the reason for pausing is gone.",
                    )
                )
        if o.kind == "Kustomization" and not o.spec.get("wait") and not o.spec.get("healthChecks"):
            out.append(
                _h(
                    "clusters.gitops.flux-no-healthchecks",
                    o,
                    "Flux reports success when it has applied the files, not when what they "
                    "start is healthy.",
                    "no `wait` and no `healthChecks`",
                    steps="Add `wait: true` or a `healthChecks` list to the Kustomization.",
                )
            )
    if o.kind == "GitRepository" and prod:
        ref = _d(o.spec.get("ref"))
        if ref.get("branch") and not (ref.get("tag") or ref.get("commit") or ref.get("semver")):
            out.append(
                _h(
                    "clusters.gitops.branch-target",
                    o,
                    "Whatever lands on the branch goes to production, with no release step in "
                    "between.",
                    f"ref.branch: {ref['branch']}",
                    steps="Use `ref.tag`, `ref.semver` or `ref.commit` instead of a branch.",
                )
            )
    if o.kind in WORKLOADS and not _cron_job(o) and (o.source == "repo" or _managed(o)):
        loose = [i for i in _images(o) if _tag_only(i)]
        if loose:
            out.append(
                _h(
                    "clusters.gitops.image-tag",
                    o,
                    "A tag can be moved to another image later; a digest always means the same "
                    "bytes.",
                    ", ".join(loose[:3]),
                    steps="Pin each image as `name@sha256:...` (a tool such as Renovate or "
                    "Flux image automation can keep the digest current).",
                )
            )
    return out


def _managed(o: Obj) -> bool:
    keys = " ".join([*o.labels, *o.annotations])
    return (
        "argocd.argoproj.io/instance" in keys
        or "argocd.argoproj.io/tracking-id" in keys
        or any(
            k in keys for k in ("kustomize.toolkit.fluxcd.io/name", "helm.toolkit.fluxcd.io/name")
        )
    )


# --- access -------------------------------------------------------------------------------------


def access(cluster: str, answer: dict | None) -> list[Hit]:
    """From the `access/{cluster}` answer. A role that was not read (flags None) is not judged."""
    out: list[Hit] = []
    for b in _l(_d(answer).get("items")):
        b = _d(b)
        if b.get("built_in"):
            continue
        flags = b.get("flags")
        o = Obj(
            "rbac.authorization.k8s.io/v1",
            str(b.get("kind")),
            str(b.get("namespace") or ""),
            str(b.get("name")),
            cluster=cluster,
        )
        who = ", ".join(f"{s.get('kind')} {s.get('name')}" for s in map(_d, _l(b.get("subjects"))))[
            :200
        ]
        role = _d(b.get("role"))
        ev = f"{who} -> {role.get('kind')} {role.get('name')}"
        cluster_wide = b.get("kind") == "ClusterRoleBinding"
        if flags is not None:
            for flag, cid, why in (
                (
                    "cluster_admin",
                    "clusters.access.cluster-admin",
                    (
                        "These subjects can do anything in the cluster. One stolen token is the "
                        "whole cluster."
                    ),
                ),
                (
                    "secrets",
                    "clusters.access.secrets-read",
                    (
                        "Reading every Secret in the cluster gives access to every password and key "
                        "kept there."
                    ),
                ),
                (
                    "exec",
                    "clusters.access.exec",
                    "A shell in a pod reaches whatever that pod can reach, including its secrets.",
                ),
            ):
                if flag in flags and (flag != "secrets" or cluster_wide):
                    out.append(
                        _h(
                            cid,
                            o,
                            why,
                            ev,
                            steps="Replace the binding with a role that lists only the verbs and "
                            "resources these subjects need, in the namespaces they work in.",
                        )
                    )
        if flags and any(
            s.get("kind") == "ServiceAccount" and s.get("name") == "default"
            for s in map(_d, _l(b.get("subjects")))
        ):
            out.append(
                _h(
                    "clusters.access.default-sa",
                    o,
                    "Every pod that does not name a service account gets the default one, so "
                    "all of them would inherit these rights.",
                    ev,
                    steps="Bind the role to a service account made for one workload, and leave "
                    "`default` without rights.",
                )
            )
    return out


# --- workloads ----------------------------------------------------------------------------------


def _cron_job(o: Obj) -> bool:
    """A Job a CronJob made: same spec as the CronJob, so its findings are the CronJob's."""
    return o.kind == "Job" and "CronJob" in o.owners


def workloads(o: Obj) -> list[Hit]:
    if o.kind not in WORKLOADS or o.namespace in SYSTEM_NS or _cron_job(o):
        return []
    s = pod_spec(o)
    psc = _d(s.get("securityContext"))
    out: list[Hit] = []

    def add(cid: str, why: str, ev: str, steps: str) -> None:
        out.append(_h(cid, o, why, ev, steps=steps))

    for c in map(_d, _l(s.get("containers")) + _l(s.get("initContainers"))):
        sc, n = _d(c.get("securityContext")), c.get("name")
        if sc.get("privileged"):
            add("clusters.workloads.privileged",
                "A privileged container has nearly the rights of the node itself; a break-in "
                "there is a break-in of the node.",
                f"container {n}: privileged: true",
                "Remove `privileged: true`; add only the single capability the container needs.")  # fmt: skip
        uid = sc.get("runAsUser", psc.get("runAsUser"))
        if uid == 0 or sc.get("runAsNonRoot", psc.get("runAsNonRoot")) is False:
            add("clusters.workloads.root",
                "A process running as root can do more with any flaw it hits.",
                f"container {n}: runs as root",
                "Set `runAsNonRoot: true` and a `runAsUser` above 0; fix the image if it needs root.")  # fmt: skip
        caps = [x for x in _l(_d(sc.get("capabilities")).get("add")) if x != "NET_BIND_SERVICE"]
        if caps:
            add("clusters.workloads.capabilities",
                "Added Linux capabilities give a container powers most apps never need.",
                f"container {n}: add {', '.join(map(str, caps))}",
                "Drop all capabilities and add back only what the app needs.")  # fmt: skip
        if sc.get("readOnlyRootFilesystem") is not True:
            add("clusters.workloads.writable-root",
                "With a writable root file system, anything that gets in can change the "
                "container's own programs.",
                f"container {n}: readOnlyRootFilesystem is not true",
                "Set `readOnlyRootFilesystem: true` and mount an `emptyDir` where it writes.")  # fmt: skip
    paths = [
        v.get("hostPath", {}).get("path")
        for v in map(_d, _l(s.get("volumes")))
        if v.get("hostPath")
    ]
    if paths:
        add("clusters.workloads.host-path",
            "A folder of the node mounted into a pod can expose the node's files and sockets.",
            "hostPath: " + ", ".join(map(str, paths[:3])),
            "Use a PersistentVolumeClaim or an `emptyDir` instead of `hostPath`.")  # fmt: skip
    if s.get("hostNetwork"):
        add("clusters.workloads.host-network",
            "On the node's network the pod sees and reaches what only the node should.",
            "hostNetwork: true",
            "Remove `hostNetwork: true`; use a Service or `hostPort` if it must be reached.")  # fmt: skip
    ns = [k for k in ("hostPID", "hostIPC") if s.get(k)]
    if ns:
        add("clusters.workloads.host-namespace",
            "Sharing the node's processes or IPC lets the pod see and tamper with other "
            "workloads.",
            ", ".join(ns),
            "Remove `hostPID` and `hostIPC`.")  # fmt: skip
    return out


# --- network ------------------------------------------------------------------------------------


def _denies(o: Obj) -> bool:
    s = o.spec
    types = _l(s.get("policyTypes")) or ["Ingress"]  # Kubernetes' default
    return not _d(s.get("podSelector")) and "Ingress" in types and not s.get("ingress")


def network(objs: Sequence[Obj], cluster_read: bool = True) -> list[Hit]:
    """Namespaces with workloads and no policy, or no default deny. For a repo, `objs` are that
    repo's objects: policies kept elsewhere are not seen (said in the steps)."""
    work: dict[str, Obj] = {}
    pols: dict[str, list[Obj]] = defaultdict(list)
    for o in objs:
        if (
            o.kind in WORKLOADS
            and o.namespace
            and o.namespace not in SYSTEM_NS
            and not _cron_job(o)
        ):
            work.setdefault(o.namespace, o)
        elif o.kind == "NetworkPolicy":
            pols[o.namespace].append(o)
    out: list[Hit] = []
    for ns, w in sorted(work.items()):
        ref = replace(w, kind="Namespace", name=ns)
        tail = "" if cluster_read else " Policies kept in another repo are not seen here."
        if not pols[ns]:
            out.append(
                _h(
                    "clusters.network.no-policy",
                    ref,
                    "With no network policy every pod can talk to every other pod, so one "
                    "break-in can reach the rest." + tail,
                    f"namespace {ns} has workloads and no NetworkPolicy",
                    steps="Add a default-deny NetworkPolicy to the namespace, then policies "
                    "that allow only the traffic the apps need.",
                )
            )
        elif not any(_denies(p) for p in pols[ns]):
            out.append(
                _h(
                    "clusters.network.no-default-deny",
                    ref,
                    "Policies exist, but nothing denies the traffic they do not mention, so "
                    "pods they do not select stay open." + tail,
                    f"namespace {ns} has no default-deny policy",
                    steps="Add a NetworkPolicy with `podSelector: {}` and "
                    "`policyTypes: [Ingress]` and no rules.",
                )
            )
    return out


# --- CIS ----------------------------------------------------------------------------------------

_SEV: dict[str, Severity] = {
    "CRITICAL": "critical",
    "HIGH": "high",
    "MEDIUM": "medium",
    "LOW": "low",
}


def _controls(objs: Sequence[Obj]) -> list[tuple[Obj, dict]]:
    return [
        (o, _d(c))
        for o in objs
        if o.kind == "ClusterComplianceReport" and "cis" in o.name.lower()
        for c in _l(_d(o.status.get("summaryReport")).get("controlCheck"))
    ]


def cis_summary(objs: Sequence[Obj]) -> dict[str, dict[str, int]]:
    """{section: {"pass": n, "fail": n}} over the report's controls; section is the control id
    without its last part ("1.2.3" is in "1.2")."""
    out: dict[str, dict[str, int]] = defaultdict(lambda: {"pass": 0, "fail": 0})
    for _o, c in _controls(objs):
        sec = str(c.get("id", "")).rpartition(".")[0] or "other"
        out[sec]["fail" if c.get("totalFail") else "pass"] += 1
    return dict(out)


def cis(objs: Sequence[Obj]) -> list[Hit]:
    out: list[Hit] = []
    for o, c in _controls(objs):
        if not c.get("totalFail"):
            continue
        h = _h(
            "clusters.cis.control",
            o,
            "The CIS Kubernetes benchmark expects this control to pass; the cluster fails it on "
            f"{c['totalFail']} check(s).",
            f"{c.get('id')} {c.get('name')}",
            steps="Open the control in the report (`kubectl get clustercompliancereport -o yaml`) "
            "for the resources that fail and the CIS text on how to fix it.",
        )
        out.append(
            replace(
                h,
                severity=_SEV.get(str(c.get("severity")).upper(), "low"),
                title=f"CIS {c.get('id')}: {c.get('name')}"[:200],
                place=f"{o.cluster}/CIS {c.get('id')}",
                target=(h.target or {}) | {"kind": "CISControl", "name": str(c.get("id"))},
            )
        )
    return out


# --- certificates and secrets ------------------------------------------------------------------

_STORE_KINDS = ("SecretStore", "ClusterSecretStore")


def _store_in_use(objs: Sequence[Obj]) -> bool:
    if any(o.kind == "ExternalSecret" for o in objs):
        return True
    return any(
        o.kind in WORKLOADS
        and "vault.hashicorp.com/agent-inject"
        in {
            **_d(_d(o.spec.get("template")).get("metadata")).get("annotations", {}),
            **o.annotations,
        }
        for o in objs
    )


def _target_names(objs: Sequence[Obj]) -> set[tuple[str, str]]:
    return {
        (o.namespace, str(_d(o.spec.get("target")).get("name") or o.name))
        for o in objs
        if o.kind == "ExternalSecret"
    }


def secrets(c: ClusterRead, now: datetime) -> list[Hit]:
    out: list[Hit] = []
    sec = _d(c.security)
    certs = _d(sec.get("certificates"))
    soon = now + timedelta(days=30)

    def cert(kind: str, ns, name, end, tail: str) -> None:
        t = _ts(end)
        if not t or t > soon:
            return
        o = Obj("v1", kind, str(ns or ""), str(name), cluster=c.id)
        expired = t <= now
        out.append(
            _h(
                "clusters.secrets.cert-expired" if expired else "clusters.secrets.cert-expiring",
                o,
                "Clients stop trusting an expired certificate, and the service behind it "
                "stops answering them."
                if expired
                else "Renew it before it runs out, or clients will stop trusting it.",
                f"{'expired' if expired else 'expires'} {t:%Y-%m-%d}{tail}",
                steps="Renew the certificate (with cert-manager: check the Certificate's events) "
                "and make sure the Secret is updated.",
            )
        )

    cm = _d(certs.get("cert_manager"))
    # shortcut: a failed read looks like "not installed" here, so only a cut list is caught
    partial = bool(cm.get("truncated"))
    # By the Certificates that exist, never by annotation: anyone who can edit a Secret can add one.
    managed = {(_d(t).get("namespace"), _d(t).get("secret")) for t in _l(cm.get("items"))}
    managed.add(("cert-manager", "cert-manager-webhook-ca"))  # cert-manager rotates its own
    for t in _l(_d(certs.get("tls")).get("items")):
        t = _d(t)
        if (t.get("namespace"), t.get("name")) not in managed:
            cert("Secret", t.get("namespace"), t.get("name"), t.get("not_after"), "")
    for t in _l(cm.get("items")):
        t = _d(t)
        o = Obj("cert-manager.io/v1", "Certificate", str(t.get("namespace") or ""),
                str(t.get("name")), cluster=c.id)  # fmt: skip
        if t.get("ready") is False:
            out.append(
                _h(
                    "clusters.secrets.cert-not-ready",
                    o,
                    "cert-manager could not issue or renew this certificate, so it will run out.",
                    "Ready: False",
                    steps="Run `kubectl describe certificate` and read the failing request's "
                    "events.",
                )
            )
        cert("Certificate", t.get("namespace"), t.get("name"), t.get("not_after"), "")
    rotated = (
        managed
        | _target_names(c.objects)
        | {(o.namespace, o.name) for o in c.objects if o.kind == "Secret" and o.owners}
    )
    for s in _l(_d(sec.get("secrets")).get("items")):
        s, born = _d(s), _ts(_d(s).get("created"))
        if (
            born
            and (s.get("namespace"), s.get("name")) not in rotated
            and now - born > timedelta(days=365)
            and s.get("type") != "kubernetes.io/service-account-token"
            and not (partial and s.get("type") == "kubernetes.io/tls")
        ):
            o = Obj("v1", "Secret", str(s.get("namespace") or ""), str(s.get("name")), cluster=c.id)
            out.append(
                _h(
                    "clusters.secrets.old",
                    o,
                    "A password or key that is never changed is exposed for longer if it ever "
                    "leaks.",
                    f"created {born:%Y-%m-%d}",
                    steps="Rotate the value, or move it to a secret store that rotates it.",
                )
            )
    for o in c.objects:
        ready = _ready(o)
        if o.kind in _STORE_KINDS and ready is False:
            out.append(
                _h(
                    "clusters.secrets.store-not-ready",
                    o,
                    "Secrets that come from this store are not updated while it is not ready.",
                    "Ready: False",
                    steps="Run `kubectl describe` on the store: usually the login to the "
                    "backend has expired or was changed.",
                )
            )
        elif o.kind == "ExternalSecret":
            if ready is False:
                out.append(
                    _h(
                        "clusters.secrets.external-failing",
                        o,
                        "The Secret this makes is not being updated, and apps may run on old or "
                        "missing values.",
                        "Ready: False",
                        steps="Run `kubectl describe externalsecret` and read the sync error.",
                    )
                )
            else:
                every = _interval(o.spec.get("refreshInterval", "1h"))
                last = _ts(o.status.get("refreshTime"))
                if every and last and now - last > 2 * every:
                    out.append(
                        _h(
                            "clusters.secrets.external-stale",
                            o,
                            "It has not refreshed in twice its interval, so changes in the "
                            "store do not reach the cluster.",
                            f"last refresh {_ago(last, now)}, interval {o.spec.get('refreshInterval', '1h')}",
                            steps="Check that External Secrets is running, then the store.",
                        )
                    )
    if _store_in_use(c.objects):
        mine = _target_names(c.objects)
        for o in c.objects:
            if (
                o.kind == "Secret"
                and o.type == "Opaque"
                and not o.owners
                and o.namespace not in SYSTEM_NS
                and (o.namespace, o.name) not in mine
                and (o.namespace, o.name) not in managed
            ):
                out.append(
                    _h(
                        "clusters.secrets.bypass",
                        o,
                        "This cluster uses a secret store, but this value lives only in the "
                        "cluster, outside the store's rotation and audit.",
                        "Opaque Secret not made by an ExternalSecret",
                        steps="Move the value to the store and create it with an ExternalSecret.",
                    )
                )
    return out


def _interval(v) -> timedelta | None:
    """Go durations such as `1h`, `30m`, `1h30m`; None for 0 or what does not parse."""
    parts = re.fullmatch(r"(?:(\d+)h)?(?:(\d+)m)?(?:(\d+)s)?", str(v))
    if not parts or not any(parts.groups()):
        return None
    h, m, s = (int(x or 0) for x in parts.groups())
    return timedelta(hours=h, minutes=m, seconds=s) or None


# --- entry points -------------------------------------------------------------------------------


def check_repo(repo_id: str, files: Mapping[str, str], now: datetime | None = None) -> list[Hit]:
    """Every cluster check that works on files (no cluster needed): GitOps, network, and image
    pinning. Pod security in files stays with the Code area."""
    now = now or datetime.now(UTC)
    objs: list[Obj] = []
    out: list[Hit] = []
    for path in sorted(files):
        for o in from_yaml(repo_id, path, files[path]):
            objs.append(o)
            out += gitops(o, now, files[path])
    return out + network(objs, cluster_read=False)


def check_live(c: ClusterRead, now: datetime | None = None) -> list[Hit]:
    now = now or datetime.now(UTC)
    out: list[Hit] = []
    for o in c.objects:
        out += gitops(o, now, env=c.environment) + workloads(o)
    return (
        out
        + (access(c.id, c.access) if c.access else [])
        + ([] if "NetworkPolicy" in c.skipped else network(c.objects))
        + cis(c.objects)
        + secrets(c, now)
    )


def not_checked(c: ClusterRead) -> list[str]:
    """Plain reasons something of this cluster was not read, for the Not checked list."""
    out = [
        f"{k} was not read: OmniKrux's service account may not list it. Grant `get` and `list` on {k}."
        for k in c.skipped
    ]
    if c.installed and not c.installed.get("trivy_compliance"):
        out.append(
            "CIS benchmark not checked: Trivy Operator's compliance report is off. "
            "Turn it on in the Trivy Operator chart (`operator.clusterComplianceEnabled`)."
        )
    if c.security is None or "error" in _d(c.security):
        out.append(
            "Certificates and secrets not read: " + str(_d(c.security).get("error", "no answer"))
        )
    if c.access is None or "error" in _d(c.access):
        out.append("Access not read: " + str(_d(c.access).get("error", "no answer")))
    return [mask(x) for x in out]
