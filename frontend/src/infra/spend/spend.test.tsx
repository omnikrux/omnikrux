import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import InfraApp from "../InfraApp";
import { grantsFixture, admin } from "../../test/grants";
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
const change = {
  period: "week", from: "2026-12-01", to: "2026-12-07", before_from: "2026-11-24", before_to: "2026-11-30", kept_since: "2026-11-01",
  skipped: [{ id: "oc", name: "Oracle", message: "The usage API said no." }],
  currencies: [{ currency: "EUR", now: 142, before: 100, changes: [{ at: "2026-12-03T10:00:00Z", who: "Ana", what: "Applied changes to shop/prod", link: "#/infra/canvas/service/shop/prod" }],
    services: [{ name: "shop", now: 100, before: 80, change: 20, state: "up" }, { name: "db", now: 42, before: 0, change: 42, state: "new" }, { name: "cache", now: 0, before: 20, change: -20, state: "stopped" }],
    environments: [] }],
};
let calls: { method: string; url: string; body?: unknown }[];
beforeEach(() => {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;
    if (url === "/api/infra/spend") return answer(page());
    if (url.startsWith("/api/infra/spend/change")) return answer(change);
    if (url.startsWith("/api/infra/spend/")) return answer({ started: [] }, 202);
    if (url === "/api/infra/overview") return answer({ accounts: [], has_logins: true, totals: { resources: 0, services: 0, environments: 0, by_provider: {} }, grid: { environments: [], protected: [], services: [] }, not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [] });
    return answer({ detail: { code: "not_found", message: "No such thing." } }, 404);
  }));
});
afterEach(() => { grantsFixture.current = admin(); cleanup(); vi.unstubAllGlobals(); location.hash = ""; });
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

  it("says why the bill changed, never a percent of zero, and what happened in the same days", async () => {
    open();
    const box = within(await screen.findByRole("region", { name: "What changed" }));
    expect(await box.findByText(/€42.00 more than the week before/)).toBeTruthy();
    expect(box.getByText(/^New /)).toBeTruthy();
    expect(box.getByText(/^Stopped /)).toBeTruthy();
    expect(box.getByText("+25%", { exact: false })).toBeTruthy();
    expect(box.getByRole("link", { name: "Applied changes to shop/prod" })).toBeTruthy();
    expect(box.getByText(/may have nothing to do with the bill/)).toBeTruthy();
    expect(box.getByText(/Oracle is left out: The usage API said no/)).toBeTruthy();
    fireEvent.click(box.getByRole("button", { name: "Month" }));
    await waitFor(() => expect(calls.some(c => c.url === "/api/infra/spend/change?period=month")).toBe(true));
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

describe("spending limit", () => {
  const withLimit = (limit: unknown, over: object = {}) => {
    const p = page();
    p.accounts[0] = { ...p.accounts[0], limit, ...over } as never;
    const real = fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => (url === "/api/infra/spend" ? ({ ok: true, status: 200, json: async () => p }) as Response : real(url, init))));
  };
  it("offers to set a limit when there is none", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: "Set a limit" }));
    expect(screen.getByText(/never turns anything off. Clouds report spend up to a day late/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText(/Limit per month/), { target: { value: "50" } });
    fireEvent.click(screen.getByRole("button", { name: "Save limit" }));
    await waitFor(() => expect(calls.find(c => c.method === "PUT" && c.url.endsWith("/limit"))?.body).toEqual({ amount: 50, currency: "EUR", version: "none" }));
  });
  it.each([
    [{ amount: 50, percent: 20, state: "ok" }, "€10.00 of €50.00 this month, 20%"],
    [{ amount: 12, percent: 83, state: "near" }, "€10.00 of €12.00 this month, 83%, close to the limit"],
    [{ amount: 8, percent: 125, state: "over" }, "€10.00 of €8.00 this month, 125%, over the limit"],
  ])("says how much is used in words: %o", async (limit, words) => {
    withLimit({ currency: "EUR", version: "v", ...limit });
    open();
    expect(await screen.findByText(words)).toBeTruthy();
  });
  it("never says under the limit when the spend could not be read", async () => {
    withLimit({ amount: 50, currency: "EUR", percent: null, state: "unknown", version: "v" });
    open();
    expect(await screen.findByText(/limit cannot be checked/)).toBeTruthy();
    expect(screen.queryByText(/of €50/)).toBeNull();
  });
  it("asks to set the limit again when the currency changed, and removes on Remove", async () => {
    withLimit({ amount: 50, currency: "USD", percent: null, state: "currency_changed", version: "v" });
    open();
    expect(await screen.findByText(/Set it again/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Set again" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(calls.find(c => c.method === "DELETE")?.url).toBe("/api/infra/spend/az/limit"));
  });
  it("offers no Change on an account whose spend is not read, only Remove", async () => {
    withLimit({ amount: 50, currency: "EUR", percent: null, state: "unknown", version: "v" }, { state: "failed", currency: undefined, message: "No.", fix: "Fix it." });
    open();
    await screen.findByText(/limit cannot be checked/);
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Set again" })).toBeNull();
    expect(screen.getByRole("button", { name: "Remove" })).toBeTruthy();
  });
  it("shows no buttons without the right", async () => {
    grantsFixture.current = [{ app: "infra", role: "viewer", scope: {} }];
    withLimit(null);
    open();
    await screen.findByText("No spending limit.");
    expect(screen.queryByRole("button", { name: "Set a limit" })).toBeNull();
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
