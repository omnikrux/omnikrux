import { useCallback, useContext } from "react";
import { QueryClientContext } from "@tanstack/react-query";
import { SignedInGrants, useSignedIn } from "../../api/session";
import type { Cluster } from "../../api/types";
import { CLUSTERS_QUERY_KEY } from "../../api/useClusters";
import { canDo, canDoSomewhere } from "../../api/useCan";

/** Can the person make a change on any of these clusters, in some namespace? Nobody signed in: yes, the backend decides. */
export function useCanChangeAnywhere(clusters: readonly Cluster[]): boolean {
  const user = useSignedIn();
  const grants = useContext(SignedInGrants);
  return user === null || clusters.some((c) => canDoSomewhere(grants, "kubernetes", "operator", c.id, c.environment));
}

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
    const cluster = client?.getQueryData<Cluster[]>(CLUSTERS_QUERY_KEY)?.find((c) => c.id === clusterId);
    if (user === null || canDo(grants, "kubernetes", "operator", { cluster: clusterId, namespace: namespace ?? undefined, environment: cluster?.environment })) return null;
    // The cluster list has not loaded: its environment is unknown, so the backend decides.
    if (!cluster) return null;
    const name = cluster.name;
    const where = namespace ? `${namespace} in ${name}` : name;
    // The best role that reaches this cluster and environment (in any namespace): said by name, or "no role".
    const reach = grants.filter((g) => canDoSomewhere([g], "kubernetes", g.role, clusterId, cluster?.environment)).map((g) => g.role);
    const held = (["admin", "operator", "auditor", "viewer", "member"] as const).find((r) => reach.includes(r));
    const role = held && held[0].toUpperCase() + held.slice(1);
    return held === "admin" || held === "operator" ? `Your ${role} role doesn't cover ${where}.` : `You have ${role ?? "no role"} on ${where}. This needs Operator.`;
  }, [user, grants, client]);
}
