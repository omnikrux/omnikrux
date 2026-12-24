import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import InfraApp from "../InfraApp";
import { countsText, type Definition, type Environment, type HistoryRow, type Plan, type Snapshot } from "./api";
import { outcome } from "./History";
import { StatusBadge } from "./Environments";
import { admin, grantsFixture } from "../../test/grants";
import { CloudSettings, nextText } from "../CloudSettings";
import { changedLines, connect, remove, rename } from "./model";
import Form from "./Form";
import { CopyPanel, RebuildPanel } from "./Replicate";

const iso = (minAgo = 1) => new Date(Date.now() - minAgo * 60_000).toISOString();
const def = (key: string, type: Definition["type"], core: Definition["core"] = {}, links: Definition["links"] = []): Definition =>
  ({ key, type, provider: "aws", account_id: "a1", region: "eu-west-1", core, extras: {}, links, adopted_from: null });
const environment = (over: Partial<Environment> = {}): Environment => ({
  id: "e1", service: "orders", name: "prod", protected: true, account_ids: ["a1"], region: "eu-west-1", status: "in_sync", last_apply_at: iso(60), plan_id: null,
  secrets: [{ id: "s1", key: "orders-db", name: "password" }], snapshots: [],
  definitions: [def("orders-net", "network", { cidr: "10.0.0.0/16", subnets: [] }), def("orders-db", "database", { engine: "postgres", size: "db.t3.micro", storage_gb: 20 }, [{ to: "orders-net", kind: "network" }])],
  version: "v0", ...over,
});
const plan = (over: Partial<Plan> = {}): Plan => ({
  id: "p1", environment_id: "e1", status: "ready", code: {}, apply_at: null, error: null, created_at: iso(),
  changes: [{ key: "orders-db", action: "delete", fields: [], note: "A final snapshot orders-db-final is kept 7 days." }], ...over,
});
const overview = {
  accounts: [{ id: "a1", provider: "aws", name: "AWS 1234", state: "ok", phase: null, updated_at: iso(), tried_at: iso(), current: true, resources: 2, scopes: 1, error: null, notices: [], problems: [] }],
  has_logins: true, totals: { resources: 2, services: 2, environments: 1, by_provider: { aws: 2 } },
  grid: { environments: ["prod", "none"], protected: [], services: [{ name: "shop", team: null, cells: { prod: { resources: 2, providers: ["aws"], regions: [["eu-west-1", 1]], current: true }, none: { resources: 1, providers: ["aws"], regions: [["eu-west-1", 1]], current: true } } }] },
  not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [],
};

let calls: { method: string; url: string; body: any }[];
let env: Environment;
let current: Plan;
let routes: Record<string, (body: any) => [number, unknown]>;
let stamps = 0;
function serve() {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ method, url, body });
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;
    const own = routes[`${method} ${url}`];
    if (own) { const [status, value] = own(body); return answer(value, status); }
    if (url === "/api/infra/overview") return answer(overview);
    if (url === "/api/infra/environments" && method === "GET") return answer({ environments: [env], suggested: [{ service: "shop", environment: "prod", resources: 2 }] });
    if (url === "/api/infra/environments/e1") return answer(env);
    if (url === "/api/infra/environments/e1/definitions") return answer({ code: { "main.tf": `resource "x" {}\n# ${body.definitions.length}` }, problems: [], version: `v${++stamps}` });
    if (url === "/api/infra/environments/e1/code") return answer({ files: [{ name: "main.tf", text: `resource "x" {}\n# ${env.definitions.length}` }] });
    if (url === "/api/infra/environments/e1/history") return answer({ items: [] });
    if (url === "/api/infra/environments/e1/drift") return answer({ items: [], checked_at: iso() });
    if (url === "/api/infra/environments/e1/plans") return answer(current);
    if (url === "/api/infra/plans/p1") return answer(current);
    if (url.startsWith("/api/infra/plans/p1/output")) return answer({ lines: [], next: 0 });
    return answer({ detail: { code: "nope", message: "No such thing." } }, 404);
  }));
}
const node = (id: string, column: string, over = {}) => ({ id, type: id.split(".")[0], name: id.split(".")[1], resource_id: null, column, count: 1, external: false, drift: 0, ...over });
const sent = (method: string, url: string) => calls.filter(c => c.method === method && c.url === url);
const open = (hash: string) => {
  location.hash = hash;
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><InfraApp /></QueryClientProvider>);
};

beforeEach(() => { stamps = 0; calls = []; env = environment(); current = plan(); routes = {}; serve(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); location.hash = ""; });

describe("model", () => {
  const defs = [def("n", "network"), def("v", "vm"), def("lb", "load_balancer", { listeners: [{ port: 443, certificate_key: "c" }] }, [{ to: "v", kind: "target" }]), def("c", "certificate")];
  it("connects in whichever direction the types allow", () => {
    expect(connect(defs, "n", "v")![1].links).toEqual([{ to: "n", kind: "network" }]);
    expect(connect(defs, "n", "c")).toBeNull();
  });
  it("renames and removes every mention of a key", () => {
    expect(rename(defs, "v", "web")[2].links).toEqual([{ to: "web", kind: "target" }]);
    expect(remove(defs, "v")[1].links).toEqual([]);
    expect(rename(defs, "c", "cert")[2].core.listeners).toEqual([{ port: 443, certificate_key: "cert" }]);
  });
  it("marks only the changed lines", () => {
    expect(changedLines("a\nb\nc", "a\nB\nc\nd")).toEqual([false, true, false, true]);
  });
});

describe("environments", () => {
  it("lists managed and suggested environments", async () => {
    open("#/infra/build");
    expect(await screen.findByRole("link", { name: /prod.*In sync/s })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Adopt shop prod" })).toBeTruthy();
  });
  it("shows what comes in before adopting and sends only the ticked ones", async () => {
    routes["POST /api/infra/environments/adopt"] = body => body.preview
      ? [200, { resources: [
        { id: "r1", name: "web-1", type: "ec2:instance", provider: "aws", include: true, reason: null, pickable: true },
        { id: "r2", name: "tf-1", type: "ec2:instance", provider: "aws", include: false, reason: "Managed by another Terraform.", pickable: true },
        { id: "r3", name: "fn-1", type: "lambda", provider: "aws", include: false, reason: "This type is not supported yet.", pickable: false },
      ] }]
      : [200, { environment: env, plan: current }];
    open("#/infra/build");
    fireEvent.click(await screen.findByRole("button", { name: "Adopt shop prod" }));
    expect(await screen.findByText("1 of 3 will be adopted.")).toBeTruthy();
    expect(screen.getByText(/1 cannot be edited by Build yet/)).toBeTruthy();
    // Only what is a choice has a box.
    expect(screen.getAllByRole("checkbox")).toHaveLength(1);
    expect(screen.getByRole("checkbox", { name: /tf-1/ })).toBeTruthy();
    expect(within(screen.getByRole("list", { name: "Left out" })).getByText("fn-1")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Adopt 1 resource" }));
    await waitFor(() => expect(location.hash).toBe("#/infra/build/e1"));
    expect(sent("POST", "/api/infra/environments/adopt")[1].body).toEqual({ service: "shop", environment: "prod", include: ["r1"] });
  });
  it("adopts Oracle resources", async () => {
    routes["POST /api/infra/environments/adopt"] = body => body.preview
      ? [200, { resources: [{ id: "r1", name: "web-1", type: "Instance", provider: "oci", include: true, reason: null, pickable: true }] }]
      : [200, { environment: env, plan: current }];
    open("#/infra/build");
    fireEvent.click(await screen.findByRole("button", { name: "Adopt shop prod" }));
    fireEvent.click(await screen.findByRole("button", { name: "Adopt 1 resource" }));
    await waitFor(() => expect(location.hash).toBe("#/infra/build/e1"));
    expect(screen.queryByText(/later step/)).toBeNull();
  });
});

describe("editor", () => {
  it("shows what each change costs a month and the total", async () => {
    current = plan();
    env = environment({ plan_id: "p1" });
    const cost = { monthly_usd: -12.41, unpriced: 0, reason: null, link: null, usage_based: false, listed_at: "2026-12-11T00:00:00Z" };
    routes["GET /api/infra/plans/p1/cost"] = () => [200, { cost: { ...cost, lines: [{ address: "orders-db", monthly_usd: -12.41, reason: null, usage_based: false, unit: null, note: null, link: null }] } }];
    routes["GET /api/infra/environments/e1/cost"] = () => [200, { cost: { ...cost, monthly_usd: 1234.5, unpriced: 2 } }];
    open("#/infra/build/e1");
    expect(await screen.findByText("About $1,234.50/mo, 2 resources not priced")).toBeTruthy();
    expect(screen.getByText(/list prices in USD from 11 Dec/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Last plan" }));
    expect(await screen.findByText("Monthly change: -$12.41 (estimate)")).toBeTruthy();
    expect(screen.getByText("-$12.41/mo")).toBeTruthy();
  });

  it("says why there is no price and still offers the apply", async () => {
    env = environment({ plan_id: "p1" });
    const why = { monthly_usd: null, reason: "the AWS login needs pricing:GetProducts", usage_based: false, link: null };
    routes["GET /api/infra/plans/p1/cost"] = () => [200, { cost: { ...why, unpriced: 1, listed_at: null, lines: [{ ...why, address: "orders-db", unit: null, note: null }] } }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Last plan" }));
    expect(await screen.findAllByText("No price: the AWS login needs pricing:GetProducts")).toHaveLength(2);
    expect(screen.getByRole("button", { name: "Apply 1 change" })).toBeTruthy();
  });

  it("says once why several blocks need attention", async () => {
    env = environment({ problems: [{ key: "orders-net", field: "region", message: "This region is off." }, { key: "orders-db", field: "region", message: "This region is off." }] });
    open("#/infra/build/e1");
    expect(await screen.findByText("2 blocks need attention: This region is off.")).toBeTruthy();
  });

  it("adds from the palette, saves the whole list and shows the code", async () => {
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "VM" }));
    expect(screen.getByRole("button", { name: /orders-vm, VM/ })).toBeTruthy();
    await waitFor(() => expect(sent("PUT", "/api/infra/environments/e1/definitions").at(-1)!.body.definitions).toHaveLength(3), { timeout: 3000 });
    await waitFor(() => expect(screen.getByText("# 3")).toBeTruthy());
  });
  it("puts the keyboard focus on the new block's first field after adding from the palette", async () => {
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "VM" }));
    const settings = screen.getByRole("region", { name: "Settings" });
    await waitFor(() => expect(settings.contains(document.activeElement)).toBe(true));
  });
  it("shows a problem at its field and does not plan", async () => {
    routes["PUT /api/infra/environments/e1/definitions"] = () => [200, { code: {}, problems: [{ key: "orders-db", field: "core.size", message: "Choose a size." }] }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "VM" }));
    fireEvent.click(screen.getByRole("button", { name: "Review plan" }));
    expect(await screen.findByText("Choose a size.")).toBeTruthy();
    expect(sent("POST", "/api/infra/environments/e1/plans")).toHaveLength(0);
  });
  it("clears 'Fix the marked fields first.' once the save answers with no problems", async () => {
    let bad = true;
    routes["PUT /api/infra/environments/e1/definitions"] = () => [200, { code: {}, problems: bad ? [{ key: "orders-db", field: "core.size", message: "Choose a size." }] : [] }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "VM" }));
    fireEvent.click(screen.getByRole("button", { name: "Review plan" }));
    expect(await screen.findByText("Fix the marked fields first.")).toBeTruthy();
    bad = false;
    fireEvent.click(screen.getByRole("button", { name: "Disk" }));
    await waitFor(() => expect(screen.queryByText("Fix the marked fields first.")).toBeNull(), { timeout: 3000 });
  });
  it("marks the fields that came with the environment, before any save answers", async () => {
    env = environment({ problems: [{ key: "orders-db", field: "core.size", message: "Choose a size." }] });
    routes["PUT /api/infra/environments/e1/definitions"] = () => [500, { detail: { code: "x", message: "Disk full." } }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: /orders-db, / }));
    expect(await screen.findByText("Choose a size.")).toBeTruthy();
  });
  it("does not plan when the save failed", async () => {
    routes["PUT /api/infra/environments/e1/definitions"] = () => [500, { detail: { code: "x", message: "Disk full." } }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "VM" }));
    fireEvent.click(screen.getByRole("button", { name: "Review plan" }));
    expect(await screen.findByText(/nothing safe to plan/)).toBeTruthy();
    expect(sent("POST", "/api/infra/environments/e1/plans")).toHaveLength(0);
  });
  it("offers plan and put back for Oracle like any cloud", async () => {
    env = environment({ definitions: [{ ...def("orders-net", "network"), provider: "oci", adopted_from: "r1" }] });
    routes["GET /api/infra/environments/e1/drift"] = () => [200, { items: [{ key: "orders-net", field: "cidr", written: "10.0.0.0/16", live: "10.1.0.0/16", missing: false }], checked_at: iso() }];
    open("#/infra/build/e1");
    expect(await screen.findByRole("button", { name: "Review plan" })).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Drift 1" }));
    expect(screen.getByRole("button", { name: "Put it back" })).toBeTruthy();
    expect(screen.queryByText(/later step/)).toBeNull();
  });
  it("offers a plan for a new Oracle resource", async () => {
    env = environment({ definitions: [{ ...def("orders-net", "network"), provider: "oci" }] });
    open("#/infra/build/e1");
    expect(await screen.findByRole("button", { name: "Review plan" })).toBeTruthy();
    expect(screen.queryByText(/cannot plan a new Oracle Cloud resource/)).toBeNull();
  });
  it("never sends a failed older list over a newer one", async () => {
    let release!: () => void;
    let puts = 0;
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method !== "PUT") return real(url, init);
      const response = await real(url, init);
      if (++puts !== 1) return response;
      await new Promise<void>(done => { release = done; });
      return { ok: false, status: 500, json: async () => ({}) } as Response;
    }));
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "VM" }));
    await waitFor(() => expect(puts).toBe(1));
    fireEvent.click(screen.getByRole("button", { name: "VM" }));
    fireEvent.click(screen.getByRole("button", { name: "Review plan" }));
    release();
    await waitFor(() => expect(sent("POST", "/api/infra/environments/e1/plans")).toHaveLength(1));
    expect(sent("PUT", "/api/infra/environments/e1/definitions").at(-1)!.body.definitions).toHaveLength(4);
    expect(puts).toBe(2);
  });
  it("removes a selected block with Delete", async () => {
    open("#/infra/build/e1");
    fireEvent.keyDown(await screen.findByRole("button", { name: /orders-db, Database/ }), { key: "Delete" });
    await waitFor(() => expect(sent("PUT", "/api/infra/environments/e1/definitions").at(-1)!.body.definitions.map((d: Definition) => d.key)).toEqual(["orders-net"]), { timeout: 3000 });
  });
  it("writes nothing on open, and brings a deleted block back with Undo", async () => {
    open("#/infra/build/e1");
    const block = await screen.findByRole("button", { name: /orders-db, Database/ });
    expect(sent("PUT", "/api/infra/environments/e1/definitions")).toHaveLength(0);
    fireEvent.keyDown(block, { key: "Delete" });
    fireEvent.click(await screen.findByRole("button", { name: "Undo" }));
    expect(await screen.findByRole("button", { name: /orders-db, Database/ })).toBeTruthy();
  });
  it("reveals a secret and hides it after 30 seconds", async () => {
    routes["POST /api/infra/secrets/s1/reveal"] = () => [200, { value: "hunter2-test" }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: /orders-db, Database/ }));
    vi.useFakeTimers({ shouldAdvanceTime: true });
    fireEvent.click(screen.getByRole("button", { name: "Show password" }));
    expect(await screen.findByText("hunter2-test")).toBeTruthy();
    await act(() => vi.advanceTimersByTimeAsync(31_000));
    expect(screen.queryByText("hunter2-test")).toBeNull();
  });
  it("offers both choices for drift and opens the plan that puts it back", async () => {
    env = environment({ status: "drift" });
    routes["GET /api/infra/environments/e1/drift"] = () => [200, { items: [{ key: "orders-db", field: "core.size", definition: "db.t3.micro", live: "db.t3.large" }], checked_at: iso() }];
    routes["POST /api/infra/environments/e1/drift/orders-db"] = () => [200, { environment: env, plan: current }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Drift 1" }));
    expect(screen.getByText("db.t3.large")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Accept into code" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Put it back" }));
    expect(await screen.findByRole("region", { name: "Plan for orders / prod" })).toBeTruthy();
    expect(sent("POST", "/api/infra/environments/e1/drift/orders-db")[0].body).toEqual({ choice: "revert" });
  });
});

describe("history and drift check", () => {
  const row = (over: Partial<HistoryRow> = {}): HistoryRow => ({
    id: "h1", kind: "drift", actor: "Automatic", started_at: iso(6), finished_at: iso(5), result: "done", added: 0, changed: 1, removed: 0, message: null, ...over,
  });
  it("says what each line did", () => {
    expect(outcome(row())).toEqual(["Drifted: 1 to change", "warn"]);
    expect(outcome(row({ changed: 0 }))).toEqual(["No drift", "ok"]);
    expect(outcome(row({ kind: "decision", changed: 0, message: "Kept the live value of web." }))).toEqual(["Kept the live value of web.", "info"]);
    expect(outcome(row({ result: "failed" }))).toEqual(["Could not check", "bad"]);
    expect(outcome(row({ kind: "apply", added: 2 }))).toEqual(["Applied: 2 added, 1 changed", "ok"]);
    expect(outcome(row({ kind: "apply", changed: 0, removed: 1 }))).toEqual(["Applied: 1 destroyed", "ok"]);
    expect(outcome(row({ kind: "apply", changed: 0, imported: 3 }))).toEqual(["Applied: 3 imported", "ok"]);
    expect(countsText({ added: 0, changed: 0, removed: 2, imported: 1 })).toBe("1 to import, 2 to destroy");
    expect(outcome(row({ kind: "plan", result: "cancelled" }))).toEqual(["Cancelled", "info"]);
    expect(countsText({ added: 0, changed: 0, removed: 0 })).toBe("Nothing to change");
  });
  it("says when nothing ran yet", async () => {
    open("#/infra/build/e1");
    expect(await screen.findByText("Nothing planned or applied yet.")).toBeTruthy();
  });
  it("shows a found drift and opens the check with its hidden output", async () => {
    env = environment({ status: "drift", drift: { status: "drifted", checked_at: iso(5), found_at: iso(5), history_id: "h1", message: null, failures: 0, counts: { added: 0, changed: 1, removed: 0 } } });
    routes["GET /api/infra/environments/e1/history"] = () => [200, { items: [row(), row({ id: "h0", kind: "apply", actor: "local", changed: 0, added: 2 })] }];
    routes["GET /api/infra/history/h1"] = () => [200, { ...row(), changes: [{ key: "logs", action: "update", fields: [{ name: "versioning", before: "Enabled", after: "Suspended" }], note: null }], output: ["~ versioning = ***"] }];
    open("#/infra/build/e1");
    expect(await screen.findByText(/The automatic check found the cloud no longer matches the code/)).toBeTruthy();
    const history = screen.getByRole("region", { name: "History" });
    expect(within(history).getAllByRole("button").map(b => b.textContent)).toEqual([expect.stringContaining("Drift check"), expect.stringContaining("You")]);
    fireEvent.click(screen.getByRole("button", { name: "Open the check" }));
    expect(await within(history).findByText("~ versioning = ***")).toBeTruthy();
    expect(within(history).getByText("versioning: Enabled to Suspended")).toBeTruthy();
    expect(within(history).getAllByRole("button")[0].getAttribute("aria-expanded")).toBe("true");
  });
  it("says it was your check when you ran it", async () => {
    env = environment({ status: "drift", drift: { status: "drifted", actor: "local", checked_at: iso(5), found_at: iso(5), history_id: "h1", message: null, failures: 0, counts: { added: 0, changed: 1, removed: 0 } } });
    open("#/infra/build/e1");
    expect(await screen.findByText(/Your check found the cloud no longer matches the code/)).toBeTruthy();
  });
  it("says when the cloud could not be read", async () => {
    env = environment({ drift: { status: "failed", checked_at: iso(5), history_id: "h1", message: "The login was refused.", failures: 1 } });
    open("#/infra/build/e1");
    expect(await screen.findByText(/The login was refused\./)).toBeTruthy();
  });
  it("says the history goes when the environment is removed", async () => {
    env = environment({ protected: false, removable: true });
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Remove environment" }));
    expect(screen.getByRole("button", { name: "Press again to remove" })).toBeTruthy();
    expect(screen.getByText("Its history goes with it.")).toBeTruthy();
  });
});

describe("cloud settings", () => {
  const settings = { hours: 6, checked_at: iso(30), next_at: new Date(Date.now() + 5.5 * 3_600_000).toISOString(), checking: false, watch: true, watched_at: iso(3), watch_accounts: 2, watch_problems: [] as { account_id: string; message: string }[] };
  const show = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CloudSettings /></QueryClientProvider>);
  it("saves the interval and checks now", async () => {
    routes["GET /api/infra/drift/settings"] = () => [200, settings];
    routes["PUT /api/infra/drift/settings"] = body => [200, { ...settings, hours: body.hours, next_at: body.hours ? settings.next_at : null }];
    routes["POST /api/infra/drift/check"] = () => [202, { ...settings, checking: true }];
    show();
    expect(await screen.findByText(/Last check 30 min ago\. Next check in about 6 hours\./)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("Check"), { target: { value: "0" } });
    expect(await screen.findByText(/Automatic checks are off\./)).toBeTruthy();
    expect(sent("PUT", "/api/infra/drift/settings")[0].body).toEqual({ hours: 0 });
    fireEvent.click(screen.getByRole("button", { name: "Check now" }));
    expect(await screen.findByText("Checking now.", { exact: false })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Check now" }).getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByText("Checking every environment now. Build shows the results.")).toBeTruthy();
  });
  it("watches the activity log, shows what it could not read and turns watching off", async () => {
    routes["GET /api/infra/drift/settings"] = () => [200, { ...settings, watch_problems: [{ account_id: "aws1", message: "Grant cloudtrail:LookupEvents to this AWS login." }] }];
    routes["GET /api/cloud/accounts"] = () => [200, [{ id: "aws1", name: "Shop" }]];
    routes["PUT /api/infra/drift/settings"] = body => [200, { ...settings, watch: body.watch, watched_at: null }];
    show();
    expect(await screen.findByText("Last read 3 min ago")).toBeTruthy();
    expect(screen.getByText("1 of 2 accounts read, 1 could not be read")).toBeTruthy(); // never "all read" with a gap (X69)
    expect((await screen.findByText("Shop")).closest("a")?.getAttribute("href")).toBe("#/settings/cloud-accounts");
    expect(screen.getByText("Grant cloudtrail:LookupEvents to this AWS login.")).toBeTruthy();
    const box = screen.getByRole("switch", { name: "Watch the activity log for changes" }) as HTMLInputElement;
    expect(box.checked).toBe(true);
    fireEvent.click(box);
    await waitFor(() => expect(box.checked).toBe(false));
    expect(sent("PUT", "/api/infra/drift/settings")[0].body).toEqual({ watch: false });
    expect(screen.queryByText(/Last read/)).toBeNull();
    expect(screen.queryByText(/could not be read/)).toBeNull();
  });
  it("moves the watch switch at once and puts it back, with the reason, when the server refuses", async () => {
    routes["GET /api/infra/drift/settings"] = () => [200, settings];
    routes["PUT /api/infra/drift/settings"] = () => [403, { detail: { code: "denied", message: "Only an admin changes this." } }];
    show();
    const box = (await screen.findByRole("switch", { name: "Watch the activity log for changes" })) as HTMLInputElement;
    expect(box.checked).toBe(true);
    fireEvent.click(box);
    expect(box.checked).toBe(false); // before any answer
    expect(await screen.findByText(/The switch went back\. Only an admin changes this\./)).toBeTruthy();
    await waitFor(() => expect(box.checked).toBe(true));
    expect(sent("PUT", "/api/infra/drift/settings")).toHaveLength(1);
  });
  it("drops the checking line once the round is over", async () => {
    routes["GET /api/infra/drift/settings"] = () => [200, { ...settings, checking: true }];
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><CloudSettings /></QueryClientProvider>);
    expect(await screen.findByText("Checking every environment now. Build shows the results.")).toBeTruthy();
    routes["GET /api/infra/drift/settings"] = () => [200, settings];
    await client.invalidateQueries({ queryKey: ["infra", "drift-settings"] });
    await waitFor(() => expect(screen.queryByText("Checking every environment now. Build shows the results.")).toBeNull());
  });
  it("has nothing to check without environments", async () => {
    routes["GET /api/infra/drift/settings"] = () => [200, settings];
    routes["GET /api/infra/environments"] = () => [200, { environments: [], suggested: [] }];
    show();
    expect(await screen.findByText("No environments to check yet. Make one in Build.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Check now" }));
    expect(sent("POST", "/api/infra/drift/check")).toHaveLength(0);
  });
  it("names the next check in minutes when it is close", () => {
    const now = new Date();
    expect(nextText({ ...settings, hours: 1, next_at: new Date(now.getTime() + 20 * 60_000).toISOString() } as never, now)).toBe("Next check in 20 minutes.");
  });
});

describe("plan", () => {
  beforeEach(() => { env = environment({ status: "plan_waiting", plan_id: "p1" }); });
  it("opens the plan named in the address, but never one of another environment", async () => {
    env = environment();
    routes["GET /api/infra/plans/p2/output?after=0"] = () => [200, { lines: [], next: 0 }];
    routes["GET /api/infra/plans/p2"] = () => [200, plan({ id: "p2" })];
    open("#/infra/build/e1?plan=p2");
    expect(await screen.findByRole("button", { name: "Apply 1 change" })).toBeTruthy();
    cleanup();
    routes["GET /api/infra/plans/p2"] = () => [200, plan({ id: "p2", environment_id: "e2" })];
    open("#/infra/build/e1?plan=p2");
    expect(await screen.findByText("This plan belongs to another environment.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Apply/ })).toBeNull();
  });
  it("refuses a delete on a protected environment until its name is typed", async () => {
    routes["POST /api/infra/plans/p1/apply"] = () => { current = plan({ status: "waiting", apply_at: new Date(Date.now() + 600_000).toISOString() }); return [200, current]; };
    open("#/infra/build/e1");
    const apply = await screen.findByRole("button", { name: "Apply 1 change" }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
    expect(screen.getByText(/final snapshot/)).toBeTruthy();
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "pro" } });
    expect(apply.disabled).toBe(true);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "prod" } });
    fireEvent.click(apply);
    const waiting = await screen.findByRole("group", { name: "Waiting to delete" });
    expect(within(waiting).getByText(/^(09:5\d|10:00)$/)).toBeTruthy();
    expect(sent("POST", "/api/infra/plans/p1/apply")[0].body).toEqual({ confirm_name: "prod" });
    // A plan to confirm must not be dropped by a save the user did not make.
    expect(sent("PUT", "/api/infra/environments/e1/definitions")).toHaveLength(0);
  });
  it("goes back to the canvas and stays there", async () => {
    open("#/infra/build/e1");
    await screen.findByRole("button", { name: "Apply 1 change" });
    fireEvent.click(screen.getByRole("button", { name: "Back to canvas" }));
    expect(await screen.findByRole("button", { name: "Review plan" })).toBeTruthy();
    await waitFor(() => expect(screen.getByRole("button", { name: "Last plan" })).toBeTruthy());
    expect(screen.queryByRole("button", { name: "Apply 1 change" })).toBeNull();
  });
  it("keeps a live value on an adoption and follows the new plan", async () => {
    current = plan({ adopt: true, changes: [{ key: "orders-db", action: "update", fields: [{ name: "multi_az", before: true, after: false }], note: null }] });
    routes["POST /api/infra/environments/e1/drift/orders-db"] = () => [200, { environment: env, plan: { ...current, id: "p2" } }];
    routes["GET /api/infra/plans/p2"] = () => [200, plan({ id: "p2", status: "applied", changes: [] })];
    routes["GET /api/infra/plans/p2/output?after=0"] = () => [200, { lines: [], next: 0 }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Accept into code" }));
    expect(await screen.findByText("Applied.")).toBeTruthy();
    expect(sent("POST", "/api/infra/environments/e1/plans")).toHaveLength(0);
  });
  it("cancels a waiting delete", async () => {
    current = plan({ status: "waiting", apply_at: new Date(Date.now() + 600_000).toISOString() });
    routes["POST /api/infra/plans/p1/cancel"] = () => { current = plan({ status: "cancelled" }); return [200, current]; };
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Cancel the delete" }));
    expect(await screen.findByText("Cancelled.")).toBeTruthy();
  });
  it("asks for a reason when compliance mode wants one, then applies with it", async () => {
    env = environment({ status: "plan_waiting", plan_id: "p1", protected: false });
    routes["POST /api/infra/plans/p1/apply"] = () => [422, { detail: { code: "reason_required", message: "Compliance mode is on: give a short reason for this." } }];
    open("#/infra/build/e1");
    const apply = await screen.findByRole("button", { name: "Apply 1 change" }) as HTMLButtonElement;
    fireEvent.click(apply);
    const field = await screen.findByLabelText(/^Reason/);
    expect(apply.disabled).toBe(true);
    routes["POST /api/infra/plans/p1/apply"] = () => { current = { ...current, status: "applied" }; return [200, current]; };
    fireEvent.change(field, { target: { value: "ticket 42" } });
    fireEvent.click(apply);
    expect(await screen.findByText("Applied.")).toBeTruthy();
    expect(sent("POST", "/api/infra/plans/p1/apply")[1].body).toEqual({ reason: "ticket 42" });
  });
  it("says why a second apply is refused", async () => {
    env = environment({ status: "plan_waiting", plan_id: "p1", protected: false });
    routes["POST /api/infra/plans/p1/apply"] = () => [409, { detail: { code: "running", message: "A run is already going in this environment." } }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Apply 1 change" }));
    expect(await screen.findByText("A run is already going in this environment.")).toBeTruthy();
  });
  it("names the resource that failed", async () => {
    current = plan({ status: "failed", error: { code: "quota", message: "The account's limit is reached.", key: "orders-db" } });
    open("#/infra/build/e1");
    expect(await screen.findByText("orders-db failed.", { exact: false })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Plan again" })).toBeTruthy();
  });
  const approval = (over = {}) => ({ requested_by: "Ana", requested_at: iso(5), expires_at: new Date(Date.now() + 3_000_000).toISOString(), decision: null, decided_by: null, reason: null, mine: false, can_decide: true, break_glass: false, ...over });
  it("asks for approval on a production plan and waits for a second person", async () => {
    env = environment({ protected: false, status: "plan_waiting", plan_id: "p1" });
    current = plan({ asks_approval: true });
    routes["POST /api/infra/plans/p1/apply"] = () => { current = plan({ status: "approval", approval: approval({ mine: true, can_decide: false }) }); return [200, current]; };
    open("#/infra/build/e1");
    expect(await screen.findByText("Production change: a second person with Operator here must approve it.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Ask for approval" }));
    expect(await screen.findByText("Waiting for a second person.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Cancel" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Approve" })).toBeNull();
  });
  it("lets a second person approve, or reject with a reason", async () => {
    current = plan({ status: "approval", approval: approval({ requester_reason: "Price change for the sale" }) });
    routes["POST /api/infra/plans/p1/approve"] = () => { current = plan({ status: "applying", approval: approval({ decision: "approved", decided_by: "Sam", reason: "Checked" }) }); return [200, current]; };
    routes["POST /api/infra/plans/p1/reject"] = () => { current = plan({ status: "cancelled", approval: approval({ decision: "rejected", decided_by: "Sam", reason: "Not in the freeze" }) }); return [200, current]; };
    open("#/infra/build/e1");
    expect(await screen.findByText(/Ana asked/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
    expect(screen.getByText("Their reason: Price change for the sale")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Reject" }));
    const reject = screen.getByRole("button", { name: "Reject" }) as HTMLButtonElement;
    expect(reject.disabled).toBe(true);
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Not in the freeze" } });
    fireEvent.click(reject);
    expect(await screen.findByText("Rejected by Sam: Not in the freeze")).toBeTruthy();
    expect(sent("POST", "/api/infra/plans/p1/reject")[0].body).toEqual({ reason: "Not in the freeze" });
    cleanup();
    current = plan({ status: "approval", approval: approval() });
    open("#/infra/build/e1");
    fireEvent.change(await screen.findByRole("textbox"), { target: { value: "Checked" } });
    fireEvent.click(screen.getByRole("button", { name: "Approve" }));
    expect(await screen.findByText("Approved by Sam: Checked")).toBeTruthy();
    expect(sent("POST", "/api/infra/plans/p1/approve")[0].body).toEqual({ reason: "Checked" });
  });
  it("shows the approver the price, the public warning and what is destroyed", async () => {
    env = environment({ plan_id: "p1", status: "approval", definitions: [{ key: "files", type: "bucket", provider: "aws", account_id: "a1", region: "eu-west-1", core: { public: true }, extras: {}, links: [], adopted_from: null }] });
    current = plan({ status: "approval", approval: approval(), changes: [
      { key: "files", action: "create", note: null, fields: [] }, { key: "old-vm", action: "delete", note: null, fields: [] },
    ] });
    routes["GET /api/infra/plans/p1/cost"] = () => [200, { cost: { monthly_usd: 3, unpriced: 0, reason: null, link: null, usage_based: false, listed_at: null, lines: [] } }];
    open("#/infra/build/e1");
    expect(await screen.findByText(/Monthly change: \+\$3\.00/)).toBeTruthy();
    expect(screen.getByText("Public:").parentElement!.textContent).toContain("files");
    expect(screen.getByText("Destroy for good:").parentElement!.textContent).toContain("old-vm");
  });
  it("says a break-glass approval, and a request that ended because the requester lost access", async () => {
    current = plan({ status: "applying", approval: approval({ decision: "approved", decided_by: "Sam", break_glass: true }) });
    open("#/infra/build/e1");
    expect(await screen.findByText("Approved by Sam signed in as the local administrator")).toBeTruthy();
    cleanup();
    current = plan({ status: "cancelled", approval: approval({ decision: "no_access", decided_by: "Sam" }) });
    open("#/infra/build/e1");
    expect(await screen.findByText("Not applied: the requester no longer has access")).toBeTruthy();
  });
  it("counts a day long approval window in hours", async () => {
    current = plan({ status: "approval", approval: approval({ expires_at: new Date(Date.now() + 86_000_000).toISOString() }) });
    open("#/infra/build/e1");
    expect(await screen.findByText(/^23:\d\d:\d\d$/)).toBeTruthy();
  });
  it("labels an environment that waits for approval", () => {
    render(<StatusBadge status="approval" />);
    expect(screen.getByText("Waiting for approval")).toBeTruthy();
  });
});

describe("final snapshots", () => {
  const snap = (over: Partial<Snapshot> = {}): Snapshot => ({
    id: "s1", name: "orders-db-final", source: "orders-db", kind: "database", type: "rds", provider: "aws",
    status: "waiting", reason: null, taken_at: iso(1440), remove_after: new Date(Date.now() + 6 * 86_400_000).toISOString(), removed_at: null, ...over,
  });
  it("is hidden while there are none", async () => {
    open("#/infra/build/e1");
    await screen.findByRole("region", { name: "Environment" });
    expect(screen.queryByRole("region", { name: "Final snapshots" })).toBeNull();
  });
  it("lists each state, counts open ones on the card, and keeps one", async () => {
    env = environment({ snapshots: [
      snap(),
      snap({ id: "s2", name: "snap-0abc", source: "orders-disk", kind: "disk", type: "ebs", status: "failed", reason: "Could not remove it, trying again: denied." }),
      snap({ id: "s3", name: "Final backup", type: "cloud_sql", provider: "gcp" }),
      snap({ id: "s4", status: "removed", removed_at: iso(5) }),
    ] });
    routes["POST /api/infra/snapshots/s1/keep"] = () => {
      env = { ...env, snapshots: env.snapshots.map(s => (s.id === "s1" ? { ...s, status: "kept", reason: "Kept, remove it in your cloud console." } : s)) };
      return [200, env.snapshots[0]];
    };
    const view = open("#/infra/build");
    expect(await screen.findByText("3 final snapshots")).toBeTruthy();
    view.unmount();
    open("#/infra/build/e1");
    const table = within(await screen.findByRole("region", { name: "Final snapshots" }));
    const row = (name: string | RegExp) => within(table.getAllByRole("row").find(r => within(r).queryByText(name))!);
    expect(row("Database orders-db").queryByText("Kept 7 days")).toBeTruthy();
    expect(row("Disk orders-disk").getByText("Could not remove")).toBeTruthy();
    expect(row("Disk orders-disk").getByText(/denied/)).toBeTruthy();
    expect(row("Final backup").getByText("Kept 7 days by Google Cloud")).toBeTruthy();
    expect(row("Final backup").queryByRole("button", { name: "Keep" })).toBeNull();
    expect(table.getByText("Removed")).toBeTruthy();
    fireEvent.click(table.getAllByRole("button", { name: "Keep" })[0]);
    fireEvent.click(table.getByRole("button", { name: /Press again to keep\. It costs money/ }));
    expect(await table.findByText("Kept by you")).toBeTruthy();
    expect(table.getByText("Kept, remove it in your cloud console.")).toBeTruthy();
    expect(sent("POST", "/api/infra/snapshots/s1/keep")).toHaveLength(1);
  });
  it("says why a keep was refused", async () => {
    env = environment({ snapshots: [snap()] });
    routes["POST /api/infra/snapshots/s1/keep"] = () => [409, { detail: { code: "snapshot_gone", message: "This snapshot is already being removed." } }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Keep" }));
    fireEvent.click(screen.getByRole("button", { name: /Press again to keep/ }));
    expect((await screen.findByRole("alert")).textContent).toContain("already being removed");
  });
});

describe("an environment written from the cloud", () => {
  const written = (over: Partial<Environment> = {}) => environment({
    definitions: [], status: "in_code", last_apply_at: null, from_cloud: true, resource_count: 2, needs_you: 1, removable: true, protected: false,
    code: { "main.tf": 'resource "aws_s3_bucket" "logs" {}' },
    resources: [
      { id: "r1", name: "logs", type: "S3 bucket", address: "aws_s3_bucket.logs", status: "in_code", exception_reason: null },
      { id: "r2", name: "db", type: "Database", address: "aws_db_instance.db", status: "exceptions", exception_reason: "password" },
    ], ...over,
  });

  it("is read only, shows the code and can be checked against the cloud", async () => {
    env = written();
    current = plan({ changes: [] });
    open("#/infra/build/e1");
    expect(await screen.findByText(/code was written from the cloud/)).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Add a resource" })).toBeNull();
    expect(screen.getByRole("region", { name: "Generated OpenTofu code" }).textContent).toContain("aws_s3_bucket");
    expect(screen.getByText("Exception: password")).toBeTruthy();
    expect(screen.getByRole("link", { name: "1 resource needs you" }).getAttribute("href")).toBe("#/infra/code");
    fireEvent.click(screen.getByRole("button", { name: "Check against the cloud" }));
    expect(await screen.findByText(/2 resources checked, no changes\./)).toBeTruthy();
    expect(screen.getByText(/values the cloud sets by itself/)).toBeTruthy();
    expect(sent("PUT", "/api/infra/environments/e1/definitions")).toHaveLength(0);
  });

  it("says why it cannot be checked without its login", async () => {
    env = written({ account_ids: ["gone"] });
    open("#/infra/build/e1");
    expect(await screen.findByText(/cannot be checked against the cloud/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Check against the cloud" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("says that removing keeps every resource", async () => {
    env = written();
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Remove environment" }));
    expect(screen.getByRole("button", { name: "Press again to remove" })).toBeTruthy();
    expect(screen.getByText(/Every resource stays in the cloud\./)).toBeTruthy();
  });

  it("says it is out of date when resources are gone, on the card and on the plan", async () => {
    env = written({ gone: 2, plan_id: "p1" });
    current = plan({ changes: [] });
    open("#/infra/build");
    expect(await screen.findByRole("link", { name: /2 resources no longer exist/ })).toBeTruthy();
    cleanup();
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Last plan" }));
    expect(await screen.findByText(/Out of date: 2 resources of this environment/)).toBeTruthy();
    expect(screen.queryByText(/Live matches|no changes\./)).toBeNull();
  });
});

describe("what the screens say", () => {
  it("explains an empty environment that came from Split", async () => {
    env = environment({ definitions: [], status: "new", last_apply_at: null });
    routes["GET /api/infra/split"] = () => [200, { states: [{ id: "s1", environment_id: "e1", count: 4 }] }];
    open("#/infra/build/e1");
    expect(await screen.findByText(/4 resources came from Split/)).toBeTruthy();
    expect(screen.queryByText("Add a resource to plan.")).toBeNull();
  });

  it("says why an empty new environment cannot be planned, and offers to remove it", async () => {
    env = environment({ definitions: [], status: "failed", last_apply_at: null, removable: true });
    open("#/infra/build/e1");
    expect(await screen.findByText("Add a resource to plan.")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Remove environment" })).toBeTruthy();
  });

  it("says what drift was checked against, and what it does not check", async () => {
    env = environment({ definitions: [def("logs", "bucket")] });
    open("#/infra/build/e1");
    expect(await screen.findByText(/Checked against the last scan, .*only checked by Review plan\./)).toBeTruthy();
  });

  it("locks the editor during an apply", async () => {
    env = environment({ status: "applying" });
    open("#/infra/build/e1");
    expect(await screen.findByText(/It cannot be cancelled/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "VM" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Review plan" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("says a block is to be destroyed until it is, and focuses Applied", async () => {
    env = environment({ protected: false, plan_id: "p1", status: "plan_waiting" });
    current = plan({ changes: [{ key: "orders-db", action: "delete", fields: [{ name: "size", before: "db.t3.micro", after: null }], note: null }] });
    routes["POST /api/infra/plans/p1/apply"] = () => { current = { ...current, status: "applied" }; return [200, current]; };
    open("#/infra/build/e1");
    expect(await screen.findByRole("group", { name: /orders-db.*to be destroyed/ })).toBeTruthy();
    expect(screen.getByText("size: db.t3.micro to nothing").closest("details")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Apply 1 change" }));
    const applied = await screen.findByText("Applied.");
    await waitFor(() => expect(document.activeElement).toBe(applied.closest("p")));
  });

  it("offers the account's regions and marks an environment whose login is removed", async () => {
    env = environment({ account_ids: ["gone"] });
    routes["GET /api/infra/coverage"] = () => [200, { accounts: [{ id: "a1", regions: [{ region: "eu-west-1", enabled: true }, { region: "global", enabled: true }] }] }];
    open("#/infra/build");
    expect((await screen.findByRole("link", { name: /prod/ })).textContent).toContain("login removed");
    fireEvent.click(screen.getByRole("button", { name: "New environment" }));
    expect(await screen.findByRole("option", { name: "eu-west-1" })).toBeTruthy();
    expect(screen.queryByRole("option", { name: "global" })).toBeNull();
    expect(screen.getByText("Lowercase letters, numbers and hyphens.")).toBeTruthy();
    // The label names the field; the hint only describes it.
    const service = screen.getByRole("combobox", { name: "Service" });
    expect(service.getAttribute("aria-describedby")).toBe("okx-key-hint");
    expect(service.getAttribute("title")).toBeNull();
  });
  it("marks a destroying plan's confirm and says destroy for good apart from destroy and make again", async () => {
    env = environment({ plan_id: "p1", status: "plan_waiting" });
    current = plan({ changes: [
      { key: "old-vm", action: "delete", note: null, fields: [] },
      { key: "web", action: "replace", note: null, fields: [] },
    ] });
    open("#/infra/build/e1");
    expect((await screen.findByText("Destroy for good:")).parentElement!.textContent).toContain("old-vm");
    expect(screen.getByText("Destroy and make again:").parentElement!.textContent).toContain("web");
  });
  it("turns Apply red when a plan destroys something and no approval is asked", async () => {
    env = environment({ plan_id: "p1", status: "plan_waiting" });
    current = plan({ asks_approval: false, changes: [{ key: "old-vm", action: "delete", note: null, fields: [] }] });
    open("#/infra/build/e1");
    expect((await screen.findByRole("button", { name: "Apply 1 change" })).className).toMatch(/applyBad/);
  });
});

describe("the review fixes of the build screens", () => {
  const row = (over: Partial<HistoryRow> = {}): HistoryRow => ({
    id: "h1", kind: "drift", actor: "local", started_at: iso(6), finished_at: iso(5), result: "done", added: 0, changed: 1, removed: 0, message: null, ...over,
  });
  const check = (over: Partial<NonNullable<Environment["drift"]>> = {}) => ({ status: "in_sync" as const, actor: "local", checked_at: iso(2), history_id: "h1", message: null, failures: 0, ...over });

  it("folds tag copies under More values, whatever resource they belong to", async () => {
    env = environment({ plan_id: "p1", status: "plan_waiting" });
    current = plan({ changes: [{ key: "orders-db", action: "update", note: null, fields: [{ name: "aws_db_instance.orders.tags_all.Name", before: "a", after: "b" }, { name: "size", before: "s", after: "m" }] }] });
    open("#/infra/build/e1");
    expect((await screen.findByText("aws_db_instance.orders.tags_all.Name: a to b")).closest("details")).toBeTruthy();
    expect(screen.getByText("size: s to m").closest("details")!.querySelector("summary")!.textContent).toBe("Changes size");
  });
  it("shows what an update takes away without opening anything", async () => {
    env = environment({ plan_id: "p1", status: "plan_waiting" });
    current = plan({ changes: [{ key: "orders-db", action: "update", note: null, fields: [{ name: "ingress.cidr", before: "10.9.0.0/16", after: null }] }] });
    open("#/infra/build/e1");
    expect((await screen.findByText("ingress.cidr: 10.9.0.0/16 to nothing")).closest("details")).toBeNull();
  });
  it("names the type of a block that is already gone from the definitions", async () => {
    env = environment({ plan_id: "p1", status: "plan_waiting" });
    current = plan({ changes: [{ key: "old-logs", action: "delete", type: "aws_s3_bucket", fields: [], note: null }] });
    open("#/infra/build/e1");
    expect((await screen.findByText("old-logs", { selector: "b" })).parentElement!.textContent).toContain("Bucket");
  });
  it("shows values in a history line, with short names and the noise folded", async () => {
    routes["GET /api/infra/environments/e1/history"] = () => [200, { items: [row()] }];
    routes["GET /api/infra/history/h1"] = () => [200, { ...row(), output: [], changes: [{ key: "logs", action: "update", note: null, fields: [{ name: "aws_s3_bucket.logs.tags.Name", before: "a", after: "b" }, { name: "tags_all.Name", before: "a", after: "b" }] }] }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: /Drift check/ }));
    expect((await screen.findByText("tags.Name: a to b")).closest("details")).toBeNull();
    expect(screen.getByText("tags_all.Name: a to b").closest("details")).toBeTruthy();
  });
  it("says a plan is being made and lets it be cancelled", async () => {
    env = environment({ status: "planning", plan_id: "p1" });
    current = plan({ status: "planning", changes: [] });
    routes["POST /api/infra/plans/p1/cancel"] = () => { current = { ...current, status: "cancelled" }; return [200, current]; };
    open("#/infra/build/e1");
    expect(await screen.findByText("Planning")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Cancel the plan" }));
    await waitFor(() => expect(sent("POST", "/api/infra/plans/p1/cancel")).toHaveLength(1));
    expect(await screen.findByText("No output: it ended before OpenTofu ran.")).toBeTruthy();
    await waitFor(() => expect(document.activeElement?.tagName).toBe("P"));
  });
  it("labels a delete that is waiting, on the card and the page", async () => {
    env = environment({ status: "waiting_delete", plan_id: "p1" });
    current = plan({ status: "waiting", apply_at: iso(-10) });
    open("#/infra/build");
    expect(await screen.findByRole("link", { name: /Delete pending, open to cancel/ })).toBeTruthy();
    cleanup();
    open("#/infra/build/e1");
    expect(await screen.findByRole("group", { name: "Waiting to delete" })).toBeTruthy();
  });
  it("shows only the tag that differs", async () => {
    env = environment({ status: "drift" });
    routes["GET /api/infra/environments/e1/drift"] = () => [200, { checked_at: iso(), items: [{ key: "orders-net", field: "extras.tags", definition: { Name: "auth", team: "a" }, live: { Name: "auth-renamed", team: "a" } }] }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Drift 1" }));
    const group = screen.getByRole("group", { name: "Drift of orders-net" });
    expect(within(group).getAllByRole("row")).toHaveLength(2);
    expect(within(group).getAllByRole("cell").map(c => c.textContent)).toEqual(["tags Name", "auth", "auth-renamed"]);
  });
  it("shows only the firewall rule that differs, in words", async () => {
    env = environment({ status: "drift" });
    const ssh = { direction: "in", protocol: "tcp", ports: "22", peer: "0.0.0.0/0", action: "allow" };
    routes["GET /api/infra/environments/e1/drift"] = () => [200, { checked_at: iso(), items: [{ key: "orders-fw", field: "rules", definition: [ssh], live: [ssh, { ...ssh, ports: "443" }] }] }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Drift 1" }));
    const group = screen.getByRole("group", { name: "Drift of orders-fw" });
    expect(within(group).getAllByRole("cell").map(c => c.textContent)).toEqual(["rules", "nothing", "in tcp 443 0.0.0.0/0 allow"]);
  });
  it("marks a block that is missing in the cloud and offers only to put it back", async () => {
    env = environment({ status: "drift" });
    routes["GET /api/infra/environments/e1/drift"] = () => [200, { checked_at: iso(), items: [{ key: "orders-net", field: "core.cidr", definition: "10.0.0.0/16", live: null, missing: true }] }];
    open("#/infra/build/e1");
    expect(await screen.findByRole("button", { name: /orders-net.*Missing in the cloud/ })).toBeTruthy();
    expect(screen.getByText("Drifted")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Drift 1" }));
    expect(screen.getByRole("button", { name: "Put it back" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Accept into code" })).toBeNull();
  });
  it("drops the drift banner once the live change is kept", async () => {
    env = environment({ status: "drift", drift: check({ status: "drifted", found_at: iso(2), counts: { added: 0, changed: 1, removed: 0 } }) });
    let items = [{ key: "orders-net", field: "core.cidr", definition: "10.0.0.0/16", live: "10.1.0.0/16" }];
    routes["GET /api/infra/environments/e1/drift"] = () => [200, { checked_at: iso(), items }];
    routes["POST /api/infra/environments/e1/drift/orders-net"] = () => { items = []; env = environment({ drift: null }); return [200, { environment: env }]; };
    routes["POST /api/infra/environments/e1/drift"] = routes["POST /api/infra/environments/e1/drift/orders-net"];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Drift 1" }));
    expect(screen.getByText(/found the cloud no longer matches/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Accept into code" }));
    await waitFor(() => expect(screen.queryByText(/found the cloud no longer matches/)).toBeNull());
    expect(screen.getByText("In sync")).toBeTruthy();
  });
  it("says whose check matched, and not at all when a newer scan disagrees", async () => {
    env = environment({ drift: check() });
    open("#/infra/build/e1");
    expect(await screen.findByText(/Your check .*: the cloud matches the code/)).toBeTruthy();
    cleanup();
    routes["GET /api/infra/environments/e1/drift"] = () => [200, { checked_at: iso(), items: [{ key: "orders-net", field: "core.cidr", definition: "a", live: "b" }] }];
    open("#/infra/build/e1");
    expect(await screen.findByRole("button", { name: "Drift 1" })).toBeTruthy();
    expect(screen.queryByText(/the cloud matches the code/)).toBeNull();
  });
  it("does not call it in sync when the cloud could not be read", async () => {
    env = environment({ drift: check({ status: "failed", message: "No answer." }) });
    open("#/infra/build");
    expect(await screen.findByRole("link", { name: /prod.*Applied .*Could not check/s })).toBeTruthy();
    expect(screen.queryByText(/In sync/)).toBeNull();
    cleanup();
    open("#/infra/build/e1");
    expect(await screen.findByText("Applied")).toBeTruthy();
    expect(screen.queryByText("In sync")).toBeNull();
  });
  it("offers to stop managing an adopted environment and disarms on Escape", async () => {
    env = environment({ protected: false, stop_managing: true });
    routes["DELETE /api/infra/environments/e1"] = () => [200, {}];
    open("#/infra/build/e1");
    const button = await screen.findByRole("button", { name: "Stop managing" });
    fireEvent.click(button);
    expect(screen.getByText(/Every cloud resource stays untouched\./)).toBeTruthy();
    fireEvent.keyDown(button, { key: "Escape" });
    expect(screen.queryByText(/stays untouched/)).toBeNull();
    fireEvent.click(button);
    fireEvent.click(screen.getByRole("button", { name: "Press again to stop managing" }));
    await waitFor(() => expect(sent("DELETE", "/api/infra/environments/e1")).toHaveLength(1));
  });
  it("gives examples and a value list for the free text boxes", async () => {
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: /^orders-db,/ }));
    const size = screen.getByRole("combobox", { name: "Size" }) as HTMLInputElement;
    expect(size.placeholder).toBe("db.t3.micro");
    expect(document.getElementById(size.getAttribute("list")!)!.querySelectorAll("option").length).toBeGreaterThan(1);
    expect(screen.getByText("The instance class.")).toBeTruthy();
  });
  it("sends you to add a login instead of offering a new environment", async () => {
    grantsFixture.current = [...admin(), { app: "omnikrux", role: "admin", scope: null }];
    routes["GET /api/infra/overview"] = () => [200, { ...overview, accounts: [] }];
    open("#/infra/build");
    expect((await screen.findByRole("link", { name: "Add a cloud account in Settings" })).getAttribute("href")).toBe("#/settings/cloud-accounts");
    expect(screen.queryByRole("button", { name: "New environment" })).toBeNull();
    expect(screen.getByRole("link", { name: /prod/ })).toBeTruthy();
  });
  it("copies the code file on show", async () => {
    const writeText = vi.fn(async () => undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Copy this file" }));
    expect(writeText).toHaveBeenCalledWith('resource "x" {}\n# 2');
  });
  it("keeps the focus in the diagram after Delete", async () => {
    open("#/infra/build/e1");
    const block = await screen.findByRole("button", { name: /^orders-db,/ });
    block.focus();
    fireEvent.keyDown(block, { key: "Delete" });
    await waitFor(() => expect(screen.getByRole("region", { name: "Diagram" }).contains(document.activeElement)).toBe(true));
  });
  it("moves the focus to the plan and back to the button that opened it", async () => {
    env = environment({ plan_id: "p1" });
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Last plan" }));
    await waitFor(() => expect(document.activeElement?.textContent).toBe("Plan for orders / prod"));
    fireEvent.click(await screen.findByRole("button", { name: /^Back to/ }));
    await waitFor(() => expect(document.activeElement?.textContent).toBe("Last plan"));
  });
  it("keeps Tab inside a side panel and closes it with Escape from anywhere", async () => {
    open("#/infra/build");
    fireEvent.click(await screen.findByRole("button", { name: "New environment" }));
    const panel = screen.getByRole("dialog", { name: "New environment" });
    screen.getByRole("button", { name: "Create environment" }).focus();
    fireEvent.keyDown(document.activeElement!, { key: "Tab" });
    expect(panel.contains(document.activeElement)).toBe(true);
    expect(document.activeElement?.textContent).toBe("Close");
    fireEvent.keyDown(document.body, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("scrolls the opened check to the top once it is there", async () => {
    const scroll = vi.fn();
    Element.prototype.scrollIntoView = scroll;
    env = environment({ status: "drift", drift: check({ status: "drifted", found_at: iso(2), counts: { added: 0, changed: 1, removed: 0 } }) });
    routes["GET /api/infra/environments/e1/history"] = () => [200, { items: [row()] }];
    routes["GET /api/infra/history/h1"] = () => [200, { ...row(), changes: [], output: [] }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Open the check" }));
    await waitFor(() => expect(scroll).toHaveBeenCalledWith({ block: "start" }));
    delete (Element.prototype as Partial<Element>).scrollIntoView;
  });
  it("names the blocks and fields that need attention, and selects one", async () => {
    env = environment({ problems: [{ key: "orders-net", field: "core.cidr", message: "This is needed." }, { key: "orders-db", field: "core.size", message: "This is needed." }] });
    routes["PUT /api/infra/environments/e1/definitions"] = () => [200, { code: {}, problems: env.problems }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "orders-db: Size" }));
    expect((screen.getByRole("combobox", { name: "Size" }) as HTMLInputElement).value).toBe("db.t3.micro");
  });
  it("draws line labels over the blocks", async () => {
    env = environment({ definitions: [def("net", "network"), def("web", "vm", {}, [{ to: "net", kind: "network" }]), def("data", "disk", {}, [{ to: "web", kind: "attach" }])] });
    open("#/infra/build/e1");
    const svg = await screen.findByRole("group", { name: "Diagram of the environment" });
    const all = [...svg.querySelectorAll("*")];
    const lastBlock = Math.max(...[...svg.querySelectorAll("[data-key]")].map(n => all.indexOf(n)));
    expect(all.indexOf(svg.querySelector("text[text-anchor]")!)).toBeGreaterThan(lastBlock);
  });
  it("says singular types in the written table", async () => {
    env = environment({ from_cloud: true, definitions: [], resources: [{ id: "r1", name: "logs", type: "S3 buckets", address: "aws_s3_bucket.logs", status: "in_code" } as never] });
    open("#/infra/build/e1");
    expect(await screen.findByRole("cell", { name: "S3 bucket" })).toBeTruthy();
  });
});

describe("Graph", () => {
  const url = "GET /api/infra/environments/e1/graph?fold=auto";
  const show = async () => {
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Graph" }));
  };

  it("draws the state, highlights a clicked node, links its drift and opens the Inspector", async () => {
    routes[url] = () => [200, {
      nodes: [node("aws_vpc.main", "outside", { external: true }), node("aws_instance.web", "running", { resource_id: "r1", drift: 2 }), node("aws_s3_bucket.logs", "blocks")],
      edges: [{ from: "aws_instance.web", to: "aws_vpc.main" }], folded: false, notes: [],
    }];
    await show();
    const web = await screen.findByRole("button", { name: /^web, .*2 changes to decide/ });
    fireEvent.keyDown(web, { key: "Enter" });
    expect(web.getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: /^logs,/ }).hasAttribute("data-faint")).toBe(true);
    expect(screen.getByRole("link", { name: "Review the drift" }).getAttribute("href")).toBe("#/infra/drift?environment=e1");
    await waitFor(() => expect(calls.some(c => c.url === "/api/infra/resources/r1")).toBe(true));
    expect(location.hash).toBe("#/infra/build/e1");
    fireEvent.keyDown(web, { key: "Escape" });
    expect(web.getAttribute("aria-pressed")).toBe("false");
  });

  it("keeps the arrows between two boxes of the first column inside the drawing", async () => {
    routes[url] = () => [200, { nodes: [node("aws_vpc.a", "network"), node("aws_vpc.b", "network")], edges: [{ from: "aws_vpc.a", to: "aws_vpc.b" }], folded: false, notes: [] }];
    await show();
    await screen.findByRole("button", { name: /^a,/ });
    const d = document.querySelector("svg path[marker-end]")!.getAttribute("d")!;
    const xs = [...d.matchAll(/(-?[\d.]+),/g)].map(m => Number(m[1]));
    expect(Math.min(...xs)).toBeGreaterThanOrEqual(0);
  });

  it("unfolds a folded state, and says so when there is no state", async () => {
    routes[url] = () => [200, { nodes: [node("aws_instance.*", "running", { count: 301 })], edges: [], folded: true, notes: [] }];
    routes["GET /api/infra/environments/e1/graph?fold=off"] = () => [409, { detail: { code: "no_state", message: "None." } }];
    await show();
    fireEvent.click(await screen.findByRole("checkbox", { name: "Fold same types" }));
    expect(await screen.findByText(/This environment has no state yet/)).toBeTruthy();
  });
});

describe("copy and rebuild", () => {
  const preview = { fields: [{ key: "web", type: "vm", path: "size", label: "Size", value: null, from: "t3.medium", options: ["Standard_B2s"] }, { key: "web", type: "vm", path: "image", label: "Image", value: null, from: null, options: [] }], not_carried: [{ key: "db", what: "native settings", reason: "They are named differently on another cloud." }], unresolved: ["web: Size"], moving: true };

  it("lists what is not carried over and keeps the copy shut until every size is picked", async () => {
    routes["POST /api/infra/environments/e1/copy/preview"] = () => [200, preview];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Copy" }));
    const dialog = await screen.findByRole("dialog", { name: /Copy orders/ });
    fireEvent.change(within(dialog).getByLabelText("New name"), { target: { value: "staging" } });
    fireEvent.change(within(dialog).getByLabelText("Region"), { target: { value: "eu-west-2" } });
    expect(await within(dialog).findByText("No equivalent size, pick one")).toBeTruthy();
    expect(within(dialog).getByLabelText("web image").tagName).toBe("INPUT");
    expect(within(dialog).getByRole("region", { name: "Not carried over" })).toBeTruthy();
    expect((within(dialog).getByRole("button", { name: "Copy and review plan" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("shows the refusal of a taken name in words", async () => {
    routes["POST /api/infra/environments/e1/copy/preview"] = () => [409, { detail: { code: "name_taken", message: "An environment named staging already exists." } }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Copy" }));
    const dialog = await screen.findByRole("dialog", { name: /Copy orders/ });
    fireEvent.change(within(dialog).getByLabelText("New name"), { target: { value: "staging" } });
    fireEvent.change(within(dialog).getByLabelText("Region"), { target: { value: "eu-west-2" } });
    expect(await within(dialog).findByText("An environment named staging already exists.")).toBeTruthy();
  });

  it("offers Rebuild and Remove the state when everything is gone", async () => {
    env = environment({ vanished: ["orders-net", "orders-db"], all_vanished: true, removable: true });
    routes["POST /api/infra/environments/e1/rebuild"] = () => [201, { environment: env, plan: plan({ changes: [] }) }];
    open("#/infra/build/e1");
    expect(await screen.findByText(/Everything it made is gone from the cloud/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Remove the state" }));
    expect(screen.getByRole("button", { name: "Press again to remove the state" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Rebuild" }));
    fireEvent.click(await screen.findByRole("button", { name: "Rebuild and review plan" }));
    await waitFor(() => expect(sent("POST", "/api/infra/environments/e1/rebuild")).toHaveLength(1));
  });
});

describe("templates", () => {
  const starters = ["web-service", "postgres"].flatMap(s => ["aws", "azure"].map(c => ({ id: `${s}/${c}`, starter: s, cloud: c, name: s === "postgres" ? "Postgres with backups" : "Web service", description: "A starter.", params: [], prefix: false })));
  const listed = (templates: unknown[] = []) => { routes["GET /api/infra/templates"] = () => [200, { templates, starters }]; };

  it("shows the starters and one line on how to save a template when none is saved", async () => {
    listed();
    open("#/infra/build/templates");
    expect(await screen.findByText(/No templates saved yet/)).toBeTruthy();
    expect(screen.getByText(/choose Save as template/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Use Postgres with backups on Azure, no login yet" })).toBeTruthy();
  });

  it("keeps the plan shut until every missing value is filled, then makes the plan", async () => {
    listed();
    const rows = (image: string) => [{ key: "web", path: "extras.image", label: "Image", value: image || null, options: null, missing: !image }];
    routes["POST /api/infra/templates/use/preview"] = b => [200, { rows: rows(b.values["web:extras.image"] ?? ""), not_carried: [], problems: [] }];
    routes["POST /api/infra/templates/use/cost"] = () => [200, { cost: { monthly_usd: 31.5, unpriced: 0, reason: null, link: null, usage_based: false, listed_at: null } }];
    routes["POST /api/infra/templates/use"] = () => [201, { environment: { id: "e9" }, plan: { id: "p9" } }];
    routes["GET /api/infra/coverage"] = () => [200, { accounts: [{ id: "a1", regions: [{ region: "eu-west-1", enabled: true }] }] }];
    open("#/infra/build/templates");
    fireEvent.click(await screen.findByRole("button", { name: "Use Web service on AWS" }));
    const dialog = await screen.findByRole("dialog", { name: /Use Web service on AWS/ });
    fireEvent.change(within(dialog).getByLabelText("Service"), { target: { value: "shop" } });
    fireEvent.change(within(dialog).getByLabelText("Environment name"), { target: { value: "staging" } });
    fireEvent.change(await within(dialog).findByLabelText("Region"), { target: { value: "eu-west-1" } });
    const make = within(dialog).getByRole("button", { name: "Make the plan" }) as HTMLButtonElement;
    fireEvent.change(await within(dialog).findByLabelText("Image"), { target: { value: "ami-1" } });
    expect(await within(dialog).findByText(/About \$31\.50\/mo/)).toBeTruthy();
    await waitFor(() => expect(make.disabled).toBe(false));
    fireEvent.click(make);
    await waitFor(() => expect(location.hash).toBe("#/infra/build/e9?plan=p9"));
    expect(sent("POST", "/api/infra/templates/use")[0].body).toMatchObject({ template_id: "web-service/aws", service: "shop", name: "staging", account_id: "a1", region: "eu-west-1", values: { "web:extras.image": "ami-1" } });
  });

  it("saves an environment as a template with the sizes ticked and refuses a taken name in words", async () => {
    routes["GET /api/infra/environments/e1/template"] = () => [200, { fields: [{ key: "orders-db", path: "core.size", label: "Size", type: "database", value: "db.t3.micro" }, { key: "orders-db", path: "core.engine", label: "Engine", type: "database", value: "postgres" }], not_carried: [] }];
    routes["POST /api/infra/environments/e1/template"] = () => [409, { detail: { code: "name_taken", message: "A template named Shop already exists." } }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Save as template" }));
    const dialog = await screen.findByRole("dialog", { name: /Save orders/ });
    fireEvent.change(await within(dialog).findByLabelText("Template name"), { target: { value: "Shop" } });
    expect((within(dialog).getByLabelText(/orders-db size/) as HTMLInputElement).checked).toBe(true);
    expect((within(dialog).getByLabelText(/orders-db engine/) as HTMLInputElement).checked).toBe(false);
    fireEvent.click(within(dialog).getByRole("button", { name: /Save template with/ }));
    expect(await within(dialog).findByText("A template named Shop already exists.")).toBeTruthy();
    expect(sent("POST", "/api/infra/environments/e1/template")[0].body.params).toEqual([{ key: "orders-db", path: "core.size" }]);
  });

  it("shows a subnet error beside its own field and ties it to the field (X121)", () => {
    const net = def("orders-net", "network", { cidr: "10.0.0.0/16", subnets: [{ name: "a", cidr: "nope", zone: "" }] });
    render(<Form def={net} defs={[net]} before={undefined} env={environment()} onChange={() => {}} onRename={() => {}} onDelete={() => {}}
      problems={[{ key: "orders-net", field: "core.subnets.0.cidr", message: "Use an address range such as 10.0.1.0/24." }]} />);
    const field = screen.getByLabelText("Address range", { selector: "input[aria-invalid=true]" });
    const hint = screen.getByText("Use an address range such as 10.0.1.0/24.");
    expect(field.getAttribute("aria-describedby")).toBe(hint.id);
  });

});

describe("a save never overwrites another one", () => {
  const CHANGED = /changed by someone else since you opened it/;
  const refused = () => [409, { detail: { code: "changed", message: "Someone else saved this environment since you opened it. Your last change is not saved." } }] as [number, unknown];
  const theirs = () => environment({ version: "theirs", definitions: [def("orders-net", "network", { cidr: "10.0.0.0/16", subnets: [] }), def("their-queue", "disk")] });
  const conflict = async () => {
    routes["PUT /api/infra/environments/e1/definitions"] = () => { env = theirs(); return refused(); }; // what is stored now
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "VM" }));
    await screen.findByText(CHANGED);
  };

  it("sends the stamp each answer returned, one after the other, and never conflicts with itself", async () => {
    open("#/infra/build/e1");
    const vm = await screen.findByRole("button", { name: "VM" });
    env = { ...env, version: "newer" }; // a page refresh reads another stamp: it must not be the one sent
    fireEvent.click(vm);
    await waitFor(() => expect(sent("PUT", "/api/infra/environments/e1/definitions")).toHaveLength(1), { timeout: 3000 });
    fireEvent.click(screen.getByRole("button", { name: "VM" }));
    await waitFor(() => expect(sent("PUT", "/api/infra/environments/e1/definitions")).toHaveLength(2), { timeout: 3000 });
    expect(sent("PUT", "/api/infra/environments/e1/definitions").map(c => c.body.version)).toEqual(["v0", "v1"]);
    expect(screen.queryByText(CHANGED)).toBeNull();
  });

  it("shows both choices, stops saving on its own and refuses to plan", async () => {
    await conflict();
    expect(await screen.findByRole("button", { name: "Load the saved one" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save mine over it" })).toBeTruthy();
    const puts = sent("PUT", "/api/infra/environments/e1/definitions").length;
    fireEvent.click(screen.getByRole("button", { name: "VM" }));
    fireEvent.click(screen.getByRole("button", { name: "Review plan" }));
    await new Promise(r => setTimeout(r, 900));
    expect(sent("PUT", "/api/infra/environments/e1/definitions")).toHaveLength(puts);
    expect(sent("POST", "/api/infra/environments/e1/plans")).toHaveLength(0);
  });

  it("sends the newest stamp only after the second press of Save mine", async () => {
    await conflict();
    const puts = () => sent("PUT", "/api/infra/environments/e1/definitions");
    const before = puts().length;
    fireEvent.click(await screen.findByRole("button", { name: "Save mine over it" }));
    expect(await screen.findByText("Save yours over the saved one?")).toBeTruthy();
    expect(puts()).toHaveLength(before);
    routes["PUT /api/infra/environments/e1/definitions"] = () => [200, { code: {}, problems: [], version: "mine" }];
    fireEvent.click(screen.getByRole("button", { name: "Save mine" }));
    await waitFor(() => expect(puts()).toHaveLength(before + 1));
    expect(puts().at(-1)!.body.version).toBe("theirs");
    await waitFor(() => expect(screen.queryByText(CHANGED)).toBeNull());
  });

  it("Load the saved version replaces the canvas with what is stored, after asking", async () => {
    await conflict();
    fireEvent.click(await screen.findByRole("button", { name: "Load the saved one" }));
    expect(await screen.findByText("Load the saved one?")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /their-queue/ })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Load it" }));
    expect(await screen.findByRole("button", { name: /their-queue/ })).toBeTruthy();
    expect(screen.queryByText(CHANGED)).toBeNull();
  });
});

describe("copy and rebuild when the first account is gone", () => {
  const accounts = [{ id: "a2", name: "Second", provider: "aws" }] as never;
  const sent = () => {
    const bodies: { account_id?: string }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (/\/(preview|rebuild)$/.test(url)) bodies.push(JSON.parse(String(init?.body)));
      return ({ ok: true, status: 200, json: async () => ({ fields: [], not_carried: [], unresolved: [], accounts: [], environment: { id: "e1" }, plan: { id: "p1" } }) }) as Response;
    }));
    return bodies;
  };
  const show = (node: React.ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{node}</QueryClientProvider>);
  const env = environment({ account_ids: ["gone"], all_vanished: true, vanished: ["orders-db"] });

  it("copies into the account the box shows", async () => {
    const bodies = sent();
    show(<CopyPanel env={env} accounts={accounts} onClose={() => undefined} />);
    fireEvent.change(screen.getByLabelText("New name"), { target: { value: "staging" } });
    fireEvent.change(screen.getByLabelText("Region"), { target: { value: "eu-west-1" } });
    await waitFor(() => expect(bodies[0]?.account_id).toBe("a2"));
  });

  it("rebuilds in the account the box shows", async () => {
    const bodies = sent();
    show(<RebuildPanel env={env} accounts={accounts} onClose={() => undefined} />);
    await waitFor(() => expect(bodies[0]?.account_id).toBe("a2"));
  });

  it("stays a rebuild in place while part of it still runs", () => {
    const bodies = sent();
    show(<RebuildPanel env={environment({ account_ids: ["gone"], all_vanished: false, vanished: ["orders-db"] })} accounts={accounts} onClose={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "Rebuild and review plan" }));
    expect(bodies).toEqual([{ overrides: {} }]);
  });
});
