"""Who may do what in the Kubernetes app: the one hook every cluster-touching operation asks first,
and the read checks every place that shows a cluster or a namespace.

Acting (apply, edit, delete, scale, restart, exec, debug, port-forward, reveal) needs Operator in
that scope, reading needs Viewer. A cluster the caller can't see at all is answered as unknown
(404), so its existence never shows. No identity means the all-in-one process, an internal call or
a test: everything is allowed, as before sign-in. Callers look it up as `authz.authorize` at call
time, so tests can swap it."""

from fastapi import HTTPException
from starlette.requests import HTTPConnection

from omnikrux.security.identity import Identity, can, forbidden, identity_of, scopes

APP = "kubernetes"
UNKNOWN_CLUSTER = "Unknown cluster"


class NotAllowed(Exception):
    """The caller may not do this: `status` 403 (or 404 for a cluster they can't see), `detail`
    the answer's body and `message` its words."""

    def __init__(self, detail: str | dict, status: int = 403):
        self.detail, self.status = detail, status
        self.message = detail["message"] if isinstance(detail, dict) else detail
        super().__init__(self.message)

    def http(self) -> HTTPException:
        return HTTPException(status_code=self.status, detail=self.detail)


def sees(identity: Identity | None, cluster_id: str, namespace: str | None) -> bool:
    """Viewer here: a namespace needs that namespace or its cluster, no namespace (nodes, other
    cluster-wide objects) the whole cluster."""
    return identity is None or can(identity, APP, "viewer", cluster=cluster_id, namespace=namespace)


def sees_row(identity: Identity | None, cluster_id: str, kind_key: str, row: dict) -> bool:
    """A list row: in its namespace; a Namespace object is seen by whoever sees that namespace."""
    namespace = row.get("name") if kind_key == "namespaces" else row.get("namespace")
    return sees(identity, cluster_id, namespace)


async def _where(registry, cluster_id: str, namespace: str | None) -> str:
    try:
        name = (await registry.get(cluster_id)).name
    except Exception:  # noqa: BLE001 (removed meanwhile: the id still says where)
        name = cluster_id
    return f"{namespace} in {name}" if namespace else name


async def _refusal(
    identity: Identity, registry, role: str, cluster_id: str, namespace: str | None
) -> NotAllowed:
    if not scopes(identity, APP).sees_cluster(cluster_id):
        return NotAllowed(UNKNOWN_CLUSTER, 404)
    return NotAllowed(forbidden(APP, role, await _where(registry, cluster_id, namespace)).detail)


# Plan, apply, approval and the requester's re-check all go through `authorize`.
WHOLE_CLUSTER = {"wazuh_agents", "wazuh_config"}


async def authorize(
    identity: Identity | None,
    registry,
    action: str,
    cluster_id: str,
    namespace: str | None,
    kind_key: str | None,
    name: str | None,
    role: str = "operator",
) -> None:
    """Raise NotAllowed unless `identity` holds Operator (or `role`) where `action` lands (`namespace` None:
    a cluster-wide object, a node or a Namespace itself, needs the whole cluster)."""
    if action in WHOLE_CLUSTER:  # these reach every node, wherever their objects live
        namespace = None
    if identity is None or can(identity, APP, role, cluster=cluster_id, namespace=namespace):
        return
    refused = await _refusal(identity, registry, role, cluster_id, namespace)
    if role == "admin" and isinstance(refused.detail, dict):  # only the node shell asks for it
        message = f"{refused.message} Compliance mode asks it for a node shell."
        refused = NotAllowed(refused.detail | {"message": message})
    raise refused


async def check_read(conn: HTTPConnection, cluster_id: str, namespace: str | None) -> None:
    """Raise NotAllowed unless the caller sees this cluster (and namespace)."""
    identity = identity_of(conn)
    if sees(identity, cluster_id, namespace):
        return
    raise await _refusal(identity, conn.app.state.registry, "viewer", cluster_id, namespace)


async def require_read(conn: HTTPConnection, cluster_id: str, namespace: str | None) -> None:
    """`check_read` for an HTTP route: the refusal as its HTTPException."""
    try:
        await check_read(conn, cluster_id, namespace)
    except NotAllowed as exc:
        raise exc.http() from None
