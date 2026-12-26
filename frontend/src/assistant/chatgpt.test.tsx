import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { AssistantSettings } from "./Settings";

const back = vi.fn(() => null as unknown), post = vi.fn(), seen = { signedOut: false, providers: [] as unknown[] };
const row = (over: object) => ({ id: "c1", kind: "chatgpt", name: "ChatGPT plan (a@b.c)", base_url: "https://api.openai.com/v1", scope: "personal", owner: "u1", roles: null, has_key: false, key_last4: null, local: false, on_network: false, data_allow: [], mail_consent: null, cap_tokens: null, cap_per: "everyone", enabled: true, checked_at: null, check_error: null, models: [], usage: null, ...over });
vi.mock("./callback", () => ({ takeSignIn: () => back() }));
vi.mock("../api/http", () => ({
  getJson: vi.fn(async (url: string) => url.includes("/providers") ? { personal_keys: true, providers: seen.providers } : url.includes("/usage") ? { month: "2026-12", usage: [] } : url.includes("/settings") ? { personal_keys: true, team_instructions: "", retention_days: 0 } : []),
  postJson: (...a: unknown[]) => post(...a), putJson: vi.fn(), patchJson: vi.fn(), deleteEmpty: vi.fn(),
  failure: (e: unknown) => (e as Error).message, HttpError: class extends Error {},
}));
vi.mock("../api/session", () => ({ useMe: () => ({ data: { grants: [{ role: "user", app: "assistant", scope: null }], user: { id: "u1" } } }) }));
vi.mock("../api/useCan", () => ({ canDo: () => false, anyGrant: () => false }));
vi.mock("../features/inspector/CopyButton", () => ({ CopyButton: () => null }));
afterEach(() => { cleanup(); post.mockReset(); seen.providers = []; vi.unstubAllGlobals(); });
const page = () => render(<AssistantSettings />, { wrapper: ({ children }) => <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider> });

it("offers the ChatGPT plan, says where the data goes, and sends the person to OpenAI", async () => {
  const assign = vi.fn();
  vi.stubGlobal("location", { ...window.location, hostname: "127.0.0.1", assign });
  post.mockResolvedValue({ authorize_url: "https://auth.openai.com/api/accounts/authorize?x=1" });
  page();
  fireEvent.click(await screen.findByRole("button", { name: /ChatGPT plan/ }));
  expect(screen.getByText(/go to OpenAI/)).toBeTruthy();
  expect(screen.getByText(/Only you can use it\./)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Continue with ChatGPT" }));
  await waitFor(() => expect(assign).toHaveBeenCalledWith("https://auth.openai.com/api/accounts/authorize?x=1"));
  expect(post).toHaveBeenCalledWith("/api/assistant/chatgpt/start", {});
});

it("turns the button off with the reason when the page is not on this computer", async () => {
  vi.stubGlobal("location", { ...window.location, hostname: "omnikrux.example.com" });
  page();
  fireEvent.click(await screen.findByRole("button", { name: /ChatGPT plan/ }));
  expect((screen.getByRole("button", { name: "Continue with ChatGPT" }) as HTMLButtonElement).disabled).toBe(true);
  expect(screen.getByText(/works when OmniKrux runs on your own computer/)).toBeTruthy();
});

it("shows the usage link on a ChatGPT row and sign in again once the sign-in is lost", async () => {
  vi.stubGlobal("location", { ...window.location, hostname: "localhost", assign: vi.fn() });
  seen.providers = [row({ check_error: "Sign in with ChatGPT again." })];
  page();
  const link = await screen.findByRole("link", { name: "Manage usage" });
  expect(link.getAttribute("href")).toBe("https://chatgpt.com/settings/usage");
  expect(link.getAttribute("target")).toBe("_blank");
  expect(screen.getByRole("button", { name: "Sign in again" })).toBeTruthy();
});

it("finishes the sign-in from what OpenAI sent back and tells a new person once", async () => {
  back.mockReturnValueOnce({ state: "lxyz", code: "abc", client_id: "oaiapp_1" });
  post.mockResolvedValue({ created: true });
  page();
  await waitFor(() => expect(post).toHaveBeenCalledWith("/api/assistant/chatgpt/finish", { state: "lxyz", code: "abc", client_id: "oaiapp_1" }));
  expect(await screen.findByText("You're using your ChatGPT plan")).toBeTruthy();
});

it("shows a plain sentence when the sign-in could not finish", async () => {
  back.mockReturnValueOnce({ state: "lxyz", error: "access_denied" });
  post.mockRejectedValue(new Error("The sign-in was cancelled."));
  page();
  expect(await screen.findByText("The sign-in was cancelled.")).toBeTruthy();
});

it("offers no price on a ChatGPT plan sign-in", async () => {
  vi.stubGlobal("location", { ...window.location, hostname: "localhost", assign: vi.fn() });
  seen.providers = [row({ models: [{ id: "gpt-x", tools: "native", context: null, overridden: false, price_in: null, price_out: null }] })];
  page();
  expect(await screen.findByText("gpt-x")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Save price" })).toBeNull();
  expect(screen.queryByText(/No price/)).toBeNull();
});
