import { useEffect, useRef } from "react";
import { useQuery, useQueryClient, type QueryClient, type UseQueryResult } from "@tanstack/react-query";
import { useClusters } from "./useClusters";
import { getJson } from "./http";
import type { KindsResponse } from "./types";

export const KINDS_QUERY_KEY = ["kinds"] as const;

/**
 * Every kind some cluster serves (GET /api/kinds, about 200 KB). Fetched once, and again only when the set of
 * clusters changes or the Refresh kinds action asks; the server caches each cluster's answer for 5 min.
 * `poll` false (outside Kubernetes) never re-asks on a timer while a cluster is still loading.
 */
export function useKinds(poll = true, enabled = true): UseQueryResult<KindsResponse> {
  const client = useQueryClient();
  const clusterSet = useClusters().data?.map(c => c.id).sort().join(",");
  const seen = useRef(clusterSet);
  useEffect(() => {
    const before = seen.current;
    seen.current = clusterSet ?? before;
    if (before === undefined || clusterSet === undefined || before === clusterSet) return; // the first answer is not a change
    void client.invalidateQueries({ queryKey: KINDS_QUERY_KEY });
  }, [client, clusterSet]);
  return useQuery({
    queryKey: KINDS_QUERY_KEY,
    enabled, // off when Kubernetes is not installed: nothing serves /api/kinds
    queryFn: () => getJson<KindsResponse>("/api/kinds"),
    staleTime: 10 * 60_000, // the hub caches kinds for 5 minutes; a changed cluster set refetches sooner
    // A slow cluster is answered as "loading" after a few seconds; ask again until it has answered.
    refetchInterval: (q) => !poll ? false : Object.values(q.state.data?.clusters ?? {}).some(c => c.state === "loading") ? 3000 : false,
  });
}

/** Asks every cluster again now (a CRD installed a moment ago), and keeps the answer for the tabs. */
export async function refreshKinds(client: QueryClient): Promise<void> {
  const fresh = await getJson<KindsResponse>("/api/kinds?refresh=true");
  client.setQueryData(KINDS_QUERY_KEY, fresh);
}
