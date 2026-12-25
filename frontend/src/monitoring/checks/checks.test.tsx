import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SignedIn } from "../../api/session";
import { grantsFixture } from "../../test/grants";
import { ChecksTab } from "./ChecksTab";
import { NO_CHECKS, daysLeft, stateWords } from "./words";
import type { Check, CheckDetail } from "./api";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const NOW = Date.now();
const iso = (ms: number) => new Date(NOW + ms).toISOString();
const check = (over: Partial<Check> = {}): Check => ({
  id: "c1", name: "Main site", url: "https://omnikrux.com", url_hidden: false, every_minutes: 5, expect_status: null, expect_text: null,
  cert_days: 14, severity: "critical", paused: false, state: "ok", state_since: iso(-3_600_000), overdue: false, last_at: iso(-60_000),
  last_ok_at: iso(-60_000), last_status: 200, last_ms: 120, last_error: null, cert_ends_at: iso(60 * 86_400_000), created_by: null, ...over,
});
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function setup(role: "viewer" | "operator" | "admin", items: Check[], view: { check?: string } = {}, routes: Record<string, () => Response> = {}) {
  const calls: { method: string; url: string; body: unknown }[] = [];
  grantsFixture.current = [{ app: "monitoring", role, scope: null }];
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const hit = routes[`${method} ${url}`];
    if (hit) return Promise.resolve(hit());
    if (url === "/api/monitoring/checks") return Promise.resolve(json(items));
    if (url === "/api/monitoring/checks/c1") return Promise.resolve(json({ ...items[0], changes: [{ id: 1, at: iso(-1000), state: "failing", text: "Not answering: The connection was refused" }], incident_id: "i9" } satisfies CheckDetail));
    return Promise.resolve(json({ detail: { code: "not_found", message: "no" } }, 404));
  });
  const write = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const user = { id: "u1", kind: "user" as const, name: "Gus Hale", email: null, method: "password" as const, actor: "u1" };
  render(<QueryClientProvider client={client}><SignedIn.Provider value={user}><ChecksTab view={{ page: "alerts", tab: "websites", ...view }} write={write} /></SignedIn.Provider></QueryClientProvider>);
  return { calls, write };
}

describe("website words", () => {
  it("says what the check is doing", () => {
    expect(stateWords(check(), NOW)).toBe("Answers");
    expect(stateWords(check({ state: "new" }), NOW)).toBe("Not checked yet");
    expect(stateWords(check({ paused: true }), NOW)).toBe("Paused");
    expect(stateWords(check({ state: "cert_soon", cert_ends_at: iso(5 * 86_400_000 + 1000) }), NOW)).toBe("Certificate ends in 5 days");
    expect(stateWords(check({ state: "failing" }), NOW)).toMatch(/^Not answering since /);
    expect(stateWords(check({ overdue: true }), NOW)).toMatch(/^Not checked since /);
    expect(daysLeft(null, NOW)).toBeNull();
  });
});

describe("Websites tab", () => {
  it("invites the first website when there is none", async () => {
    setup("admin", []);
    expect(await screen.findByText(NO_CHECKS)).toBeTruthy();
  });

  it("lists a website with its answer time and certificate", async () => {
    setup("viewer", [check()]);
    expect(await screen.findByText("Main site")).toBeTruthy();
    expect(screen.getByText("Answers")).toBeTruthy();
    expect(screen.getByText(/answered in 120 ms/)).toBeTruthy();
    expect(screen.getByText(/certificate ends in 59 days|certificate ends in 60 days/)).toBeTruthy();
  });

  it("shows a failing and a certificate warning apart", async () => {
    setup("viewer", [check({ state: "failing" }), check({ id: "c2", name: "Shop", state: "cert_soon", cert_ends_at: iso(5 * 86_400_000 + 1000) })]);
    expect(await screen.findByText(/Not answering since/)).toBeTruthy();
    expect(screen.getByText("Certificate ends in 5 days")).toBeTruthy();
  });

  it("keeps adding and changing for an admin", async () => {
    setup("viewer", [check()]);
    await screen.findByText("Main site");
    expect(screen.getByRole("button", { name: "Add website" }).getAttribute("aria-disabled")).toBe("true");
  });

  it("adds a website with only a name and an address", async () => {
    const { calls } = setup("admin", [], {}, { "POST /api/monitoring/checks": () => json(check(), 201) });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add website" }));
    await user.type(screen.getByLabelText("Name"), "Main site");
    await user.type(screen.getByLabelText("Address"), "https://omnikrux.com");
    await user.click(document.querySelector("form button[type=submit]")!);
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ name: "Main site", url: "https://omnikrux.com", every_minutes: 5, cert_days: 14 });
  });

  it("refuses an address that is not http or https before asking the server", async () => {
    const { calls } = setup("admin", []);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add website" }));
    await user.type(screen.getByLabelText("Name"), "x");
    await user.type(screen.getByLabelText("Address"), "ftp://x");
    await user.click(document.querySelector("form button[type=submit]")!);
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "The address starts with http:// or https://.");
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("says the server's words when it refuses an address", async () => {
    setup("admin", [], {}, { "POST /api/monitoring/checks": () => json({ detail: { code: "blocked_address", message: "That address is not allowed." } }, 422) });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add website" }));
    await user.type(screen.getByLabelText("Name"), "x");
    await user.type(screen.getByLabelText("Address"), "http://169.254.169.254/");
    await user.click(document.querySelector("form button[type=submit]")!);
    expect(await screen.findByText("That address is not allowed.")).toBeTruthy();
  });

  it("shows the changes and the incident, and hides change controls below admin", async () => {
    const { write } = setup("operator", [check({ state: "failing" })], { check: "c1" });
    expect(await screen.findByText(/connection was refused/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Check now" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
    await userEvent.setup().click(screen.getByText("Open incident"));
    expect(write).toHaveBeenCalledWith({ tab: "incidents", incident: "i9" });
  });

  it("asks before removing", async () => {
    const { calls } = setup("admin", [check()], { check: "c1" }, { "DELETE /api/monitoring/checks/c1": () => new Response(null, { status: 204 }) });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Remove" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(screen.getAllByRole("button", { name: "Remove" })[0]!);
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
  });
});
