import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AssistantSettings } from "./Settings";

const provider = { id: "p1", kind: "openai_compatible", name: "Acme AI", base_url: "https://api.acme.example/v1", scope: "team", owner: null, roles: null, has_key: true, key_last4: "1234", local: false, on_network: false, data_allow: [], mail_consent: null, cap_tokens: null, cap_per: "everyone", enabled: true, checked_at: null, check_error: null, models: [], usage: null };
const used = [{ provider_id: "p1", person: "u1", tokens: 100, estimated: false }, { provider_id: "p1", person: "gone", tokens: 50, estimated: false }];
vi.mock("../api/http", () => ({
  getJson: vi.fn(async (url: string) => url.includes("/usage/all") ? { month: "2026-12", usage: used } : url.includes("/usage") ? { month: "2026-12", usage: [] }
    : url.includes("/api/hub/people") ? { users: [{ id: "u1", name: "Ada Lovelace" }], grants: [] }
    : url.includes("/connections") || url.includes("/api/hub/my-tokens") ? [] : url.includes("/providers") ? { personal_keys: false, providers: [provider] }
    : url.includes("/settings") ? { personal_keys: false, team_instructions: "", retention_days: 0 } : { instructions: "" }),
  postJson: vi.fn(), putJson: vi.fn(), patchJson: vi.fn(), deleteEmpty: vi.fn(),
  failure: (e: unknown) => (e as Error).message, HttpError: class extends Error {},
}));
vi.mock("../api/session", () => ({ useMe: () => ({ data: { grants: [{ role: "admin", app: "omnikrux", scope: null }, { role: "admin", app: "assistant", scope: null }] } }) }));
vi.mock("../api/useCan", () => ({ canDo: () => true, anyGrant: () => true }));
vi.mock("../features/inspector/CopyButton", () => ({ CopyButton: () => <button type="button">Copy</button> }));
afterEach(cleanup);

it("shows a person's name in the admin usage list, and the id when the person is gone", async () => {
  render(<AssistantSettings />, { wrapper: ({ children }) => <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider> });
  expect(await screen.findByText("Ada Lovelace")).toBeTruthy();
  expect(screen.getByText("gone")).toBeTruthy();
  expect(screen.queryByText("u1")).toBeNull();
});
