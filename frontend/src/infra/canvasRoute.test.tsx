import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import InfraApp, { canvasHash } from "./InfraApp";

const overview = { accounts: [], has_logins: true, totals: { resources: 0, services: 0, environments: 0, by_provider: {} }, grid: { environments: ["prod"], protected: [], services: [{ name: "web", cells: [] }] }, not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [] };
afterEach(() => { cleanup(); vi.unstubAllGlobals(); location.hash = ""; });

it("keeps the canvas in the address: a reload draws it and Back closes it", async () => {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const body = url.startsWith("/api/infra/canvas") ? { title: "web, prod", grouped: true, notes: [], blocks: [], lines: [], error: null, fetched_at: null, syncing: true } : url === "/api/infra/overview" ? overview : null;
    return { ok: !!body, status: body ? 200 : 404, json: async () => body ?? { detail: { code: "not_found", message: "No." } } } as Response;
  }));
  location.hash = canvasHash({ service: "web", env: "prod" });
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><InfraApp /></QueryClientProvider>);
  expect(await screen.findByRole("dialog", { name: "Canvas web, prod" })).toBeTruthy();
  expect(await screen.findByRole("button", { name: "Try again" })).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(location.hash).toBe("#/infra");
});
