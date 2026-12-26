"""Creates, edits and rollbacks an agent never applies by itself, whatever its owner turned off."""

from omnikrux.resources.describe_any import ARGO_REFRESH, FLUX_REQUESTED

# may go by themselves; every other kind asks, custom kinds too
ALONE = {
    ("", "Namespace"), ("", "ConfigMap"), ("", "Service"), ("", "PersistentVolumeClaim"),
    ("autoscaling", "HorizontalPodAutoscaler"), ("policy", "PodDisruptionBudget"),
    ("apps", "Deployment"), ("apps", "StatefulSet"), ("batch", "Job"), ("batch", "CronJob"),
}  # fmt: skip
KUBE = {"kube-system", "kube-public", "kube-node-lease"}
PLAIN = {"name", "configMap", "emptyDir", "persistentVolumeClaim", "downwardAPI", "ephemeral"}


# ask Argo CD or Flux to deploy: what then changes is theirs, so a person always applies these
GITOPS = {"argo_refresh", "argo_sync", "flux_reconcile"}


def asks_gitops(action, before, after) -> bool:
    """One of those, or a create or edit that writes the same request by hand."""

    def asked(obj) -> tuple:
        notes = ((obj or {}).get("metadata") or {}).get("annotations") or {}
        return (obj or {}).get("operation"), notes.get(ARGO_REFRESH), notes.get(FLUX_REQUESTED)

    # an empty annotation asks too: the tools look for the key, not its value
    asks = any(value is not None for value in asked(after))
    return action in GITOPS or (asks and asked(after) != asked(before))


def needs_person(action, group, kind, target, before, after) -> bool:
    if action in GITOPS:
        return True
    if action == "rollback":  # an edit of the pod template, which is all its before and after hold
        action = "edit"
        before, after = {"spec": {"template": before}}, {"spec": {"template": after}}
    if action not in ("create", "edit"):
        return False
    if (group, kind) not in ALONE or target.namespace in KUBE or target.name in KUBE:
        return True
    spec = (after or {}).get("spec") or {}
    if kind == "Namespace" and (before or _labels(after)):  # its labels hold the pod security level
        return True
    if kind == "PersistentVolumeClaim" and spec.get("volumeName"):  # binds an existing volume
        return True
    try:
        node, reach = _risks(kind, after)
        # shortcut: a Service already open asks on any edit, an ordinary edit of it is rare
        return bool(node or reach - _risks(kind, before)[1] or _open(kind, after))
    except (AttributeError, TypeError, KeyError):
        return True  # what cannot be read asks


def _labels(obj) -> bool:
    labels = ((obj or {}).get("metadata") or {}).get("labels") or {}
    return any(k.startswith("pod-security.kubernetes.io/") for k in labels)


def _open(kind, obj) -> set:
    spec = (obj or {}).get("spec") or {}
    if kind != "Service":
        return set()
    return {spec.get("type")} & {"LoadBalancer", "NodePort", "ExternalName"} | set(
        spec.get("externalIPs") or []
    )


def _risks(kind, obj) -> tuple[set, set]:
    """(what gives the machine, what gives an account or a Secret) of a workload's pods."""
    spec = (obj or {}).get("spec") or {}
    if kind == "CronJob":
        spec = (spec.get("jobTemplate") or {}).get("spec") or {}
    pod = (spec.get("template") or {}).get("spec") or {}
    node = {k for k in ("hostNetwork", "hostPID", "hostIPC") if pod.get(k)}
    reach = set()
    account = pod.get("serviceAccountName") or pod.get("serviceAccount") or "default"
    if account != "default":
        reach.add(f"account {account}")
    if ((pod.get("securityContext") or {}).get("windowsOptions") or {}).get("hostProcess"):
        node.add("hostProcess")
    for v in pod.get("volumes") or []:
        if "hostPath" in v:
            node.add("hostPath")
        if "secret" in v:
            reach.add(f"secret {v['secret'].get('secretName')}")
        for src in (v.get("projected") or {}).get("sources") or []:
            if "secret" in src:
                reach.add(f"secret {src['secret'].get('name')}")
        if other := set(v) - PLAIN - {"hostPath", "secret", "projected"}:
            reach.add(f"volume {sorted(other)} {v['name']}")
    for c in [*(pod.get("containers") or []), *(pod.get("initContainers") or [])]:
        sc = c.get("securityContext") or {}
        if sc.get("privileged") or (sc.get("windowsOptions") or {}).get("hostProcess"):
            node.add("privileged")
        if (sc.get("capabilities") or {}).get("add"):
            node.add("capabilities")
        if any(p.get("hostPort") for p in c.get("ports") or []):
            node.add("hostPort")
        refs = [(e.get("valueFrom") or {}).get("secretKeyRef") for e in c.get("env") or []]
        refs += [e.get("secretRef") for e in c.get("envFrom") or []]
        reach |= {f"secret {r.get('name')}" for r in refs if r}
    return node, reach
