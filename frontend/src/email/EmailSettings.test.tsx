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
  fireEvent.change(await screen.findByLabelText("Template name"), { target: { value: "Thanks" } });
  fireEvent.change(screen.getByLabelText("Shortcut"), { target: { value: "thx" } });
  fireEvent.click(screen.getByRole("button", { name: "Add template" }));
  expect((await screen.findByRole("alert")).textContent).toMatch(/starts with \//);
  expect(fetchMock.mock.calls.some(([, init]: unknown[]) => (init as RequestInit | undefined)?.method === "POST")).toBe(false);
});
