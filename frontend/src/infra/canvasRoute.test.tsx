import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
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

describe("told", () => {
  const b = (id: string, name: string, parent: string | null = null) => ({ id, name, kind: "vm", parent, resource_id: null });
  it("names the parent when blocks alike sit in different ones, else the end of the id, and leaves single ones alone", async () => {
    const { told } = await import("./Canvas");
    const out = told([b("n1", "net-a"), b("n2", "net-b"), b("v1", "web", "n1"), b("v2", "web", "n2"), b("x1", "solo"), b("i-aaaaaa111111", "job"), b("i-bbbbbb222222", "job")]);
    expect(out.get("v1")).toBe("net-a");
    expect(out.get("v2")).toBe("net-b");
    expect(out.get("x1")).toBeUndefined();
    expect(out.get("i-aaaaaa111111")).toBe("…111111");
  });
});
