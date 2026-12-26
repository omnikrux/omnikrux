"""Any object and its events, turned into what the inspector shows: fields, compact tables
(sections) and conditions, with a `Link` to each object it points at.

`describe_resource` is pure: the route reads the object, its events and the lists that
`related_lists` names (a deployment's replica sets and pods, a node's pods, a service's endpoint
slices) and hands them in. A Secret is described by its key names and sizes only: no value, plain
or base64, and not the last-applied annotation that holds them."""

from dataclasses import dataclass

from pydantic import BaseModel

from omnikrux.resources.describe import (
    Condition,
    EventInfo,
    Link,
    conditions_of,
    controller_of,
    group_events,
    link_to,
    owner_link,
)
from omnikrux.resources.kind_rows import known_kind_key
from omnikrux.resources.kinds import KindSpec
from omnikrux.resources.quantity import parse_bytes
from omnikrux.resources.rows import StatusClass, pod_row
from omnikrux.resources.yaml_out import (
    is_secret_object,
    is_secret_resource,
    mask_secret,
    value_size,
)

GENERIC_NOTE = "The YAML tab shows the full object."
PODS = "pods"
REPLICASETS = "replicasets.apps"
ENDPOINT_SLICES = "endpointslices.discovery.k8s.io"
SERVICE_NAME_LABEL = "kubernetes.io/service-name"
ROLE_PREFIX = "node-role.kubernetes.io/"


def _node_amount(resource: str, value: object) -> str:
    """Memory-like node amounts as Gi or Mi, like the lists; anything else as reported."""
    text = _text(value)
    if resource not in ("memory", "ephemeral-storage") and not resource.startswith("hugepages-"):
        return text
    try:
        size = parse_bytes(text)
    except ValueError:
        return text
    for unit, step in (("Ti", 2**40), ("Gi", 2**30), ("Mi", 2**20)):
        if size >= step:
            return f"{size / step:.1f}".removesuffix(".0") + f" {unit}"
    return text


class Field(BaseModel):
    label: str
    value: str | None
    link: Link | None = None


class Cell(BaseModel):
    text: str | None
    link: Link | None = None
    cls: StatusClass | None = None


class Section(BaseModel):
    title: str
    columns: list[str]
    rows: list[list[Cell]]
    note: str | None = None  # why there are no rows, or where to look instead


class SecretKey(BaseModel):
    key: str
    size: int  # bytes of the decoded value


class ResourceDescribe(BaseModel):
    kind_key: str
    kind: str
    name: str
    namespace: str | None
    uid: str
    resource_version: str
    created_at: str | None
    fields: list[Field]
    sections: list[Section]
    conditions: list[Condition]
    labels: dict[str, str]
    annotations: dict[str, str]
    owner: Link | None
    events: list[EventInfo]
    events_error: str | None = None  # why `events` is empty when listing them failed
    secret_keys: list[SecretKey] | None = None  # Secrets only: names and sizes, never values
    # A workload's matchLabels as "k=v,k2=v2", for its pods' logs; None for other kinds, or
    # when it selects its pods with expressions.
    pod_selector: str | None = None


# --- what to read besides the object -------------------------------------------------------


@dataclass(frozen=True)
class RelatedList:
    key: str  # the kind key the items go under in `related`
    path: str  # the collection to GET
    params: tuple[tuple[str, str], ...]
    what: str  # the words for a failure: "list pods in demo"


def _resource(spec: KindSpec) -> tuple[str, str]:
    return spec.group, spec.plural


WORKLOADS = {
    ("apps", "deployments"),
    ("apps", "statefulsets"),
    ("apps", "daemonsets"),
    ("apps", "replicasets"),
}


def match_labels(obj: dict) -> str | None:
    """The object's `spec.selector` as a label selector ("k=v,k2=v2"); None when it can't be said
    that way (matchExpressions) or is empty."""
    selector = (obj.get("spec") or {}).get("selector") or {}
    labels = selector.get("matchLabels") or {}
    if not isinstance(labels, dict) or not labels or selector.get("matchExpressions"):
        return None
    return ",".join(f"{k}={v}" for k, v in labels.items())


def full_selector(obj: dict) -> str | None:
    """The object's `spec.selector` as a label selector, matchExpressions included; None when it
    selects nothing in particular (so no list should be read for it)."""
    selector = (obj.get("spec") or {}).get("selector") or {}
    labels = selector.get("matchLabels")
    parts = [f"{k}={v}" for k, v in labels.items()] if isinstance(labels, dict) else []
    for expr in selector.get("matchExpressions") or []:
        key, op, values = expr.get("key"), expr.get("operator"), expr.get("values") or []
        if not key:
            continue
        if op in ("In", "NotIn") and values:
            parts.append(f"{key} {op.lower()} ({','.join(map(str, values))})")
        elif op == "Exists":
            parts.append(key)
        elif op == "DoesNotExist":
            parts.append(f"!{key}")
    return ",".join(parts) or None


def related_lists(spec: KindSpec, obj: dict) -> list[RelatedList]:
    """The lists `describe_resource` needs for this object, read through the same client.
    Label selectors only narrow what is read: ownership is checked on what comes back."""
    md = obj.get("metadata") or {}
    namespace, name = md.get("namespace") or "", md.get("name") or ""
    resource = _resource(spec)
    if resource in WORKLOADS or resource == ("batch", "jobs"):
        selector = full_selector(obj)
        if selector is None:  # never every pod of the namespace for an object that selects none
            return []
        params = (("labelSelector", selector),)
        keys = (REPLICASETS, PODS) if resource == ("apps", "deployments") else (PODS,)
        paths = {
            REPLICASETS: f"/apis/apps/v1/namespaces/{namespace}/replicasets",
            PODS: f"/api/v1/namespaces/{namespace}/pods",
        }
        plural = {REPLICASETS: "replica sets", PODS: "pods"}
        return [RelatedList(k, paths[k], params, f"list {plural[k]} in {namespace}") for k in keys]
    if resource == ("", "nodes"):
        params = (("fieldSelector", f"spec.nodeName={name}"),)
        return [RelatedList(PODS, "/api/v1/pods", params, f"list the pods on {name}")]
    if resource == ("", "services"):
        params = (("labelSelector", f"{SERVICE_NAME_LABEL}={name}"),)
        path = f"/apis/discovery.k8s.io/v1/namespaces/{namespace}/endpointslices"
        return [RelatedList(ENDPOINT_SLICES, path, params, f"list endpoint slices in {namespace}")]
    return []


def event_uids(spec: KindSpec, obj: dict) -> list[str]:
    """The `involvedObject.uid`s of the object's events. The kubelet records a node's events
    under the node's name, so a node is asked for by both."""
    md = obj.get("metadata") or {}
    uids = [md.get("uid") or ""]
    if _resource(spec) == ("", "nodes") and md.get("name"):
        uids.append(md["name"])
    return [u for u in dict.fromkeys(uids) if u]


# --- describe -------------------------------------------------------------------------------


def describe_resource(
    spec: KindSpec,
    obj: dict,
    events: list[dict],
    related: dict[str, list[dict]],
    related_errors: dict[str, str] | None = None,
) -> ResourceDescribe:
    """What the inspector shows for `obj` of `spec`. `related` holds the lists `related_lists`
    names, by key; a list that couldn't be read is in `related_errors` (its words) instead."""
    secret = is_secret_resource(spec) or is_secret_object(obj)
    shown = mask_secret(obj) if secret else obj  # no value, and no last-applied annotation
    md = shown.get("metadata") or {}
    namespace = md.get("namespace") if spec.namespaced else None
    owner_ref = controller_of(shown)
    owner = owner_link(owner_ref, namespace) if owner_ref else None
    fields = []
    if owner_ref:
        text = f"{owner_ref.get('kind') or ''} {owner_ref.get('name') or ''}".strip()
        fields.append(Field(label="Controlled by", value=text or None, link=owner))
    ctx = _Context(_resource(spec), namespace or "", related, related_errors or {})
    describer = _DESCRIBERS.get(ctx.resource, _generic)
    extra_fields, sections = describer(shown, ctx)
    return ResourceDescribe(
        kind_key=spec.key,
        kind=spec.kind,
        name=md.get("name") or "",
        namespace=namespace,
        uid=md.get("uid") or "",
        resource_version=md.get("resourceVersion") or "",
        created_at=md.get("creationTimestamp"),
        fields=fields + extra_fields,
        sections=sections,
        # FailureTarget only says the same as Failed, one step earlier.
        conditions=[
            c
            for c in conditions_of(shown)
            if not (c.type == "FailureTarget" and _failed_job(shown))
            and ctx.resource != ("argoproj.io", "applications")
        ],
        labels=md.get("labels") or {},
        annotations=md.get("annotations") or {},
        owner=owner,
        events=group_events(events),
        secret_keys=_secret_keys(obj) if secret else None,
        pod_selector=match_labels(shown) if ctx.resource in WORKLOADS else None,
    )


@dataclass
class _Context:
    resource: tuple[str, str]  # (group, plural)
    namespace: str
    related: dict[str, list[dict]]
    errors: dict[str, str]

    def items(self, key: str) -> list[dict]:
        return [i for i in self.related.get(key) or [] if isinstance(i, dict)]

    def note(self, key: str, empty: str) -> str | None:
        """A section's note: why its list couldn't be read, else `empty` (shown when no rows)."""
        return self.errors.get(key, empty)


def _text(value: object) -> str | None:
    return None if value is None or value == "" else str(value)


def _count(value: object) -> int:
    return value if isinstance(value, int) and not isinstance(value, bool) else 0


def _uid(obj: dict) -> str:
    return (obj.get("metadata") or {}).get("uid") or ""


def _owned_by(obj: dict, uids: set[str]) -> bool:
    refs = (obj.get("metadata") or {}).get("ownerReferences") or []
    return any(isinstance(r, dict) and r.get("uid") in uids for r in refs)


def _by_place(objs: list[dict]) -> list[dict]:
    def place(o: dict) -> tuple[str, str]:
        md = o.get("metadata") or {}
        return md.get("namespace") or "", md.get("name") or ""

    return sorted(objs, key=place)


def _selector_text(selector: object) -> str | None:
    if not isinstance(selector, dict):
        return None
    parts = [f"{k}={v}" for k, v in (selector.get("matchLabels") or {}).items()]
    for expr in selector.get("matchExpressions") or []:
        if not isinstance(expr, dict):
            continue
        values = expr.get("values") or []
        suffix = f" ({', '.join(str(v) for v in values)})" if values else ""
        parts.append(f"{expr.get('key')} {expr.get('operator')}{suffix}")
    return ",".join(parts) or None


def _images(obj: dict) -> str | None:
    containers = (((obj.get("spec") or {}).get("template") or {}).get("spec") or {}).get(
        "containers"
    )
    images = [c.get("image") for c in containers or [] if isinstance(c, dict) and c.get("image")]
    return ", ".join(images) or None


def _strategy(strategy: object) -> str | None:
    if not isinstance(strategy, dict) or not strategy.get("type"):
        return None
    rolling = strategy.get("rollingUpdate") or {}
    parts = []
    if rolling.get("maxSurge") is not None:
        parts.append(f"max surge {rolling['maxSurge']}")
    if rolling.get("maxUnavailable") is not None:
        parts.append(f"max unavailable {rolling['maxUnavailable']}")
    if rolling.get("partition"):
        parts.append(f"partition {rolling['partition']}")
    return strategy["type"] + (f" ({', '.join(parts)})" if parts else "")


POD_ROWS = 200  # a describe lists at most this many pods; the note says how many there are


def _pods_note(pods: list[dict], empty: str | None) -> str | None:
    if not pods:
        return empty
    return f"Showing {POD_ROWS} of {len(pods)} pods." if len(pods) > POD_ROWS else None


def _pod_rows(pods: list[dict], *, namespace_column: bool) -> list[list[Cell]]:
    rows = []
    for pod in _by_place(pods)[:POD_ROWS]:
        md = pod.get("metadata") or {}
        columns = pod_row(pod, "").columns
        namespace = md.get("namespace") or ""
        name = Cell(text=md.get("name") or "", link=link_to(PODS, namespace, md.get("name")))
        status = Cell(text=columns["status"], cls=columns["status_class"])
        ready, restarts = Cell(text=columns["ready"]), Cell(text=str(columns["restarts"]))
        if namespace_column:
            rows.append([name, Cell(text=namespace), status, ready, restarts])
        else:
            node = columns["node"]
            rows.append(
                [name, status, ready, restarts, Cell(text=node, link=link_to("nodes", None, node))]
            )
    return rows


# --- per kind: (fields, sections) -----------------------------------------------------------


def _replicas(resource: tuple[str, str], obj: dict) -> str:
    spec, status = obj.get("spec") or {}, obj.get("status") or {}
    desired = spec.get("replicas") if isinstance(spec.get("replicas"), int) else 1
    ready = _count(status.get("readyReplicas"))
    if resource == ("apps", "deployments"):
        updated, available = status.get("updatedReplicas"), status.get("availableReplicas")
        return (
            f"{desired} desired, {_count(updated)} updated, {ready} ready, "
            f"{_count(available)} available"
        )
    if resource == ("apps", "daemonsets"):
        counts = [
            ("desired", "desiredNumberScheduled"),
            ("current", "currentNumberScheduled"),
            ("ready", "numberReady"),
            ("updated", "updatedNumberScheduled"),
            ("available", "numberAvailable"),
        ]
        return ", ".join(f"{_count(status.get(field))} {word}" for word, field in counts)
    field = "currentReplicas" if resource == ("apps", "statefulsets") else "replicas"
    return f"{desired} desired, {_count(status.get(field))} current, {ready} ready"


def _workload(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    spec = obj.get("spec") or {}
    strategy = spec.get("strategy") or spec.get("updateStrategy")
    fields = [
        Field(label="Replicas", value=_replicas(ctx.resource, obj)),
        Field(label="Strategy", value=_strategy(strategy)),
        Field(label="Selector", value=_selector_text(spec.get("selector"))),
        Field(label="Images", value=_images(obj)),
    ]
    if ctx.resource == ("apps", "statefulsets"):
        fields += [
            Field(label="Service name", value=_text(spec.get("serviceName"))),
            Field(label="Pod management", value=_text(spec.get("podManagementPolicy"))),
        ]
    sections = []
    owners = {_uid(obj)} - {""}
    if ctx.resource == ("apps", "statefulsets"):
        claims = [
            [
                Cell(text=_text((c.get("metadata") or {}).get("name"))),
                Cell(
                    text=_text(
                        (((c.get("spec") or {}).get("resources") or {}).get("requests") or {}).get(
                            "storage"
                        )
                    )
                ),
                Cell(text=_text((c.get("spec") or {}).get("storageClassName"))),
            ]
            for c in spec.get("volumeClaimTemplates") or []
            if isinstance(c, dict)
        ]
        if claims:
            sections.append(
                Section(
                    title="Volume claims",
                    columns=["Name", "Size", "Storage class"],
                    rows=claims,
                    note=None,
                )
            )
    if ctx.resource == ("apps", "deployments"):  # its pods belong to its replica sets
        sets = sorted(
            (rs for rs in ctx.items(REPLICASETS) if _owned_by(rs, owners)),
            key=_revision,
            reverse=True,
        )
        sections.append(
            Section(
                title="Replica sets",
                columns=["Name", "Revision", "Ready", "Created"],
                rows=[_replicaset_row(rs, ctx.namespace) for rs in sets],
                note=None if sets else ctx.note(REPLICASETS, "No replica sets."),
            )
        )
        owners = {_uid(rs) for rs in sets} - {""}
    pods = [p for p in ctx.items(PODS) if _owned_by(p, owners)]
    empty = ctx.note(PODS, "No pods.")
    if ctx.resource == ("apps", "deployments"):  # without its replica sets, no pod can be told
        empty = ctx.errors.get(REPLICASETS) or empty
    sections.append(
        Section(
            title="Pods",
            columns=["Name", "Status", "Ready", "Restarts", "Node"],
            rows=_pod_rows(pods, namespace_column=False),
            note=_pods_note(pods, empty),
        )
    )
    return fields, sections


def _revision(rs: dict) -> int:
    value = ((rs.get("metadata") or {}).get("annotations") or {}).get(
        "deployment.kubernetes.io/revision"
    )
    try:
        return int(value)
    except (TypeError, ValueError):
        return -1


def _replicaset_row(rs: dict, namespace: str) -> list[Cell]:
    md, spec, status = rs.get("metadata") or {}, rs.get("spec") or {}, rs.get("status") or {}
    desired = spec.get("replicas") if isinstance(spec.get("replicas"), int) else 1
    revision = _revision(rs)
    return [
        Cell(text=md.get("name") or "", link=link_to(REPLICASETS, namespace, md.get("name"))),
        Cell(text=str(revision) if revision >= 0 else None),
        Cell(text=f"{_count(status.get('readyReplicas'))}/{desired}"),
        Cell(text=md.get("creationTimestamp")),
    ]


def _node(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    md, spec, status = obj.get("metadata") or {}, obj.get("spec") or {}, obj.get("status") or {}
    labels = md.get("labels") or {}
    roles = sorted(k[len(ROLE_PREFIX) :] for k in labels if k.startswith(ROLE_PREFIX))
    roles = [r for r in roles if r] or (
        [labels["kubernetes.io/role"]] if labels.get("kubernetes.io/role") else []
    )
    info = status.get("nodeInfo") or {}
    addresses = [
        f"{a.get('type')} {a.get('address')}"
        for a in status.get("addresses") or []
        if isinstance(a, dict) and a.get("address")
    ]
    platform = (
        f"{info['operatingSystem']}/{info['architecture']}"
        if info.get("operatingSystem") and info.get("architecture")
        else None
    )
    fields = [
        Field(label="Roles", value=", ".join(roles) or None),
        Field(label="Addresses", value=", ".join(addresses) or None),
        Field(label="OS image", value=_text(info.get("osImage"))),
        Field(label="Kernel", value=_text(info.get("kernelVersion"))),
        Field(label="Kubelet", value=_text(info.get("kubeletVersion"))),
        Field(label="Container runtime", value=_text(info.get("containerRuntimeVersion"))),
        Field(label="Platform", value=platform),
        Field(
            label="Scheduling",
            value="Cordoned: new pods aren't scheduled here"
            if spec.get("unschedulable")
            else "Schedulable",
        ),
    ]
    capacity, allocatable = status.get("capacity") or {}, status.get("allocatable") or {}
    resources = list(dict.fromkeys([*capacity, *allocatable]))
    taints = [t for t in spec.get("taints") or [] if isinstance(t, dict)]
    name = md.get("name") or ""
    pods = [p for p in ctx.items(PODS) if (p.get("spec") or {}).get("nodeName") == name]
    sections = [
        Section(
            title="Capacity",
            columns=["Resource", "Capacity", "Allocatable"],
            rows=[
                [
                    Cell(text=r),
                    Cell(text=_node_amount(r, capacity.get(r))),
                    Cell(text=_node_amount(r, allocatable.get(r))),
                ]
                for r in resources
            ],
            note=None if resources else "The node reports no capacity.",
        ),
        Section(
            title="Taints",
            columns=["Key", "Value", "Effect"],
            rows=[
                [
                    Cell(text=_text(t.get("key"))),
                    Cell(text=_text(t.get("value"))),
                    Cell(text=_text(t.get("effect"))),
                ]
                for t in taints
            ],
            note=None if taints else "No taints.",
        ),
        Section(
            title="Pods",
            columns=["Name", "Namespace", "Status", "Ready", "Restarts"],
            rows=_pod_rows(pods, namespace_column=True),
            note=_pods_note(pods, ctx.note(PODS, "No pods run on this node.")),
        ),
    ]
    return fields, sections


def _no_endpoints_why(spec: dict) -> str:
    if spec.get("type") == "ExternalName":
        return "An ExternalName service has no endpoints: it points at another name."
    if not spec.get("selector"):
        return "This service has no selector, so endpoints are added by hand."
    return "No pod matches the selector, or none is ready."


def _service(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    md, spec, status = obj.get("metadata") or {}, obj.get("spec") or {}, obj.get("status") or {}
    ips = spec.get("clusterIPs") or ([spec["clusterIP"]] if spec.get("clusterIP") else [])
    external = [
        i.get("ip") or i.get("hostname")
        for i in (status.get("loadBalancer") or {}).get("ingress") or []
        if isinstance(i, dict) and (i.get("ip") or i.get("hostname"))
    ]
    external += [str(a) for a in spec.get("externalIPs") or []]
    if spec.get("externalName"):
        external.append(spec["externalName"])
    selector = spec.get("selector") or {}
    fields = [
        Field(label="Type", value=spec.get("type") or "ClusterIP"),
        Field(label="Cluster IPs", value=", ".join(ips) or None),
        Field(label="External", value=", ".join(external) or None),
        Field(label="Selector", value=",".join(f"{k}={v}" for k, v in selector.items()) or None),
        Field(label="Session affinity", value=_text(spec.get("sessionAffinity"))),
    ]
    ports = [
        [
            Cell(text=_text(p.get("name"))),
            Cell(text=_text(p.get("port"))),
            Cell(text=_text(p.get("targetPort"))),
            Cell(text=_text(p.get("nodePort"))),
            Cell(text=p.get("protocol") or "TCP"),
        ]
        for p in spec.get("ports") or []
        if isinstance(p, dict)
    ]
    name = md.get("name") or ""
    slices = [
        s
        for s in _by_place(ctx.items(ENDPOINT_SLICES))
        if ((s.get("metadata") or {}).get("labels") or {}).get(SERVICE_NAME_LABEL) == name
    ]
    endpoints = [row for s in slices for row in _endpoint_rows(s, ctx.namespace)]
    sections = [
        Section(
            title="Ports",
            columns=["Name", "Port", "Target port", "Node port", "Protocol"],
            rows=ports,
            note=None if ports else "No ports.",
        ),
        Section(
            title="Endpoints",
            columns=["Address", "Ready", "Pod", "Node", "Ports"],
            rows=endpoints,
            note=None if endpoints else ctx.note(ENDPOINT_SLICES, _no_endpoints_why(spec)),
        ),
    ]
    return fields, sections


def _endpoint_rows(endpoint_slice: dict, namespace: str) -> list[list[Cell]]:
    ports = ", ".join(
        f"{p['name'] + ' ' if p.get('name') else ''}{p.get('port')}/{p.get('protocol') or 'TCP'}"
        for p in endpoint_slice.get("ports") or []
        if isinstance(p, dict)
    )
    rows = []
    for endpoint in endpoint_slice.get("endpoints") or []:
        if not isinstance(endpoint, dict):
            continue
        # A missing `ready` is an unknown state, which consumers treat as ready.
        ready = (endpoint.get("conditions") or {}).get("ready") is not False
        target = endpoint.get("targetRef") or {}
        target_link = link_to(
            known_kind_key("v1", target.get("kind")),
            target.get("namespace") or namespace,
            target.get("name"),
        )
        node = endpoint.get("nodeName")
        for address in endpoint.get("addresses") or []:
            rows.append(
                [
                    Cell(text=str(address)),
                    Cell(text="Ready" if ready else "Not ready", cls="ok" if ready else "warn"),
                    Cell(text=_text(target.get("name")), link=target_link),
                    Cell(text=_text(node), link=link_to("nodes", None, node)),
                    Cell(text=ports or None),
                ]
            )
    return rows


def _configmap(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    data = obj.get("data") or {}
    binary = obj.get("binaryData") or {}
    rows = [[Cell(text=str(k)), Cell(text=None if v is None else str(v))] for k, v in data.items()]
    rows += [
        [Cell(text=str(k)), Cell(text=f"{value_size(v, encoded=True)} bytes of binary data")]
        for k, v in binary.items()
    ]
    section = Section(
        title="Data", columns=["Key", "Value"], rows=rows, note=None if rows else "No data."
    )
    return [], [section]


def _secret(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    return [Field(label="Type", value=_text(obj.get("type")))], []


def _secret_keys(obj: dict) -> list[SecretKey]:
    """Each key with the size of its value, read from the unmasked object; never the value."""
    sizes: dict[str, int] = {}
    for field, encoded in (("data", True), ("stringData", False)):
        values = obj.get(field)
        if isinstance(values, dict):
            for key, value in values.items():
                sizes[str(key)] = value_size(value, encoded=encoded)
    return [SecretKey(key=key, size=size) for key, size in sorted(sizes.items())]


def _backend(backend: object, namespace: str) -> Cell:
    if not isinstance(backend, dict):
        return Cell(text=None)
    if isinstance(service := backend.get("service"), dict):
        port = service.get("port") or {}
        number = port.get("number") if port.get("number") is not None else port.get("name")
        name = service.get("name") or ""
        text = f"{name}:{number}" if number is not None else name
        return Cell(text=text, link=link_to("services", namespace, name))
    if isinstance(resource := backend.get("resource"), dict):
        group = resource.get("apiGroup") or ""
        key = known_kind_key(f"{group}/v1" if group else "v1", resource.get("kind"))
        return Cell(
            text=f"{resource.get('kind')} {resource.get('name')}",
            link=link_to(key, namespace, resource.get("name")),
        )
    return Cell(text=None)


def _ingress(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    md, spec, status = obj.get("metadata") or {}, obj.get("spec") or {}, obj.get("status") or {}
    address = [
        i.get("ip") or i.get("hostname")
        for i in (status.get("loadBalancer") or {}).get("ingress") or []
        if isinstance(i, dict) and (i.get("ip") or i.get("hostname"))
    ]
    default = _backend(spec.get("defaultBackend"), ctx.namespace)
    fields = [
        Field(
            label="Class",
            value=spec.get("ingressClassName")
            or (md.get("annotations") or {}).get("kubernetes.io/ingress.class"),
        ),
        Field(label="Address", value=", ".join(address) or None),
        Field(label="Default backend", value=default.text, link=default.link),
    ]
    rules = []
    for rule in spec.get("rules") or []:
        if not isinstance(rule, dict):
            continue
        host = rule.get("host") or "*"
        paths = [p for p in (rule.get("http") or {}).get("paths") or [] if isinstance(p, dict)]
        if not paths:
            rules.append([Cell(text=host), Cell(text=None), Cell(text=None)])
        for path in paths:
            backend = _backend(path.get("backend"), ctx.namespace)
            rules.append([Cell(text=host), Cell(text=path.get("path") or "/"), backend])
    sections = [
        Section(
            title="Rules",
            columns=["Host", "Path", "Backend"],
            rows=rules,
            note=None if rules else "No rules: everything goes to the default backend.",
        )
    ]
    tls = [t for t in spec.get("tls") or [] if isinstance(t, dict)]
    if tls:
        sections.append(
            Section(
                title="TLS",
                columns=["Hosts", "Secret"],
                rows=[
                    [
                        Cell(text=", ".join(t.get("hosts") or []) or None),
                        Cell(
                            text=_text(t.get("secretName")),
                            link=link_to("secrets", ctx.namespace, t.get("secretName")),
                        ),
                    ]
                    for t in tls
                ],
            )
        )
    return fields, sections


def _pvc(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    spec, status = obj.get("spec") or {}, obj.get("status") or {}
    volume = spec.get("volumeName")
    fields = [
        Field(label="Status", value=_text(status.get("phase"))),
        Field(label="Volume", value=_text(volume), link=link_to("persistentvolumes", None, volume)),
        Field(label="Capacity", value=_text((status.get("capacity") or {}).get("storage"))),
        Field(
            label="Requested",
            value=_text(((spec.get("resources") or {}).get("requests") or {}).get("storage")),
        ),
        Field(label="Access modes", value=", ".join(spec.get("accessModes") or []) or None),
        Field(label="Storage class", value=_text(spec.get("storageClassName"))),
        Field(label="Volume mode", value=_text(spec.get("volumeMode"))),
    ]
    return fields, []


def _event(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    involved = obj.get("involvedObject") or obj.get("regarding") or {}
    series = obj.get("series") or {}
    source = obj.get("reportingController") or (obj.get("source") or {}).get("component")
    count = series.get("count") or obj.get("count")
    fields = [
        Field(
            label="Object",
            value=f"{involved.get('kind') or ''} {involved.get('name') or ''}".strip() or None,
            link=owner_link(involved, involved.get("namespace")),
        ),
        Field(label="Type", value=_text(obj.get("type"))),
        Field(label="Reason", value=_text(obj.get("reason"))),
        Field(label="Message", value=_text(obj.get("message") or obj.get("note"))),
        Field(label="Count", value=_text(count)),
        Field(label="First seen", value=_text(obj.get("firstTimestamp") or obj.get("eventTime"))),
        Field(
            label="Last seen",
            value=_text(
                obj.get("lastTimestamp") or series.get("lastObservedTime") or obj.get("eventTime")
            ),
        ),
        Field(label="Source", value=_text(source)),
    ]
    return fields, []


def _failed_job(obj: dict) -> bool:
    return any(
        isinstance(c, dict) and c.get("type") == "Failed" and c.get("status") == "True"
        for c in (obj.get("status") or {}).get("conditions") or []
    )


def _job(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    spec, status = obj.get("spec") or {}, obj.get("status") or {}
    wanted = spec.get("completions")
    done = _count(status.get("succeeded"))
    fields = [
        # No target: a work-queue Job is done when one pod succeeds.
        Field(
            label="Completions",
            value=f"{done} of {wanted}" if wanted is not None else f"{done} succeeded",
        ),
        Field(label="Parallelism", value=_text(spec.get("parallelism"))),
        Field(label="Backoff limit", value=_text(spec.get("backoffLimit"))),
        Field(
            label="Pods",
            value=(
                f"{_count(status.get('active'))} running, {done} succeeded, "
                f"{_count(status.get('failed'))} failed"
            ),
        ),
        *(
            [Field(label="Suspended", value="Yes, no pods run until it is resumed")]
            if spec.get("suspend")
            else []
        ),
        Field(label="Started", value=_text(status.get("startTime"))),
        Field(label="Finished", value=_text(status.get("completionTime"))),
        Field(label="Images", value=_images(obj)),
    ]
    failed = next(
        (
            c
            for c in status.get("conditions") or []
            if c.get("type") == "Failed" and c.get("status") == "True"
        ),
        None,
    )
    if failed:  # the reason a person needs first
        text = ": ".join(x for x in (failed.get("reason"), failed.get("message")) if x)
        fields.insert(0, Field(label="Why it failed", value=text or None))
    pods = [p for p in ctx.items(PODS) if _owned_by(p, {_uid(obj)} - {""})]
    pods_section = Section(
        title="Pods",
        columns=["Name", "Status", "Ready", "Restarts", "Node"],
        rows=_pod_rows(pods, namespace_column=False),
        note=_pods_note(pods, ctx.note(PODS, "No pods.")),
    )
    return fields, [pods_section]


def _cronjob(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    spec, status = obj.get("spec") or {}, obj.get("status") or {}
    active = [a.get("name") for a in status.get("active") or [] if isinstance(a, dict)]
    return [
        Field(label="Schedule", value=_text(spec.get("schedule"))),
        Field(label="Time zone", value=_text(spec.get("timeZone")) or "Cluster time"),
        Field(label="Suspended", value="Yes, no new runs" if spec.get("suspend") else "No"),
        Field(label="Last run", value=_text(status.get("lastScheduleTime")) or "Never run"),
        Field(label="Last success", value=_text(status.get("lastSuccessfulTime")) or "None yet"),
        Field(label="Running now", value=", ".join(active) if active else "None"),
        Field(label="Overlap", value=_text(spec.get("concurrencyPolicy"))),
        Field(
            label="Images",
            value=_images({"spec": (spec.get("jobTemplate") or {}).get("spec") or {}}),
        ),
    ], []


_METRIC_KEYS = {
    "Resource": "resource",
    "ContainerResource": "containerResource",
    "Pods": "pods",
    "Object": "object",
    "External": "external",
}


def _metric_name(entry: dict) -> str:
    key = _METRIC_KEYS.get(entry.get("type") or "")
    body = entry.get(key) if key else None
    if not isinstance(body, dict):
        return _text(entry.get("type")) or "Unknown"
    name = body.get("name") or (body.get("metric") or {}).get("name") or ""
    if key == "containerResource":
        name = f"{body.get('container') or ''} {name}".strip()
    if key == "object":
        target = body.get("describedObject") or {}
        name = f"{target.get('kind') or ''} {target.get('name') or ''}: {name}".strip()
    return name or entry.get("type") or "Unknown"


def _metric_value(value: object) -> str | None:
    """One side of a metric ("Now" or "Target"): a percentage, an average or a plain value."""
    if not isinstance(value, dict):
        return None
    if value.get("averageUtilization") is not None:
        return f"{value['averageUtilization']}%"
    if value.get("averageValue") is not None:
        return f"{value['averageValue']} average"
    return _text(value.get("value"))


def _hpa_metrics(spec: dict, status: dict) -> Section:
    current = {
        (m.get("type"), _metric_name(m)): m
        for m in status.get("currentMetrics") or []
        if isinstance(m, dict)
    }
    rows = []
    for m in spec.get("metrics") or []:
        if not isinstance(m, dict):
            continue
        key = _METRIC_KEYS.get(m.get("type") or "")
        wanted = (m.get(key) or {}).get("target") if key else None
        seen = current.get((m.get("type"), _metric_name(m)))
        now = _metric_value(((seen or {}).get(key) or {}).get("current")) if key else None
        rows.append(
            [
                Cell(text=_metric_name(m)),
                Cell(text=now or "Not reported"),
                Cell(text=_metric_value(wanted)),
            ]
        )
    return Section(
        title="Metrics",
        columns=["Metric", "Now", "Target"],
        rows=rows,
        note=None if rows else "No metrics are set.",
    )


def _hpa_replicas(status: dict) -> str:
    now, wanted = _count(status.get("currentReplicas")), _count(status.get("desiredReplicas"))
    active = next(
        (
            c
            for c in status.get("conditions") or []
            if isinstance(c, dict) and c.get("type") == "ScalingActive"
        ),
        {},
    )
    # Until the autoscaler can work out a target, desiredReplicas is a 0 that wants nothing.
    if wanted == 0 and active.get("status") != "True" and active.get("reason") != "ScalingDisabled":
        return f"{now} now, wanted not worked out yet"
    return f"{now} now, {wanted} wanted"


def _hpa(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    spec, status = obj.get("spec") or {}, obj.get("status") or {}
    ref = spec.get("scaleTargetRef") or {}
    target = f"{ref.get('kind') or ''} {ref.get('name') or ''}".strip()
    return [
        Field(label="Scales", value=target or None),
        Field(
            label="Replicas",
            value=_hpa_replicas(status),
        ),
        Field(
            label="Range",
            value=f"{_text(spec.get('minReplicas')) or '1'} to {_text(spec.get('maxReplicas'))}",
        ),
    ], [_hpa_metrics(spec, status)]


def _pdb(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    spec, status = obj.get("spec") or {}, obj.get("status") or {}
    keep = (
        f"At least {spec['minAvailable']} must stay up"
        if spec.get("minAvailable") is not None
        else f"At most {spec['maxUnavailable']} may be down"
        if spec.get("maxUnavailable") is not None
        else None
    )
    return [
        Field(label="Rule", value=keep),
        Field(label="Selector", value=_selector_text(spec.get("selector"))),
        Field(
            label="Pods healthy",
            value=(
                f"{_count(status.get('currentHealthy'))} of {_count(status.get('expectedPods'))}, "
                f"{_count(status.get('desiredHealthy'))} needed"
            )
            if "expectedPods" in status
            else None,
        ),
        Field(
            label="Disruptions allowed",
            value=str(_count(status.get("disruptionsAllowed")))
            if "expectedPods" in status
            else None,
        ),
    ], []


def _peer_text(peer: object) -> str:
    if not isinstance(peer, dict):
        return "Unknown peer"
    block = peer.get("ipBlock")
    if isinstance(block, dict):
        text = f"IP block {block.get('cidr')}"
        gone = block.get("except") or []
        return f"{text} except {', '.join(gone)}" if gone else text
    pods, spaces = peer.get("podSelector"), peer.get("namespaceSelector")
    if pods is None and spaces is None:
        return "Anywhere"
    # An empty selector matches everything; both in one peer are ANDed.
    who = f"Pods with {labels}" if (labels := _selector_text(pods)) else "Every pod"
    if spaces is None:
        return f"{who} in this namespace"
    where = f"namespaces with {labels}" if (labels := _selector_text(spaces)) else "every namespace"
    return f"{who} in {where}"


def _port_text(port: object) -> str:
    if not isinstance(port, dict):
        return "All ports"
    number, end = port.get("port"), port.get("endPort")
    if number is None:
        protocol = port.get("protocol")
        return f"All {protocol} ports" if protocol else "All ports"
    where = f"{number}-{end}" if end is not None else f"{number}"
    return f"{where}/{port.get('protocol') or 'TCP'}"


def _network_policy(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    spec = obj.get("spec") or {}
    selector = _selector_text(spec.get("podSelector"))
    # Kubernetes treats a policy with no types as Ingress, plus Egress when it has egress rules.
    types = spec.get("policyTypes") or ["Ingress", *(["Egress"] if spec.get("egress") else [])]
    rows = []
    for direction, key, peers_key, nothing in (
        ("Ingress", "ingress", "from", "Nothing allowed in"),
        ("Egress", "egress", "to", "Nothing allowed out"),
    ):
        if direction not in types:
            continue
        rules = [r for r in spec.get(key) or [] if isinstance(r, dict)]
        if not rules:
            rows.append([Cell(text=direction), Cell(text=nothing), Cell(text=None)])
        for rule in rules:
            peers = [_peer_text(x) for x in rule.get(peers_key) or []] or ["Anywhere"]
            ports = [_port_text(x) for x in rule.get("ports") or []] or ["All ports"]
            rows.append(
                [Cell(text=direction), Cell(text="; ".join(peers)), Cell(text=", ".join(ports))]
            )
    return [
        Field(label="Applies to", value=selector or "Every pod in the namespace"),
    ], [Section(title="Rules", columns=["Direction", "From or to", "Ports"], rows=rows, note=None)]


def _role(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    rules = [r for r in obj.get("rules") or [] if isinstance(r, dict)]
    rows = [
        [
            Cell(text=", ".join(r.get("resources") or r.get("nonResourceURLs") or []) or None),
            Cell(text=", ".join(r.get("verbs") or []) or None),
            Cell(text=", ".join(g or "core" for g in r.get("apiGroups") or []) or None),
            Cell(text=", ".join(r.get("resourceNames") or []) or None),
        ]
        for r in rules
    ]
    columns = ["Resources", "Verbs", "API groups", "Only these names"]
    if not any(r.get("resourceNames") for r in rules):  # a column of empty cells says nothing
        columns, rows = columns[:3], [row[:3] for row in rows]
    fields = []
    selectors = ((obj.get("aggregationRule") or {}).get("clusterRoleSelectors")) or []
    if selectors:
        text = " or ".join(_selector_text(x) or "any" for x in selectors)
        fields.append(Field(label="Collected from other roles", value=f"Roles with {text}"))
    note = None
    if not rows:
        note = (
            "Its rules are collected from other roles."
            if selectors
            else "No rules: this grants nothing."
        )
    return fields, [Section(title="Rules", columns=columns, rows=rows, note=note)]


def _binding(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    ref = obj.get("roleRef") or {}
    cluster_wide = ref.get("kind") == "ClusterRole"
    role_key = (
        "clusterroles.rbac.authorization.k8s.io"
        if cluster_wide
        else "roles.rbac.authorization.k8s.io"
    )
    namespace = None if cluster_wide else ctx.namespace
    rows = [
        [
            Cell(text=_text(s.get("kind"))),
            Cell(text=_text(s.get("name"))),
            Cell(text=_text(s.get("namespace"))),
        ]
        for s in obj.get("subjects") or []
        if isinstance(s, dict)
    ]
    section = Section(
        title="Who gets it",
        columns=["Kind", "Name", "Namespace"],
        rows=rows,
        note=None if rows else "No subjects: nobody gets this role.",
    )
    return [
        Field(
            label="Role",
            value=f"{ref.get('kind') or ''} {ref.get('name') or ''}".strip() or None,
            link=link_to(role_key, namespace, ref.get("name")) if ref.get("name") else None,
        )
    ], [section]


def _namespace(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    return [Field(label="Phase", value=_text((obj.get("status") or {}).get("phase")))], []


def _generic(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    md = obj.get("metadata") or {}
    fields = []
    if finalizers := md.get("finalizers"):
        fields.append(Field(label="Finalizers", value=", ".join(str(f) for f in finalizers)))
    if deleting := md.get("deletionTimestamp"):
        fields.append(Field(label="Being deleted since", value=str(deleting)))
    note = Section(title="Spec and status", columns=[], rows=[], note=GENERIC_NOTE)
    return fields, [note]


# --- Argo CD and Flux ---------------------------------------------------------------------------

ARGO_REFRESH = "argocd.argoproj.io/refresh"
FLUX_REQUESTED = "reconcile.fluxcd.io/requestedAt"
THIS_CLUSTER = ("https://kubernetes.default.svc", "in-cluster")
FLUX_SOURCES = {
    "GitRepository": "gitrepositories",
    "OCIRepository": "ocirepositories",
    "HelmRepository": "helmrepositories",
    "HelmChart": "helmcharts",
    "Bucket": "buckets",
}


def out_of_sync(app: dict) -> list[dict]:
    """The objects of an Application that differ from its source. `extra`: only in the cluster."""
    return [
        {
            "kind": r.get("kind") or "",
            "namespace": r.get("namespace") or "",
            "name": r.get("name") or "",
            "extra": r.get("requiresPruning") is True,
        }
        for r in (app.get("status") or {}).get("resources") or []
        if r.get("status") == "OutOfSync"
    ]


def named(r: dict) -> str:
    return (
        f"{r['kind']} {r['namespace']}/{r['name']}"
        if r["namespace"]
        else f"{r['kind']} {r['name']}"
    )


def argo_revisions(app: dict) -> list[str]:
    """What the last comparison was made with, one per source."""
    sync = (app.get("status") or {}).get("sync") or {}
    return [r for r in sync.get("revisions") or [sync.get("revision")] if r]


def argo_target(app: dict, this: str = "this cluster") -> tuple[str, bool]:
    """(where an Application deploys to in words, whether that is the cluster it lives in)."""
    to = (app.get("spec") or {}).get("destination") or {}
    cluster = to.get("name") or to.get("server") or "an unknown cluster"
    here = cluster in THIS_CLUSTER
    where = this if here else f"cluster {cluster}"
    return where + (f", namespace {to['namespace']}" if to.get("namespace") else ""), here


def flux_target(obj: dict, this: str = "this cluster") -> tuple[str, bool]:
    spec = obj.get("spec") or {}
    here = not spec.get("kubeConfig")
    where = this if here else "another cluster, set by its own kubeConfig"
    namespace = spec.get("targetNamespace")
    return where + (f", namespace {namespace}" if namespace else ""), here


def flux_revision(obj: dict) -> str | None:
    status = obj.get("status") or {}
    history = status.get("history") or [{}]  # a HelmRelease's, newest first
    artifact = (status.get("artifact") or {}).get("revision")
    return status.get("lastAppliedRevision") or history[0].get("chartVersion") or artifact


def flux_waiting(obj: dict) -> bool:
    """Someone asked for a reconcile that Flux has not done yet."""
    asked = ((obj.get("metadata") or {}).get("annotations") or {}).get(FLUX_REQUESTED)
    return bool(asked) and asked != (obj.get("status") or {}).get("lastHandledReconcileAt")


def _argo_source(source: dict) -> str:
    at = source.get("chart") or source.get("path") or source.get("ref") or ""
    parts = [source.get("repoURL"), at, source.get("targetRevision")]
    return " ".join(str(p) for p in parts if p)


def _argo_result(app: dict) -> str | None:
    if app.get("operation"):
        return "Asked for, not started yet"
    last = (app.get("status") or {}).get("operationState") or {}
    if not last.get("phase"):
        return None
    when = last.get("finishedAt") or last.get("startedAt")
    result = last.get("syncResult") or {}
    revision = ", ".join(result.get("revisions") or [result.get("revision") or ""])
    head = " ".join(p for p in (last["phase"], revision, f"({when})" if when else "") if p)
    return f"{head}: {last['message']}" if last.get("message") else head


def _argo_automatic(policy: dict) -> str:
    auto = policy.get("automated")
    if auto is None or auto.get("enabled") is False:
        return "Off"
    extras = [
        words
        for key, words in (
            ("prune", "deletes objects gone from the source"),
            ("selfHeal", "undoes changes made in the cluster"),
        )
        if auto.get(key)
    ]
    return ", ".join(["On", *extras])


def _application(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    spec, status = obj.get("spec") or {}, obj.get("status") or {}
    health, policy = status.get("health") or {}, spec.get("syncPolicy") or {}
    sources = spec.get("sources") or [spec.get("source") or {}]
    refreshing = ARGO_REFRESH in ((obj.get("metadata") or {}).get("annotations") or {})
    state = (status.get("sync") or {}).get("status")
    healthy = ": ".join(p for p in (health.get("status"), health.get("message")) if p)
    fields = [
        Field(label="Sync", value=f"{state or 'Unknown'}{', refresh asked for' * refreshing}"),
        Field(label="Health", value=healthy or None),
        Field(label="Revision", value=", ".join(argo_revisions(obj)) or None),
        Field(label="Last sync", value=_argo_result(obj)),
        Field(label="Compared", value=_text(status.get("reconciledAt"))),
        Field(label="Source", value="; ".join(_argo_source(s) for s in sources) or None),
        Field(label="Deploys to", value=argo_target(obj)[0]),
        Field(label="Automatic sync", value=_argo_automatic(policy)),
        Field(label="Sync options", value=", ".join(policy.get("syncOptions") or []) or None),
    ]
    # Argo CD's conditions are problems without a status, so they are not the inspector's conditions
    for c in status.get("conditions") or []:
        fields.append(Field(label=c.get("type") or "Problem", value=_text(c.get("message"))))
    out = out_of_sync(obj)
    rows = [
        [Cell(text=r["kind"]), Cell(text=r["namespace"]), Cell(text=r["name"]),
         Cell(text="Not in the source" if r["extra"] else "Differs or missing")]
        for r in out[:POD_ROWS]
    ]  # fmt: skip
    note = None if out else "Argo CD names no object that is out of sync."
    if len(out) > POD_ROWS:
        note = f"Showing {POD_ROWS} of {len(out)} objects."
    columns = ["Kind", "Namespace", "Name", "Why"]
    return fields, [Section(title="Out of sync", columns=columns, rows=rows, note=note)]


def _flux(obj: dict, ctx: _Context) -> tuple[list[Field], list[Section]]:
    spec, status = obj.get("spec") or {}, obj.get("status") or {}
    ready = next((c for c in conditions_of(obj) if c.type == "Ready"), None)
    words = {"True": "Yes", "False": "No"}.get(ready.status, "Not known yet") if ready else None
    if ready and ready.message:
        words = f"{words}: {ready.message}"
    fields = [
        Field(label="Ready", value=words),
        Field(label="Suspended", value="Yes" if spec.get("suspend") else "No"),
        Field(label="Revision", value=_text(flux_revision(obj))),
    ]
    tried = status.get("lastAttemptedRevision")
    if tried and tried != flux_revision(obj):
        fields.append(Field(label="Last tried revision", value=str(tried)))
    if flux_waiting(obj):
        fields.append(Field(label="Reconcile", value="Asked for, not done yet"))
    chart = (spec.get("chart") or {}).get("spec") if isinstance(spec.get("chart"), dict) else None
    ref = spec.get("sourceRef") or spec.get("chartRef") or (chart or {}).get("sourceRef")
    if chart:
        text = " ".join(str(p) for p in (chart.get("chart"), chart.get("version")) if p)
        fields.append(Field(label="Chart", value=text or None))
    if ref:
        plural = FLUX_SOURCES.get(ref.get("kind"))
        key = f"{plural}.source.toolkit.fluxcd.io" if plural else None
        link = link_to(key, ref.get("namespace") or ctx.namespace, ref.get("name"))
        text = f"{ref.get('kind') or ''} {ref.get('name') or ''}".strip()
        fields.append(Field(label="Source", value=text or None, link=link))
    if spec.get("url"):
        fields.append(Field(label="URL", value=str(spec["url"])))
    if ctx.resource[0] != "source.toolkit.fluxcd.io":
        fields.append(Field(label="Deploys to", value=flux_target(obj)[0]))
    fields.append(Field(label="Interval", value=_text(spec.get("interval"))))
    if ctx.resource[1] == "kustomizations":
        prune = "Yes" if spec.get("prune") else "No"
        fields.append(Field(label="Deletes objects gone from the source", value=prune))
    return fields, []


_DESCRIBERS = {
    **{resource: _workload for resource in WORKLOADS},
    ("", "nodes"): _node,
    ("", "services"): _service,
    ("", "configmaps"): _configmap,
    ("", "secrets"): _secret,
    ("networking.k8s.io", "ingresses"): _ingress,
    ("", "persistentvolumeclaims"): _pvc,
    ("", "events"): _event,
    ("", "namespaces"): _namespace,
    ("batch", "jobs"): _job,
    ("batch", "cronjobs"): _cronjob,
    ("autoscaling", "horizontalpodautoscalers"): _hpa,
    ("policy", "poddisruptionbudgets"): _pdb,
    ("networking.k8s.io", "networkpolicies"): _network_policy,
    ("rbac.authorization.k8s.io", "roles"): _role,
    ("rbac.authorization.k8s.io", "clusterroles"): _role,
    ("rbac.authorization.k8s.io", "rolebindings"): _binding,
    ("rbac.authorization.k8s.io", "clusterrolebindings"): _binding,
    ("argoproj.io", "applications"): _application,
    ("kustomize.toolkit.fluxcd.io", "kustomizations"): _flux,
    ("helm.toolkit.fluxcd.io", "helmreleases"): _flux,
    **{("source.toolkit.fluxcd.io", plural): _flux for plural in FLUX_SOURCES.values()},
}
