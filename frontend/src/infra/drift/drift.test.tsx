import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import InfraApp from "../InfraApp";
import { CloudSettings } from "../CloudSettings";
import { headline } from "./Drift";
import { gitProblem } from "../places/AccountPlaces";
import { inputProblem } from "../../features/settings/ConnectAccountDialog";
import type { Decision, Rule, Source } from "./api";

const iso = (minAgo = 1) => new Date(Date.now() - minAgo * 60_000).toISOString();
const row = (id: string, over: Partial<Decision> = {}): Decision => ({
  id, environment_id: "e1", environment_name: "prod", key: "shop_orders", resource_type: "aws_db_instance", provider: "aws", field: "core.publicly_accessible",
  missing: false, extra: false, sensitive: false, code: false, cloud: true, found_at: iso(10), suggestion: "put_back", outcome: "pending", can_accept: true, rule: null, source: null, ...over,
});
const found: Source = { status: "found", who: "Priya", how: "the AWS Console", at: iso(30), action: "ModifyDBInstance", reason: "Priya made this change from the AWS Console, today at 11:54.", message: null };
const rule: Rule = { id: "r1", provider: "aws", resource_type: "aws_autoscaling_group", field: "desired_capacity", source: "builtin", created_by: null, created_at: iso() };

let rows: Decision[];
let calls: { method: string; url: string; body: unknown }[];
let routes: Record<string, () => [number, unknown]>;
let rules: Rule[];
let fromCloud: boolean;
function serve() {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;
    const own = routes[`${method} ${url}`];
    if (own) { const [status, value] = own(); return answer(value, status); }
    const [path, query] = url.split("?");
    if (path === "/api/infra/drift/decisions") {
      const env = new URLSearchParams(query).get("environment");
      const items = rows.filter(r => !env || r.environment_id === env);
      return answer({ items, total: items.length, expected: 1, checked_at: iso(4), environments: ["e1", "e2"].map(id => ({ id, name: id === "e1" ? "prod" : "staging", count: rows.filter(r => r.environment_id === id).length })).filter(e => e.count) });
    }
    if (path.endsWith("/source")) return answer(found);
    if (url === "/api/infra/drift/settings") return answer({ hours: 6, checked_at: iso(4), next_at: iso(-60), checking: false, watch: true, watched_at: null, watch_problems: [], watch_accounts: 0 });
    if (url === "/api/infra/drift/expected") return answer({ items: rules });
    if (method === "DELETE") { rules = []; return answer(null, 204); }
    if (url === "/api/infra/overview") return answer({ accounts: [], has_logins: true, totals: { resources: 0, services: 0, environments: 0, by_provider: {} }, grid: { environments: [], protected: [], services: [] }, not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [] });
    if (url === "/api/infra/environments") return answer({ environments: [{ id: "e1", service: "shop", name: "prod", status: "drift", from_cloud: fromCloud, account_ids: [], snapshots: [], definitions: [], secrets: [] }], suggested: [] });
    return answer({ detail: { code: "not_found", message: "No such thing." } }, 404);
  }));
}
const wrap = (node: React.ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{node}</QueryClientProvider>);
const open = (hash = "#/infra/drift") => { location.hash = hash; return wrap(<InfraApp />); };
const posted = () => calls.filter(c => c.method === "POST");
const card = async (name: string) => within((await screen.findByRole("heading", { name })).closest("li")!);

beforeEach(() => { rows = [row("d1")]; calls = []; routes = {}; rules = [rule]; fromCloud = false; serve(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); location.hash = ""; });

describe("drift decisions", () => {
  it("names the field it is about", () => {
    expect(headline(row("x", { field: "extras.tags.owner" }))).toBe("Tag owner changed");
    expect(headline(row("x", { field: "core.multi_az" }))).toBe("Multi az changed");
    expect(headline(row("x", { field: null, missing: true }))).toBe("Gone from the cloud");
  });

  it("shows the values, who did it and a badge, and puts it back", async () => {
    routes["POST /api/infra/drift/decisions/d1"] = () => { rows = []; return [200, { decision: row("d1", { outcome: "put_back" }), plan: { id: "p9" }, rule: null, hidden: 0 }]; };
    open();
    const c = await card("Public access setting changed");
    expect(await c.findByText("ModifyDBInstance")).toBeTruthy();
    expect(c.getByText("aws_db_instance.shop_orders")).toBeTruthy();
    expect(screen.getByRole("link", { name: /Drift\s*1\s*to decide/ })).toBeTruthy();
    fireEvent.click(c.getByRole("button", { name: "Put it back" }));
    const link = await screen.findByRole("link", { name: "open in Build" });
    expect(link.getAttribute("href")).toBe("#/infra/build/e1?plan=p9");
    expect(posted()[0].body).toEqual({ choice: "put_back" });
    await waitFor(() => expect(screen.queryByRole("link", { name: /to decide/ })).toBeNull());
    // Only a plan exists, so the page must not claim a match.
    expect(await screen.findByText(/Build still shows shop \/ prod as drifted/)).toBeTruthy();
    expect(screen.queryByText(/matches its code/)).toBeNull();
  });

  it("says which environment could not be checked, and never a bare No drift (X69)", async () => {
    rows = []; fromCloud = true;
    const env = (id: string, name: string, status: string) => ({ id, service: "shop", name, status: "ok", from_cloud: true, drift: { status, checked_at: iso(4), message: status === "failed" ? "Access was refused." : null }, account_ids: [], snapshots: [], definitions: [], secrets: [] });
    routes["GET /api/infra/environments"] = () => [200, { environments: [env("e1", "prod", "failed"), env("e2", "staging", "in_sync")], suggested: [] }];
    open();
    expect(await screen.findByText("1 of 2 environments read, 1 could not be read")).toBeTruthy();
    expect(screen.getByRole("link", { name: "shop / prod" }).getAttribute("href")).toBe("#/infra/build/e1");
    expect(screen.getByText(/No drift in what could be checked/)).toBeTruthy();
    expect(screen.queryByText(/match(es)? (its|their) code/)).toBeNull();
  });

  it("says when no event explains it, and never shows a sensitive value", async () => {
    rows = [row("d1", { sensitive: true, code: "x-secret", cloud: "y-secret", source: { ...found, status: "none", reason: null } })];
    open();
    expect(await screen.findByText(/No activity-log event explains this change/)).toBeTruthy();
    expect(screen.getAllByText("hidden, sensitive value")).toHaveLength(2);
    expect(screen.queryByText(/secret/)).toBeNull();
    expect(calls.some(c => c.url.endsWith("/source"))).toBe(false);
  });

  it("says why the log could not be read and tries again", async () => {
    let tries = 0;
    routes["GET /api/infra/drift/decisions/d1/source"] = () => (tries++ ? [200, found] : [200, { ...found, status: "unavailable", reason: null, message: "Access was refused." }]);
    open();
    expect(await screen.findByText(/Access was refused/)).toBeTruthy();
    expect(screen.getByText("Who made it: unknown")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Check the log again" }));
    expect(await screen.findByText("ModifyDBInstance")).toBeTruthy();
  });

  it("asks for a source only once the card is on screen", async () => {
    let see = () => {};
    vi.stubGlobal("IntersectionObserver", class { constructor(cb: (e: { isIntersecting: boolean }[]) => void) { see = () => cb([{ isIntersecting: true }]); } observe() {} disconnect() {} });
    open();
    await screen.findByRole("heading", { name: "Public access setting changed" });
    expect(calls.some(c => c.url.endsWith("/source"))).toBe(false);
    see();
    expect(await screen.findByText("ModifyDBInstance")).toBeTruthy();
  });

  it("keeps the card and the server's words when a choice fails", async () => {
    routes["POST /api/infra/drift/decisions/d1"] = () => [409, { detail: { code: "decided", message: "Already decided." } }];
    open();
    const c = await card("Public access setting changed");
    fireEvent.click(c.getByRole("button", { name: "Accept into code" }));
    expect((await c.findByRole("alert")).textContent).toBe("Already decided.");
    expect(c.getByRole("button", { name: "Accept into code" }).hasAttribute("disabled")).toBe(false);
  });

  it("offers no Accept where the server would refuse it", async () => {
    rows = [row("d1", { missing: true, field: null }), row("d2", { sensitive: true, code: null, cloud: null, field: "core.password", key: "other" })];
    open();
    await screen.findByRole("heading", { name: "Gone from the cloud" });
    expect(screen.getAllByRole("button", { name: "Put it back" })).toHaveLength(2);
    expect(screen.queryByRole("button", { name: "Accept into code" })).toBeNull();
  });

  it("offers Write the code instead of Accept for code written from the cloud", async () => {
    fromCloud = true;
    rows = [row("d1", { can_accept: false })];
    open();
    const c = await card("Public access setting changed");
    expect((await c.findByRole("link", { name: /Write the code again/ })).getAttribute("href")).toBe("#/infra/code");
    expect(c.queryByRole("button", { name: "Accept into code" })).toBeNull();
  });

  it("filters by environment and says how many were hidden", async () => {
    rows = [row("d1"), row("d2", { environment_id: "e2", environment_name: "staging", field: "core.instance_type", suggestion: "accept" })];
    routes["POST /api/infra/drift/decisions/d2"] = () => { rows = [rows[0]]; return [200, { decision: row("d2", { field: "core.instance_type" }), plan: null, rule, hidden: 3 }]; };
    open("#/infra/drift?environment=e2");
    const c = await card("Instance size changed");
    expect(screen.queryByRole("heading", { name: "Public access setting changed" })).toBeNull();
    expect(screen.getByRole("button", { name: "All (2)" })).toBeTruthy();
    fireEvent.click(c.getByRole("button", { name: "Always expect this kind of change" }));
    expect(await screen.findByText("Hidden: 3 changes like this are now expected")).toBeTruthy();
    expect(posted()[0].body).toEqual({ choice: "expect" });
    expect(document.activeElement?.textContent).toContain("core.instance_type Hidden: 3 changes");
  });

  it("shows hidden rows with the rule and stops hiding them, with Undo", async () => {
    open();
    await screen.findByRole("heading", { name: "Public access setting changed" });
    routes["GET /api/infra/drift/decisions?expected=1"] = () => [200, { items: [row("x1", { rule, field: "core.desired_capacity" })], total: 0, expected: 1, environments: [], checked_at: iso() }];
    fireEvent.click(screen.getByRole("button", { name: "1 expected change hidden, show" }));
    const list = within(await screen.findByRole("list", { name: "Expected changes" }));
    expect(list.getByText(/Hidden by a built-in rule/)).toBeTruthy();
    expect(list.queryByRole("button", { name: "Put it back" })).toBeNull();
    routes["POST /api/infra/drift/expected"] = () => [201, rule];
    fireEvent.click(list.getByRole("button", { name: /Stop hiding/ }));
    fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() => expect(posted()[0]?.body).toEqual({ provider: "aws", resource_type: "aws_autoscaling_group", field: "desired_capacity" }));
    expect(calls.some(c => c.method === "DELETE" && c.url === "/api/infra/drift/expected/r1")).toBe(true);
  });

  it("shows the changes of one resource as one card, a line each, and takes them with one Accept", async () => {
    rows = [row("d1", { field: "extras.tags.owner" }), row("d2", { field: "core.versioning" })];
    routes["POST /api/infra/drift/decisions/d1"] = () => { rows = []; return [200, { decision: row("d1", { outcome: "accepted" }), plan: null, rule: null, hidden: 0 }]; };
    open();
    const c = await card("2 changes");
    expect(c.getByRole("group", { name: "Tag owner changed" })).toBeTruthy();
    expect(c.getByRole("group", { name: "Versioning changed" })).toBeTruthy();
    expect(c.getAllByRole("button", { name: "Put it back" })).toHaveLength(1);
    fireEvent.click(c.getByRole("button", { name: "Accept all 2 into code" }));
    await waitFor(() => expect(posted()[0]?.body).toEqual({ choice: "accept", together: ["d2"] }));
    expect(await screen.findByText(/Accepted all 2 changes into code/)).toBeTruthy();
  });

  it("says there is nothing to compare, not that all is well, when no environment can be compared", async () => {
    rows = [];
    routes["GET /api/infra/environments"] = () => [200, { environments: [{ id: "e1", service: "shop", name: "prod", status: "draft", from_cloud: false, last_apply_at: null, account_ids: [], snapshots: [], definitions: [], secrets: [] }], suggested: [] }];
    open();
    expect(await screen.findByText(/Nothing to compare yet/)).toBeTruthy();
    expect(screen.queryByText(/matches its code/)).toBeNull();
  });

  it("does not claim a match it cannot know, and checks now", async () => {
    rows = [];
    routes["POST /api/infra/drift/check"] = () => [202, { hours: 6, checked_at: iso(), next_at: null, checking: true }];
    open();
    expect(await screen.findByText(/Build still shows shop \/ prod as drifted/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Check now" }));
    expect(await screen.findByText("Checking every environment now.")).toBeTruthy();
  });

  it("removes an expected rule in Settings", async () => {
    wrap(<CloudSettings />);
    fireEvent.click(await screen.findByRole("button", { name: "Remove aws_autoscaling_group desired_capacity" }));
    expect(await screen.findByText(/No rules/)).toBeTruthy();
    expect(calls.some(c => c.method === "DELETE" && c.url === "/api/infra/drift/expected/r1")).toBe(true);
    routes["POST /api/infra/drift/expected"] = () => [201, rule];
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(posted()).toHaveLength(1));
    fireEvent.click(screen.getByRole("button", { name: "Restore built-in rules" }));
    await waitFor(() => expect(posted()[1]?.url).toBe("/api/infra/drift/expected/builtin"));
  });
});

describe("plain words for what a server or Git would refuse", () => {
  it("says which ID is wrong before anything is sent", () => {
    expect(inputProblem({ provider: "gcp", source: "entered", project_id: "BAD ID!", service_account_key: "{}" })).toMatch(/^Project ID is/);
    expect(inputProblem({ provider: "azure", source: "cli", subscription_id: "nope" })).toMatch(/^Subscription ID is/);
    expect(inputProblem({ provider: "gcp", source: "entered", project_id: "engineering-dev", service_account_key: "{}" })).toBeNull();
  });

  it("turns a Git error into a sentence", () => {
    expect(gitProblem("fatal: unable to access 'https://nope.invalid/x.git/': Could not resolve host: nope.invalid")).not.toMatch(/fatal|unable to access/);
  });
});

describe("drift when the environments can't be read", () => {
  it("says so and does not say there is nothing to decide", async () => {
    rows = [];
    routes["GET /api/infra/environments"] = () => [500, { detail: { code: "x", message: "The list broke." } }];
    open();
    expect(await screen.findByText(/The list broke/)).toBeTruthy();
    await screen.findByRole("button", { name: "Check now" });
    expect(screen.queryByText(/Nothing to decide/)).toBeNull();
  });
});
