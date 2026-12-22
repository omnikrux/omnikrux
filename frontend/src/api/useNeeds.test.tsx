import type { ReactNode } from "react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { renderHook } from "@testing-library/react";
import { expect, it } from "vitest";
import { grantsFixture } from "../test/grants";
import type { Grant } from "./session";
import { ME_KEY, type Me } from "./session";
import { useNeeds } from "./useNeeds";

const asMe = (grants: { app: string; role: string }[]) => {
  grantsFixture.current = grants as Grant[]; // the tests' stand-in for useCan
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, enabled: false } } });
  client.setQueryData(ME_KEY, { grants } as unknown as Me);
  const wrapper = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
  return renderHook(() => useNeeds("calendar", "operator", "Calendar"), { wrapper }).result.current;
};

it("says what the person has and what the action needs, and nothing when it is allowed", () => {
  expect(asMe([{ app: "calendar", role: "viewer" }])).toBe("You have Viewer on Calendar. This needs Operator.");
  expect(asMe([{ app: "calendar", role: "operator" }])).toBeNull();
});
