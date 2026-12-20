import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { useCloudAccounts, useDiscovered } from "./useCloud";

afterEach(() => vi.unstubAllGlobals());

function seen(status: number) {
  const fetcher = vi.fn(async () => new Response(status === 200 ? "[]" : JSON.stringify({ detail: "No access" }), { status, headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", fetcher);
  const client = new QueryClient();
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  const view = renderHook(() => ({ accounts: useCloudAccounts(), found: useDiscovered() }), { wrapper });
  return { fetcher, view };
}

it("a person the hub answers 403 is forbidden: each cloud part hides, with no retry", async () => {
  const { fetcher, view } = seen(403);
  await waitFor(() => expect(view.result.current.found.error).toMatchObject({ status: 403 }));
  expect(view.result.current.accounts.error).toMatchObject({ status: 403 });
  await new Promise(done => setTimeout(done, 50));
  expect(fetcher).toHaveBeenCalledTimes(2);
});

it("a hub Viewer is not forbidden and gets both lists", async () => {
  const { fetcher, view } = seen(200);
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
  await waitFor(() => expect(view.result.current.found.data).toEqual([]));
  expect(view.result.current.found.error).toBeNull();
});
