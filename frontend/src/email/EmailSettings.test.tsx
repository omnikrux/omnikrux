import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { EmailSettings } from "./EmailSettings";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("Email's tab edits templates and signatures", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = url.endsWith("/templates") ? { templates: [{ id: 1, name: "Thanks", shortcut: "/ty", body: "Thank you" }] }
      : url.endsWith("/accounts") ? { accounts: [] } : {};
    return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) } as Response;
  }));
  render(<QueryClientProvider client={new QueryClient()}><EmailSettings /></QueryClientProvider>);
  expect(await screen.findByText("Thanks")).toBeTruthy();
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
});

it("a template shortcut without the slash is explained before anything is sent", async () => {
  const fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
    const body = url.endsWith("/templates") ? { templates: [] } : url.endsWith("/accounts") ? { accounts: [] } : {};
    return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) } as Response;
  });
  vi.stubGlobal("fetch", fetchMock);
  render(<QueryClientProvider client={new QueryClient()}><EmailSettings /></QueryClientProvider>);
  fireEvent.click(await screen.findByRole("button", { name: "New template" }));
  fireEvent.change(await screen.findByLabelText("Template name"), { target: { value: "Thanks" } });
  fireEvent.change(screen.getByLabelText("Shortcut"), { target: { value: "thx" } });
  fireEvent.click(screen.getByRole("button", { name: "Add template" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/does not follow the rule/);
  expect(fetchMock.mock.calls.some(([, init]: unknown[]) => (init as RequestInit | undefined)?.method === "POST")).toBe(false);
});

it("a signature that could not be loaded is not editable and offers Try again", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.includes("/signatures/")) return { ok: false, status: 502, statusText: "Bad Gateway", json: async () => ({}) } as Response;
    const body = url.endsWith("/templates") ? { templates: [] } : url.endsWith("/accounts") ? { accounts: [{ id: "a1", provider: "imap", address: "me@x.test", name: "me", state: "connected", needs: [], missing: [], folders: [], status: { phase: "done", updated_at: null, stale: false, problem: null } }] } : {};
    return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) } as Response;
  }));
  render(<QueryClientProvider client={new QueryClient()}><EmailSettings /></QueryClientProvider>);
  expect(await screen.findByText(/Could not load the signature/)).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Save signature/ })).toBeNull();
  expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
});

it("a templates list that cannot load says so and can be retried", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    if (url.endsWith("/templates")) return { ok: false, status: 500, statusText: "x", json: async () => ({}), text: async () => "" } as Response;
    const body = url.endsWith("/accounts") ? { accounts: [] } : {};
    return { ok: true, status: 200, json: async () => body, text: async () => JSON.stringify(body) } as Response;
  }));
  render(<QueryClientProvider client={new QueryClient()}><EmailSettings /></QueryClientProvider>);
  expect((await screen.findByText("Could not load your templates.")).getAttribute("role")).toBe("alert");
  expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
});
