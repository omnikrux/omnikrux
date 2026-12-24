import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import InfraApp from "../InfraApp";
import type { SpendPage } from "./api";

const at = new Date().toISOString();
const page = (): SpendPage => ({
  since: "2026-11-11", month_start: "2026-12-01", running: false, read_at: at,
  totals: [{ currency: "EUR", last30: 40, month: 10 }, { currency: "USD", last30: 12.5, month: 3 }],
  accounts: [
    { id: "az", name: "Azure main", provider: "azure", state: "ok", running: false, updated_at: at, message: null, fix: null, currency: "EUR", last30: 40, month: 10,
      services: [{ name: "shop", last30: 40, month: 10 }], environments: [{ name: "prod", last30: 40, month: 10 }] },
    { id: "oc", name: "Oracle", provider: "oci", state: "failed", running: false, updated_at: null, message: "The usage API said no.", fix: "Check the policy.", last30: 999 },
    { id: "aw", name: "AWS main", provider: "aws", state: "setup", running: false, updated_at: null, message: "Create a cost export.", fix: "It may add small S3 charges.", aws: { bucket: null, prefix: "", region: null, version: "none" } },
    { id: "gc", name: "Google", provider: "gcp", state: "unavailable", running: false, updated_at: null, message: "Needs a BigQuery export, which may cost money.", fix: null },
  ],
});
let calls: { method: string; url: string; body?: unknown }[];
beforeEach(() => {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;
    if (url === "/api/infra/spend") return answer(page());
    if (url.startsWith("/api/infra/spend/")) return answer({ started: [] }, 202);
    if (url === "/api/infra/overview") return answer({ accounts: [], has_logins: true, totals: { resources: 0, services: 0, environments: 0, by_provider: {} }, grid: { environments: [], protected: [], services: [] }, not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [] });
    return answer({ detail: { code: "not_found", message: "No such thing." } }, 404);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); location.hash = ""; });
const open = () => { location.hash = "#/infra/spend"; return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><InfraApp /></QueryClientProvider>); };

describe("spend", () => {
  it("shows each state, keeps currencies apart and shows no numbers for a failed source", async () => {
    open();
    expect(await screen.findByText("Azure main")).toBeTruthy();
    expect(screen.getByText("€40.00", { selector: "span" }) ).toBeTruthy();
    expect(screen.getByText("$12.50", { selector: "span" })).toBeTruthy();
    expect(screen.getByText(/The usage API said no/)).toBeTruthy();
    expect(screen.queryByText(/999/)).toBeNull();
    expect(screen.getByText(/Updated/)).toBeTruthy();
    expect(screen.getByText(/BigQuery export/)).toBeTruthy();
    expect(screen.getByText(/small S3 charges/)).toBeTruthy();
  });

  it("saves the AWS export and refreshes", async () => {
    open();
    fireEvent.change(await screen.findByLabelText("S3 bucket"), { target: { value: "my-bills" } });
    fireEvent.change(screen.getByLabelText("Region"), { target: { value: "eu-west-1" } });
    fireEvent.click(screen.getByRole("button", { name: /Save and read/ }));
    await waitFor(() => expect(calls.find(c => c.method === "PUT")?.body).toEqual({ bucket: "my-bills", prefix: "", region: "eu-west-1", version: "none" }));
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    await waitFor(() => expect(calls.some(c => c.method === "POST" && c.url === "/api/infra/spend/refresh")).toBe(true));
  });

  it("keeps what was typed when someone else saved the source first", async () => {
    const real = fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => (init?.method === "PUT"
      ? ({ ok: false, status: 409, json: async () => ({ detail: { code: "changed", message: "This was changed by someone else since you opened it." } }) }) as Response
      : real(url, init))));
    open();
    fireEvent.change(await screen.findByLabelText("S3 bucket"), { target: { value: "my-bills" } });
    fireEvent.change(screen.getByLabelText("Region"), { target: { value: "eu-west-1" } });
    fireEvent.click(screen.getByRole("button", { name: /Save and read/ }));
    expect(await screen.findByRole("button", { name: "Save mine over it" })).toBeTruthy();
    expect((screen.getByLabelText("S3 bucket") as HTMLInputElement).value).toBe("my-bills");
  });

  it("removes a wrong export only after a second press", async () => {
    const p = page();
    p.accounts[2].aws = { bucket: "typo-bills", prefix: "", region: "eu-west-1", version: "v1" };
    const real = fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => (url === "/api/infra/spend" ? ({ ok: true, status: 200, json: async () => p }) as Response : real(url, init))));
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Remove export" }));
    expect(calls.some(c => c.method === "DELETE")).toBe(false);
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(calls.find(c => c.method === "DELETE")?.url).toBe("/api/infra/spend/accounts/aw/aws"));
  });
});

describe("spend after a failed refresh", () => {
  it("keeps the numbers and what was typed", async () => {
    let broken = false;
    const real = fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => (broken && url === "/api/infra/spend"
      ? ({ ok: false, status: 500, json: async () => ({ detail: { code: "x", message: "The read broke." } }) }) as Response
      : real(url, init))));
    open();
    fireEvent.change(await screen.findByLabelText("S3 bucket"), { target: { value: "half-typ" } });
    broken = true;
    fireEvent.click(screen.getByRole("button", { name: "Refresh" }));
    expect(await screen.findByText(/The read broke/)).toBeTruthy();
    expect(screen.getByText("Azure main")).toBeTruthy();
    expect((screen.getByLabelText("S3 bucket") as HTMLInputElement).value).toBe("half-typ");
  });
});
