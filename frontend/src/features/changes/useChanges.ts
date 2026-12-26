import { useInfiniteQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";
import type { ChangesReply } from "./words";

export interface ChangesAsk { since: string; until?: string; place?: string; limit: number }

/** GET /api/changes, a page at a time. A window with no end is read again every minute. */
export function useChanges({ since, until, place, limit }: ChangesAsk) {
  return useInfiniteQuery({
    queryKey: ["changes", since, until ?? null, place ?? null, limit],
    queryFn: ({ pageParam, signal }) => {
      const q = new URLSearchParams({ since, limit: String(limit) });
      if (until) q.set("until", until);
      if (place) q.set("place", place);
      if (pageParam) q.set("before", pageParam);
      return getJson<ChangesReply>(`/api/changes?${q}`, signal);
    },
    initialPageParam: null as string | null,
    getNextPageParam: (last) => last.next_before ?? undefined,
    retry: false,
    staleTime: 60_000,
    refetchInterval: until ? false : 60_000,
  });
}
