"""GET /api/kinds: every kind any registered cluster serves, and how each cluster answered."""

from fastapi import APIRouter, Request

from omnikrux.actions import authz
from omnikrux.resources.catalog import KindsOut
from omnikrux.security.identity import identity_of, scopes

router = APIRouter()


@router.get("/api/kinds")
async def kinds(request: Request, refresh: bool = False) -> KindsOut:
    out = await request.app.state.catalog.union(refresh=refresh)
    identity = identity_of(request)
    seen = scopes(identity, authz.APP)
    if identity is None or seen.all:
        return out
    kinds = []
    for kind in out.kinds:
        if clusters := [c for c in kind.clusters if seen.sees_cluster(c)]:
            by_cluster = {c: kind.verbs_by_cluster[c] for c in clusters}
            verbs = sorted({v for vs in by_cluster.values() for v in vs})
            kinds.append(
                kind.model_copy(
                    update={"clusters": clusters, "verbs_by_cluster": by_cluster, "verbs": verbs}
                )
            )
    clusters = {c: s for c, s in out.clusters.items() if seen.sees_cluster(c)}
    return KindsOut(kinds=kinds, clusters=clusters)
