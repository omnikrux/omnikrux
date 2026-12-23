import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { CLOUD_PROVIDERS, connectAsked } from "../features/settings/cloudProviders";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi, onTestFinished } from "vitest";
import { grantsFixture } from "../test/grants";
import InfraApp from "./InfraApp";
import { labelY } from "./Canvas";

const iso = (minAgo = 1) => new Date(Date.now() - minAgo * 60_000).toISOString();
const account = (over: object = {}) => ({
  id: "a1", provider: "aws", name: "AWS 1234", state: "ok", phase: null, updated_at: iso(), tried_at: iso(), current: true, resources: 2, scopes: 1,
  error: null, notices: [], problems: [], ...over,
});
const overview = (over: object = {}) => ({
  accounts: [account()], has_logins: true, totals: { resources: 2, services: 1, environments: 1, by_provider: { aws: 2 } },
  grid: { environments: ["prod"], protected: ["prod"], services: [{ name: "orders", team: null, cells: { prod: { resources: 2, providers: ["aws"], regions: [["eu-west-1", 2]], current: true } } }] },
  not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [], ...over,
});
const res = (id: string, name: string) => ({
  id, name, native_id: `i-${id}`, kind: "vm", type: "ec2:instance", provider: "aws", account_id: "a1", account: "AWS 1234", scope: "1234", region: "eu-west-1",
  state: "running", service: "orders", environment: "prod", tags: { env: "prod" }, ips: [], current: true,
});
const found = { total: 2, groups: [{ service: "orders", resources: [res("r1", "web-1"), res("r2", "web-2")] }], stale_accounts: [] };

let ov: object;
let detail: () => object;
let envs: object[];
function serve() {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;
    if (url === "/api/infra/overview") return answer(ov);
    if (url.startsWith("/api/infra/coverage")) return answer({ accounts: [{ id: "a1", services: [{ status: "failed" }, { status: "denied" }, { status: "read" }] }] });
    if (url === "/api/infra/costs") return answer({ environments: [{ id: "e1", service: "orders", name: "prod", monthly_usd: 41.61, unpriced: 1, reason: null, link: null, usage_based: true, listed_at: iso() }] });
    if (url === "/api/infra/environments") return answer({ environments: envs, suggested: [] });
    if (url.startsWith("/api/infra/search")) return answer(found);
    if (url === "/api/infra/resources/r1") return answer({ resource: { ...res("r1", "web-1"), native_id: "i-1", created_at: null, first_seen: iso(), last_seen: iso() }, detail: { fields: [{ label: "Size", value: "t3.small" }], sections: [], fetched_at: iso(30), error: null, rich: true } });
    if (url === "/api/infra/resources/r1/detail") return answer(detail());
    return answer({}, 404);
  }));
}
const show = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><InfraApp /></QueryClientProvider>);

beforeEach(() => { envs = []; ov = overview(); detail = () => ({ fields: [], sections: [], fetched_at: null, error: null, rich: false }); serve(); location.hash = "#/infra"; });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); sessionStorage.clear(); });

describe("Cloud", () => {
  it("shows a viewer no write buttons", async () => {
    grantsFixture.current = [{ app: "infra", role: "viewer", scope: {} }];
    show();
    await screen.findByText("Services and environments");
    expect(screen.queryByRole("button", { name: /Refresh/ })).toBeNull();
    location.hash = "#/infra/build";
    fireEvent(window, new HashChangeEvent("hashchange"));
    await screen.findByRole("navigation", { name: "Cloud views" });
    await waitFor(() => expect(screen.queryByText("Services and environments")).toBeNull());
    expect(screen.queryByRole("button", { name: /New environment|Adopt/ })).toBeNull();
  });

  it("shows someone with access to one environment no account-wide views", async () => {
    grantsFixture.current = [{ app: "infra", role: "operator", scope: { environment: "e1" } }];
    show();
    await screen.findByText("Services and environments");
    const bar = within(screen.getByRole("navigation", { name: "Cloud views" }));
    expect(bar.getByRole("link", { name: "Build" })).toBeTruthy();
    for (const name of ["Coverage", "Split", "Write the code"]) expect(bar.queryByRole("link", { name })).toBeNull();
    expect(screen.queryByRole("button", { name: /Refresh/ })).toBeNull();
  });

  it("puts the monthly cost in the landing cell", async () => {
    show();
    expect(await screen.findByRole("button", { name: /^orders, .*About \$41\.61\/mo plus usage, 1 left out/i })).toBeTruthy();
    expect(screen.getByText(/On demand list prices/)).toBeTruthy();
  });

  it("explains itself and links to Settings when the hub has no cloud login", async () => {
    grantsFixture.current = [{ app: "omnikrux", role: "admin", scope: {} }, { app: "infra", role: "admin", scope: {} }];
    ov = overview({ has_logins: false, accounts: [] });
    show();
    expect(await screen.findByText("Connect your first cloud")).toBeTruthy();
    expect(screen.getAllByRole("link", { name: /^Connect / })).toHaveLength(Object.keys(CLOUD_PROVIDERS).length);
    expect(screen.getByText("Nothing in a cloud changes until you apply a plan.")).toBeTruthy();
    const tile = screen.getByRole("link", { name: /^Connect Hetzner, needs project token/ });
    expect(tile.getAttribute("href")).toBe("#/settings/cloud-accounts");
    fireEvent.click(tile);
    expect(connectAsked()).toBe("hetzner");
    expect(screen.queryByRole("combobox")).toBeNull();
  });

  it("tells a viewer to ask an administrator instead of linking to Settings", async () => {
    grantsFixture.current = [{ app: "infra", role: "viewer", scope: {} }];
    ov = overview({ has_logins: false, accounts: [] });
    show();
    expect(await screen.findByText(/Ask an OmniKrux administrator to connect a cloud account/)).toBeTruthy();
    expect(screen.queryByRole("link", { name: /^Connect / })).toBeNull();
  });

  it("still reaches the environments in Build when no cloud login is left", async () => {
    ov = overview({ has_logins: false, accounts: [] });
    envs = [{ id: "e1", name: "shop", status: "ready", definitions: [], account_ids: ["a1"], secrets: [], snapshots: [] }];
    show();
    fireEvent.click(await screen.findByRole("link", { name: "See your environments in Build" }));
    location.hash = "#/infra/build";
    fireEvent(window, new HashChangeEvent("hashchange"));
    expect(await screen.findByText(/login removed/)).toBeTruthy();
  });

  it("shows the same empty state on Drift, and on Build with no environments (ops-R13)", async () => {
    ov = overview({ has_logins: false, accounts: [] });
    envs = [];
    location.hash = "#/infra/drift";
    show();
    expect(await screen.findByRole("heading", { name: /Connect your first cloud|No cloud accounts yet/ })).toBeTruthy();
    location.hash = "#/infra/build";
    fireEvent(window, new HashChangeEvent("hashchange"));
    expect(await screen.findByRole("heading", { name: /Connect your first cloud|No cloud accounts yet/ })).toBeTruthy();
  });

  it("scrolls the view bar, not the page, to the current view, on load and on change", async () => {
    // A bar 100 px wide at the left edge; the links sit further right, as on a narrow screen.
    const right: Record<string, number> = { Build: 340, Grade: 460 };
    const rect = vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      const r = this.tagName === "NAV" ? 100 : (right[this.textContent ?? ""] ?? 0);
      return { left: Math.max(0, r - 60), right: r } as DOMRect;
    });
    const resized = new Set<() => void>();
    vi.stubGlobal("ResizeObserver", class { constructor(private call: () => void) {} observe() { resized.add(this.call); } disconnect() { resized.delete(this.call); } });
    location.hash = "#/infra/build";
    show();
    const bar = () => screen.getByRole("navigation", { name: "Cloud views" });
    await waitFor(() => expect(bar().scrollLeft).toBe(240));
    bar().scrollLeft = 0;
    location.hash = "#/infra/grade";
    fireEvent(window, new HashChangeEvent("hashchange"));
    await waitFor(() => expect(bar().scrollLeft).toBe(360));
    // A page scrollbar appears and narrows the bar: it lines up again.
    bar().scrollLeft = 0;
    resized.forEach(call => call());
    expect(bar().scrollLeft).toBe(360);
    rect.mockRestore();
  });

  it("tells on the Clouds card when some reads failed", async () => {
    grantsFixture.current = [{ app: "infra", role: "operator", scope: {} }];
    show();
    expect(await screen.findByText(/^Updated .*, 2 reads failed\./)).toBeTruthy();
    expect(screen.getByRole("link", { name: "See which" }).getAttribute("href")).toBe("#/infra/coverage");
  });

  it("says in Build that an account could not be scanned", async () => {
    ov = overview({ accounts: [account({ state: "failed", updated_at: iso(90), error: { code: "auth", message: "Sign in again." } })] });
    location.hash = "#/infra/build";
    show();
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("could not be scanned");
    expect(within(alert).getByRole("button", { name: "Try again" })).toBeTruthy();
  });

  const failing = { code: "net", message: "Old failure text.", fix: "Try later." };
  const row = { code: "accounts_failing", count: 1, text: "1 cloud account failed its last sync", worst: "Beta", resource_id: null };

  it("says syncing again after a failure, and hides the old failure and its row", async () => {
    ov = overview({ accounts: [account({ id: "b", name: "Beta", state: "syncing", phase: "Reading", updated_at: iso(90), error: failing })], needs_look: [{ ...row }] });
    show();
    await screen.findByText(/Syncing again, the last try failed: Reading/);
    expect(screen.queryByText("Old failure text.")).toBeNull();
    expect(screen.queryByText(/failed its last sync/)).toBeNull();
  });

  it("keeps the failed account in the row while another account syncs", async () => {
    ov = overview({ accounts: [account({ id: "a", name: "Alpha", state: "syncing", phase: "Reading", updated_at: iso(90) }), account({ id: "b", name: "Beta", state: "failed", updated_at: iso(90), error: failing })], needs_look: [{ ...row, count: 1 }] });
    show();
    expect(await screen.findByText("1 cloud account failed its last sync")).toBeTruthy();
    expect(screen.getAllByText("Beta").length).toBeGreaterThan(0);
  });

  it("shows no tabs or search before the first answer", () => {
    show();
    expect(screen.queryByRole("navigation", { name: "Cloud views" })).toBeNull();
    expect(screen.getByText("Loading Cloud…")).toBeTruthy();
  });

  it("searches with the keyboard: / focuses, arrows move, Enter opens, Escape clears", async () => {
    show();
    await screen.findByText("Services and environments");
    fireEvent.keyDown(window, { key: "/" });
    const box = screen.getByRole("combobox");
    expect(document.activeElement).toBe(box);
    fireEvent.change(box, { target: { value: "web" } });
    await screen.findByText("web-2");
    fireEvent.keyDown(box, { key: "ArrowDown" });
    expect(screen.getByRole("option", { name: /web-2/ }).getAttribute("aria-selected")).toBe("true");
    fireEvent.keyDown(box, { key: "ArrowUp" });
    fireEvent.keyDown(box, { key: "Enter" });
    expect(await screen.findByRole("dialog", { name: "Resource web-1" })).toBeTruthy();
    expect(location.hash).toBe("#/infra/resource/r1");
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    fireEvent.keyDown(box, { key: "Escape" });
    expect((box as HTMLInputElement).value).toBe("");
  });

  it("does not steal / from a field", async () => {
    show();
    const box = await screen.findByRole("combobox");
    const other = document.createElement("input");
    document.body.append(other);
    other.focus();
    fireEvent.keyDown(other, { key: "/" });
    expect(document.activeElement).not.toBe(box);
    other.remove();
  });

  it("shows the cached detail with its age and the error when the live read fails", async () => {
    detail = () => ({ fields: [{ label: "Size", value: "t3.small" }], sections: [], fetched_at: iso(30), error: { code: "expired_login", message: "The login expired." }, rich: true });
    location.hash = "#/infra/resource/r1";
    show();
    expect(await screen.findByText(/The login expired\./)).toBeTruthy();
    expect(screen.getByText(/Showing what was read 30 min ago/)).toBeTruthy();
    expect(screen.getByText("t3.small")).toBeTruthy();
  });

  it("disables the refresh button of an account that is syncing and says its phase", async () => {
    ov = overview({ accounts: [account({ state: "syncing", phase: "Finding subscriptions" }), account({ id: "a2", name: "AWS 5678" })] });
    show();
    expect(await screen.findByText("Syncing: Finding subscriptions")).toBeTruthy();
    expect((screen.getByRole("button", { name: "Refresh AWS 1234" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Refresh AWS 5678" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("ranks what needs a look above the grid, names the worst item with its days, and splits the regions", async () => {
    // Noon, so "four days and an hour from now" never crosses midnight.
    vi.useFakeTimers({ toFake: ["Date"] });
    vi.setSystemTime(new Date("2026-06-15T12:00:00Z"));
    onTestFinished(() => void vi.useRealTimers());
    const expires = new Date(Date.now() + 4 * 86_400_000 + 3_600_000).toISOString();
    ov = overview({
      grid: { environments: ["prod"], protected: ["prod"], services: [{ name: "orders", team: "team-data", cells: { prod: { resources: 25, providers: ["aws"], regions: [["us-east-1", 16], ["eu-west-1", 9]], current: true } } }] },
      needs_look: [
        { code: "certs_expiring", count: 2, text: "2 certificates expire within 30 days", worst: "api.acme-pay.com", resource_id: "r1", expires },
        { code: "waste", count: 1, text: "1 final snapshot waiting for removal", worst: "orders-db-final", resource_id: null, resources: 0, snapshots: [{ name: "orders-db-final", remove_after: "2026-12-15T10:00:00Z", environment_id: "e1" }] },
      ],
    });
    show();
    const strip = await screen.findByRole("region", { name: "Needs a look" });
    expect(strip.textContent).toContain("api.acme-pay.com4 days left");
    expect(screen.getByRole("link", { name: "orders-db-final removed on 15 Dec" }).getAttribute("href")).toBe("#/infra/build/e1");
    // The cost comes after the counts once it is read, so the exact name is waited for, not matched by its start.
    expect(await screen.findByRole("button", { name: "orders, prod, protected: 25 resources, us-east-1 16, eu-west-1 9, About $41.61/mo plus usage, 1 left out" })).toBeTruthy();
    expect(screen.getByTitle("team tag").textContent).toBe("team-data");
  });

  it("draws no attention box when nothing needs a look", async () => {
    show();
    await screen.findByText("Services and environments");
    expect(screen.queryByRole("region", { name: "Needs a look" })).toBeNull();
  });
});

describe("canvas labels", () => {
  it("keeps a label off a box, and leaves it where nothing is in the way", () => {
    const box = { x: 0, y: 100, w: 200, h: 60 };
    expect(labelY(100, 40, 5, [[box, false]])).toBe(40);
    const moved = labelY(100, 130, 5, [[box, false]]);
    expect(moved + 9 <= box.y || moved - 9 >= box.y + box.h).toBe(true);
    expect(labelY(100, 140, 5, [[box, true]])).toBe(140);
  });
});
