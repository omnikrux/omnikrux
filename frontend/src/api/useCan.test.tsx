import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import { expect, it, vi } from "vitest";
import { ME_KEY, type Me } from "./session";

const { useAnyGrant } = await vi.importActual<typeof import("./useCan")>("./useCan");

it("claims no access only once the hub has said who is signed in", () => {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, enabled: false } } });
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  expect(renderHook(() => useAnyGrant("kubernetes"), { wrapper }).result.current).toBe(true);
  client.setQueryData(ME_KEY, { grants: [] } as unknown as Me);
  expect(renderHook(() => useAnyGrant("kubernetes"), { wrapper }).result.current).toBe(false);
});
