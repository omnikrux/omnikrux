import type { ReactNode } from "react";
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AUDIT_MAX_PAGES, useAudit } from "./useAudit";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("keeps only the newest pages: the list stops offering older ones and an invalidation refetches at most that many", async () => {
  let calls = 0;
  vi.stubGlobal("fetch", vi.fn(() => {
    calls += 1;
    return Promise.resolve(new Response(JSON.stringify({ records: [], next_before: 1000 - calls }), { status: 200, headers: { "Content-Type": "application/json" } }));
  }));
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const { result } = renderHook(() => useAudit({ cluster: "", action: "", text: "", outcome: "" as const, who: "", from: "", to: "" }), { wrapper });
  await waitFor(() => expect(result.current.data?.pages.length).toBe(1));
  // A guard, not a page count: under load a fetchNextPage can land while another fetch runs.
  for (let guard = 0; guard < 100 && result.current.hasNextPage; guard++) {
    await act(async () => { await result.current.fetchNextPage(); });
    await waitFor(() => expect(result.current.isFetching).toBe(false));
  }
  expect(result.current.data?.pages.length).toBe(AUDIT_MAX_PAGES);
  expect(result.current.hasNextPage).toBe(false);
  calls = 0;
  await act(async () => { await client.invalidateQueries({ queryKey: ["audit"] }); });
  expect(calls).toBeLessThanOrEqual(AUDIT_MAX_PAGES);
});
