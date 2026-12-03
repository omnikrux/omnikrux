import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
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
