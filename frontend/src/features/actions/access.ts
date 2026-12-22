import { useCallback, useContext } from "react";
import { QueryClientContext } from "@tanstack/react-query";
import { SignedInGrants, useSignedIn } from "../../api/session";
import type { Cluster } from "../../api/types";
import { CLUSTERS_QUERY_KEY } from "../../api/useClusters";
import { canDo } from "../../api/useCan";

/** Why a change here is refused, or null when it may be made. */
export type Denied = (clusterId: string, namespace?: string | null) => string | null;

/**
 * Whether the signed-in person holds Operator where a change would land, said with the role they have
 * ("You have Viewer on demo in prod-eu. This needs Operator."). A cluster-scoped object needs the whole cluster.
 * Nobody signed in (the all-in-one process): everything may be tried, the backend still decides.
 */
export function useOperatorDenied(): Denied {
  const user = useSignedIn();
  const grants = useContext(SignedInGrants);
  const client = useContext(QueryClientContext);
  // Stable while the grants are, so lists that memoise on it don't recompute every render.
  return useCallback((clusterId, namespace) => {
    if (user === null || canDo(grants, "kubernetes", "operator", { cluster: clusterId, namespace: namespace ?? undefined })) return null;
    const name = client?.getQueryData<Cluster[]>(CLUSTERS_QUERY_KEY)?.find((c) => c.id === clusterId)?.name ?? clusterId;
    const where = namespace ? `${namespace} in ${name}` : name;
    const mine = grants.filter((g) => g.app === "kubernetes" && (!g.scope?.cluster || g.scope.cluster === clusterId)).map((g) => g.role);
    const held = ["operator", "auditor", "viewer"].find((r) => mine.includes(r as never));
    return held === "operator" ? `Your Operator role doesn't cover ${where}.` : `You have ${held ? held[0].toUpperCase() + held.slice(1) : "no role"} on ${where}. This needs Operator.`;
  }, [user, grants, client]);
}
