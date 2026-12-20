import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { grantsFixture } from "../test/grants";
import { useCloudAccounts, useDiscovered } from "./useCloud";

afterEach(() => vi.unstubAllGlobals());

function seen(grants: typeof grantsFixture.current) {
  grantsFixture.current = grants;
  const fetcher = vi.fn(async () => new Response("[]", { headers: { "content-type": "application/json" } }));
  vi.stubGlobal("fetch", fetcher);
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  renderHook(() => [useCloudAccounts(), useDiscovered()], { wrapper });
  return fetcher;
}

it("asks for no cloud accounts or discovered clusters without a hub Viewer role", async () => {
  const fetcher = seen([{ app: "kubernetes", role: "viewer", scope: {} }]);
  await new Promise(done => setTimeout(done, 50));
  expect(fetcher).not.toHaveBeenCalled();
});

it("asks for both when the person is a hub Viewer", async () => {
  const fetcher = seen([{ app: "omnikrux", role: "viewer", scope: {} }]);
  await waitFor(() => expect(fetcher).toHaveBeenCalledTimes(2));
});
