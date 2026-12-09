import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import InfraApp from "../InfraApp";
import { countsText, type Definition, type Environment, type HistoryRow, type Plan, type Snapshot } from "./api";
import { outcome } from "./History";
import { CloudSettings, nextText } from "../CloudSettings";
import { changedLines, connect, remove, rename } from "./model";

const iso = (minAgo = 1) => new Date(Date.now() - minAgo * 60_000).toISOString();
const def = (key: string, type: Definition["type"], core: Definition["core"] = {}, links: Definition["links"] = []): Definition =>
  ({ key, type, provider: "aws", account_id: "a1", region: "eu-west-1", core, extras: {}, links, adopted_from: null });
const environment = (over: Partial<Environment> = {}): Environment => ({
  id: "e1", service: "orders", name: "prod", protected: true, account_ids: ["a1"], region: "eu-west-1", status: "in_sync", last_apply_at: iso(60), plan_id: null,
  secrets: [{ id: "s1", key: "orders-db", name: "password" }], snapshots: [],
  definitions: [def("orders-net", "network", { cidr: "10.0.0.0/16", subnets: [] }), def("orders-db", "database", { engine: "postgres", size: "db.t3.micro", storage_gb: 20 }, [{ to: "orders-net", kind: "network" }])],
  ...over,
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
    if (url === "/api/infra/environments/e1/definitions") return answer({ code: { "main.tf": `resource "x" {}\n# ${body.definitions.length}` }, problems: [] });
    if (url === "/api/infra/environments/e1/history") return answer({ items: [] });
    if (url === "/api/infra/environments/e1/drift") return answer({ items: [], checked_at: iso() });
    if (url === "/api/infra/environments/e1/plans") return answer(current);
    if (url === "/api/infra/plans/p1") return answer(current);
    if (url.startsWith("/api/infra/plans/p1/output")) return answer({ lines: [], next: 0 });
    return answer({ detail: { code: "nope", message: "No such thing." } }, 404);
  }));
}
const sent = (method: string, url: string) => calls.filter(c => c.method === method && c.url === url);
const open = (hash: string) => {
  location.hash = hash;
  return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><InfraApp /></QueryClientProvider>);
};

beforeEach(() => { calls = []; env = environment(); current = plan(); routes = {}; serve(); });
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
    expect((await screen.findByRole("checkbox", { name: /fn-1/ }) as HTMLInputElement).disabled).toBe(true);
    expect((screen.getByRole("checkbox", { name: /web-1/ }) as HTMLInputElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Adopt 1 resource" }));
    await waitFor(() => expect(location.hash).toBe("#/infra/build/e1"));
    expect(sent("POST", "/api/infra/environments/adopt")[1].body).toEqual({ service: "shop", environment: "prod", include: ["r1"] });
  });
});

describe("editor", () => {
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
  it("shows a problem at its field and does not plan", async () => {
    routes["PUT /api/infra/environments/e1/definitions"] = () => [200, { code: {}, problems: [{ key: "orders-db", field: "core.size", message: "Choose a size." }] }];
    open("#/infra/build/e1");
    fireEvent.click(await screen.findByRole("button", { name: "Review plan" }));
    expect(await screen.findByText("Choose a size.")).toBeTruthy();
    expect(sent("POST", "/api/infra/environments/e1/plans")).toHaveLength(0);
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
    fireEvent.click(await screen.findByRole("button", { name: "Review plan" }));
    expect(await screen.findByText(/nothing safe to plan/)).toBeTruthy();
    expect(sent("POST", "/api/infra/environments/e1/plans")).toHaveLength(0);
  });
  it("offers no plan for Oracle and says why", async () => {
    env = environment({ definitions: [{ ...def("orders-net", "network"), provider: "oci" }] });
    open("#/infra/build/e1");
    expect(await screen.findByText(/Oracle Cloud changes come in a later step/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Review plan" })).toBeNull();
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
    await waitFor(() => expect(puts).toBe(1));
    fireEvent.click(screen.getByRole("button", { name: "VM" }));
    fireEvent.click(screen.getByRole("button", { name: "Review plan" }));
    release();
    await waitFor(() => expect(sent("POST", "/api/infra/environments/e1/plans")).toHaveLength(1));
    expect(sent("PUT", "/api/infra/environments/e1/definitions").at(-1)!.body.definitions).toHaveLength(3);
    expect(puts).toBe(2);
  });
  it("removes a selected block with Delete", async () => {
    open("#/infra/build/e1");
    fireEvent.keyDown(await screen.findByRole("button", { name: /orders-db, Database/ }), { key: "Delete" });
    await waitFor(() => expect(sent("PUT", "/api/infra/environments/e1/definitions").at(-1)!.body.definitions.map((d: Definition) => d.key)).toEqual(["orders-net"]), { timeout: 3000 });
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
    expect(screen.getByRole("button", { name: "Keep live change" })).toBeTruthy();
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
    expect(outcome(row({ result: "failed" }))).toEqual(["Could not check", "bad"]);
    expect(outcome(row({ kind: "apply", added: 2 }))).toEqual(["Applied: 2 to add, 1 to change", "ok"]);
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
    routes["GET /api/infra/history/h1"] = () => [200, { ...row(), changes: [{ key: "logs", action: "update", fields: [{ name: "versioning" }], note: null }], output: ["~ versioning = ***"] }];
    open("#/infra/build/e1");
    expect(await screen.findByText(/The automatic check found the cloud no longer matches the code/)).toBeTruthy();
    const history = screen.getByRole("region", { name: "History" });
    expect(within(history).getAllByRole("button").map(b => b.textContent)).toEqual([expect.stringContaining("Drift check"), expect.stringContaining("You")]);
    fireEvent.click(screen.getByRole("button", { name: "Open the check" }));
    expect(await within(history).findByText("~ versioning = ***")).toBeTruthy();
    expect(within(history).getByText("versioning")).toBeTruthy();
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
    expect(screen.getByRole("button", { name: /Its history goes with it/ })).toBeTruthy();
  });
});

describe("cloud settings", () => {
  const settings = { hours: 6, checked_at: iso(30), next_at: new Date(Date.now() + 5.5 * 3_600_000).toISOString(), checking: false };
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
    fireEvent.click(await screen.findByRole("button", { name: "Keep the live value" }));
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
    expect(screen.getByRole("button", { name: /Every resource stays in the cloud\. Press again/ })).toBeTruthy();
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
    expect(screen.getByText("More values")).toBeTruthy();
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
  });
});
