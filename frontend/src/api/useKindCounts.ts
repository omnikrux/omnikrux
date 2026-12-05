import { useQueries } from "@tanstack/react-query";
import { getJson } from "./http";

/**
 * How many objects each kind has across the given clusters, for the tabs that aren't open.
 * A kind is null (no number shown) when any cluster could not say: never a partial or made-up count.
 */
export function useKindCounts(clusterIds: readonly string[], kinds: readonly string[], enabled = true): Record<string, number | null> {
  const wanted = [...kinds].sort().join(",");
  const answers = useQueries({
    queries: clusterIds.map((id) => ({
      queryKey: ["kind-counts", id, wanted],
      queryFn: () => getJson<Record<string, number | null>>(`/api/clusters/${encodeURIComponent(id)}/kind-counts?kinds=${encodeURIComponent(wanted)}`),
      enabled: enabled && wanted !== "" && clusterIds.length > 0,
      refetchInterval: 30_000,
      staleTime: 15_000,
      retry: false,
    })),
  });
  const out: Record<string, number | null> = {};
  for (const kind of kinds) {
    let sum = 0;
    let known = answers.length > 0;
    for (const a of answers) {
      const n = a.isError ? undefined : a.data?.[kind]; // a failed refresh must not keep showing the old number
      if (typeof n === "number") sum += n;
      else known = false;
    }
    out[kind] = known ? sum : null;
  }
  return out;
}
