import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import { alertsKeys, type FiringOut, type OverviewOut, type RuleOut } from "../alerts/api";
import type { GroupOut, HealthOut, LinkOut, ProjectOut, SourceOut } from "../api/types";
import { sourceCoverage } from "./MonitoringHome";
import { recordRecent } from "./recent";
import { installFakeMonitoringApi, type FakeMonitoringState } from "../test/fakeMonitoringApi";
import { renderMonitoringApp, seedProject } from "../test/renderMonitoringApp";
import { hubApp, hubFixture } from "../../test/hubApps";
import { seedDashboard, spec } from "../test/dashboardSeeds";

beforeEach(() => localStorage.clear());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const T = "2026-01-01T00:00:00Z";
const cluster = (id: string, name: string, provider: string) => ({ id, name, provider, state: "ready" });
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const clustersFallback = (clusters: unknown[]) => async (url: string) => json(url === "/api/clusters" ? clusters : []);

function source(id: string, name: string): SourceOut {
  return {
    id, name, type: "prometheus", reach: "url", url: "http://x", cluster_id: null, cluster_name: null, namespace: null, service: null,
    port: null, scheme: "http", path_prefix: "",
    auth: { type: "none", username: null, header_name: null, has_password: false, has_token: false, has_api_key: false, has_client_key: false, has_client_cert: false },
    headers: [], has_ca: false, created_by_project_id: null, used_by: [], health: { state: "unknown", message: null, version: null, checked_at: null },
    created_at: T, updated_at: T,
  };
}
const link = (s: SourceOut): LinkOut => ({ source_id: s.id, source_name: s.name, source_type: s.type, filter: "", filter_origin: "none", created_by_project: false });
const withLinks = (p: ProjectOut, ...s: SourceOut[]): ProjectOut => ({ ...p, links: s.map(link) });
const group = (id: string, name: string, ids: string[]): GroupOut => ({ id, name, project_ids: ids, created_at: T, updated_at: T });
const health = (state: HealthOut["state"], minutesAgo = 0, message: string | null = null): HealthOut =>
  ({ state, message, version: null, checked_at: new Date(Date.now() - minutesAgo * 60_000 - 1000).toISOString() });

function seedHealthy(extra: Partial<FakeMonitoringState> = {}, clusters: unknown[] = [cluster("c1", "kind-omnikrux-dev", "kind")]) {
  const prom = source("s1", "Prometheus · kind");
  const loki = source("s2", "Loki · kind");
  return installFakeMonitoringApi({
    sources: [prom, loki],
    projects: [withLinks(seedProject("p1", "Dev cluster", "kubernetes", { id: "c1", provider: "kind" }), prom, loki)],
    groups: [group("g1", "Everything", ["p1"])],
    health: { s1: health("up"), s2: health("down", 0, "connection refused") },
    ...extra,
  }, clustersFallback(clusters));
}


const firingRow = (over: Partial<FiringOut> = {}): FiringOut => ({
  rule_id: "r1", rule_name: "PodCrashLooping", target_id: "t1", project_id: "p1", project_name: "Dev cluster", severity: "critical",
  since: T, instances: 2, silenced: 0, summary: "2 pods are restarting", where: "checked by OmniKrux", ...over,
});
const overviewOf = (over: Partial<OverviewOut> = {}, counts: Partial<OverviewOut["counts"]> = {}): OverviewOut => ({
  counts: { rules: 3, firing: 0, pending: 0, cant_check: 0, not_applied: 0, ...counts }, firing: [], by_project: {}, by_group: {},
  engine: { enabled: true, running: true, last_tick_at: T, rules: 3, behind: 0, note: "" }, ...over,
});

/** The table row of a project, found by its name button. */
const rowOf = async (name: RegExp) => (await screen.findAllByRole("button", { name }))[0].closest("tr") as HTMLElement;

const selectedTab = () => screen.getByRole("tab", { selected: true });

describe("Monitoring Home", () => {
  it("first use offers known clusters as one-click starts", async () => {
    installFakeMonitoringApi({}, clustersFallback([cluster("c1", "kind-omnikrux-dev", "kind"), cluster("c2", "prod-east", "aks")]));
    renderMonitoringApp();
    expect(await screen.findByRole("heading", { name: "Set up your first project" })).toBeTruthy();
    expect(screen.getByText("A project gathers the sources for one thing you run, like a cluster, and shows only its own data.")).toBeTruthy();
    expect(screen.getAllByText("Kubernetes cluster")).toHaveLength(2);
    expect(screen.getByRole("button", { name: /prod-east/ })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Something else…" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /kind-omnikrux-dev/ }));
    await waitFor(() => expect(selectedTab().textContent).toContain("New project"));
    expect(screen.queryByRole("heading", { name: "Set up your first project" })).toBeNull();
  });

  it("first use without the Kubernetes app asks for no cluster", async () => {
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("monitoring")], available: [] };
    installFakeMonitoringApi({}, clustersFallback([]));
    renderMonitoringApp();
    expect(await screen.findByRole("heading", { name: "Set up your first project" })).toBeTruthy();
    expect(screen.getByText(/like a server, a Docker host or an app/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Set up a project" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Open Settings" })).toBeNull();
    expect(screen.queryByText(/Kubernetes clusters/)).toBeNull();
  });

  it("first use without clusters points to Settings", async () => {
    installFakeMonitoringApi({}, clustersFallback([]));
    const onOpenSettings = vi.fn();
    renderMonitoringApp({ onOpenSettings });
    expect(await screen.findByText("No Kubernetes clusters are connected yet. Add one in Settings, or set up a project for anything else.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Open Settings" }));
    expect(onOpenSettings).toHaveBeenCalledTimes(1);
    fireEvent.click(screen.getByRole("button", { name: "Set up a project" }));
    await waitFor(() => expect(selectedTab().textContent).toContain("New project"));
  });

  it("rows show source health in words", async () => {
    seedHealthy();
    renderMonitoringApp();
    const card = await rowOf(/Dev cluster/);
    expect(within(card).getByText("Kubernetes · kind-omnikrux-dev")).toBeTruthy();
    expect(within(card).getByText("1 up, 1 down")).toBeTruthy();
    // The reason is visible text, said once in the row.
    expect(within(card).getByText("Loki · kind · connection refused")).toBeTruthy();
    expect(screen.getByText("1 project")).toBeTruthy();
    expect(screen.getByText("1 of 2 sources can't be reached")).toBeTruthy();
    expect(within(card).queryByText(/checked/)).toBeNull();
  });

  it("old health is labelled with its age", async () => {
    seedHealthy({ health: { s1: health("up", 5), s2: health("unknown") } });
    renderMonitoringApp();
    const card = await rowOf(/Dev cluster/);
    expect(within(card).getByText("checked 5 min ago")).toBeTruthy();
    expect(within(card).getByText("1 up, 1 not checked")).toBeTruthy();
  });

  it("names a project whose cluster is gone", async () => {
    seedHealthy({}, [cluster("c9", "other", "aks")]);
    renderMonitoringApp();
    expect(await screen.findByText("Cluster no longer connected")).toBeTruthy();
  });

  it("search opens a project", async () => {
    seedHealthy();
    renderMonitoringApp();
    const search = (await screen.findByRole("combobox", { name: "Search Monitoring" })) as HTMLInputElement;
    expect(search.getAttribute("placeholder")).toBe("Find a project, group, dashboard or source");
    await waitFor(() => expect(document.activeElement).toBe(search));
    fireEvent.change(search, { target: { value: "dev" } });
    fireEvent.keyDown(search, { key: "Enter" });
    await waitFor(() => expect(selectedTab().textContent).toContain("Dev cluster"));
  });

  it("All quiet line is shown", async () => {
    seedHealthy({ health: { s1: health("up", 5), s2: health("up", 5) } });
    renderMonitoringApp();
    expect(await screen.findByText("All quiet · no alert rules yet")).toBeTruthy();
  });

  it("Home shows firing alerts first and opens them", async () => {
    seedHealthy({ overview: overviewOf({ firing: [firingRow(), firingRow({ rule_id: "r2", target_id: "t2", rule_name: "DiskFull", severity: "warning" })] }, { firing: 2 }) });
    renderMonitoringApp();
    const section = await screen.findByRole("region", { name: "Firing" });
    const rows = within(section).getAllByRole("listitem");
    expect(rows).toHaveLength(2);
    expect(rows[0].dataset.severity).toBe("critical");
    expect(rows[1].dataset.severity).toBe("warning");
    expect(within(rows[0]).getByText("PodCrashLooping")).toBeTruthy();
    expect(within(rows[0]).getByText("Dev cluster")).toBeTruthy();
    expect(within(rows[0]).getByText("2 pods are restarting")).toBeTruthy();
    expect(within(rows[0]).getByText("checked by OmniKrux")).toBeTruthy();
    expect(screen.queryByText(/All quiet/)).toBeNull();
    fireEvent.click(within(rows[1]).getByRole("button", { name: "Open DiskFull" }));
    expect(await screen.findByRole("button", { name: "New alert rule" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Alerts, 2 firing" })).toBeTruthy();
  });

  it("a firing row whose alerts are all silenced carries a muted Silenced tag", async () => {
    seedHealthy({ overview: overviewOf({ firing: [firingRow({ silenced: 2 }), firingRow({ rule_id: "r2", target_id: "t2", rule_name: "DiskFull", silenced: 1 })] }, { firing: 2 }) });
    renderMonitoringApp();
    const section = await screen.findByRole("region", { name: "Firing" });
    const rows = within(section).getAllByRole("listitem");
    const tag = within(rows[0]).getByText("Silenced");
    expect(tag.hasAttribute("data-quiet")).toBe(true);
    expect(within(rows[1]).queryByText("Silenced")).toBeNull();
    // Still firing: the count is unchanged.
    expect(screen.getByRole("button", { name: "Alerts, 2 firing" })).toBeTruthy();
  });

  it("Silence on Home opens the prefilled form", async () => {
    const crashing: RuleOut = {
      id: "r1", name: "PodCrashLooping", scope: { kind: "project", id: "p1", name: "Dev cluster" }, source_type: "prometheus", source_id: null,
      expr: "up", condition: { of: "each", op: "above", threshold: 5, for: "5m", every: "1m" }, severity: "critical", message: "",
      contact_points: [], engine: "omnikrux", channel: null, paused: false, origin: "page", panel: null, state: "firing", firing_since: T,
      targets: [{
        id: "t1", project_id: "p1", project_name: "Dev cluster", engine: "omnikrux", tool: null, where: "checked by OmniKrux", engine_note: null,
        state: "firing", state_since: T, last_eval_at: T, message: null, eval_expr: "up", rule_text: "up > 5", tool_state: null, tool_message: null,
        leaving: false, instances: [],
      }],
      removing: false, version: 1, created_at: T, updated_at: T,
    };
    seedHealthy({ rules: [crashing], overview: overviewOf({ firing: [firingRow()] }, { firing: 1 }) });
    const app = renderMonitoringApp();
    fireEvent.click(await screen.findByRole("button", { name: "Silence PodCrashLooping" }));
    const matchers = (await screen.findByLabelText("Matchers")) as HTMLInputElement;
    expect(matchers.value).toBe('alertname="PodCrashLooping",project="Dev cluster"');
    expect(screen.getByRole("form", { name: "New silence" })).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Comment")));
    expect(document.activeElement).not.toBe(document.body);
    // Asked once: the view keeps only the Silences tab, so going back or reloading doesn't ask again.
    await waitFor(() => expect(app.current().tabs.find((t) => t.view.page === "alerts")?.view).toEqual({ page: "alerts", tab: "silences" }));
  });

  it("Silence on a firing row opens the Silences view", async () => {
    seedHealthy({ overview: overviewOf({ firing: [firingRow()] }, { firing: 1 }) });
    renderMonitoringApp();
    fireEvent.click(await screen.findByRole("button", { name: "Silence PodCrashLooping" }));
    expect(await screen.findByRole("tab", { name: /Silences/, selected: true })).toBeTruthy();
  });

  it("an unreachable source shows a warning instead of All quiet (M20 R1)", async () => {
    seedHealthy({ health: { s1: health("up", 5), s2: health("down", 0, "connection refused") }, overview: overviewOf({}) });
    renderMonitoringApp();
    expect(await screen.findByText("1 of 2 sources read, 1 unreachable")).toBeTruthy();
    expect(screen.queryByText(/All quiet/)).toBeNull();
  });

  it("health that stops answering hides All quiet (X69)", async () => {
    seedHealthy({ health: { s1: health("up", 5), s2: health("up", 5) }, overview: overviewOf({}) });
    const view = renderMonitoringApp();
    expect(await screen.findByText(/All quiet/)).toBeTruthy();
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => String(url).includes("/sources/health")
      ? Promise.resolve(new Response("{}", { status: 500 })) : real(url, init));
    await act(() => view.client.invalidateQueries());
    expect(await screen.findByText(/Source health couldn't be read just now/)).toBeTruthy();
    expect(screen.queryByText(/All quiet/)).toBeNull();
  });

  it("a source never checked, or a rule that can't be checked, gives no All quiet (X69)", async () => {
    const api = seedHealthy({ health: { s1: health("up", 5), s2: health("unknown") }, overview: overviewOf({}) });
    const view = renderMonitoringApp();
    expect(await screen.findByText("1 of 2 sources read, 1 not read yet")).toBeTruthy();
    expect(screen.queryByText(/All quiet/)).toBeNull();
    view.unmount();
    api.state.health = { s1: health("up", 5), s2: health("up", 5) };
    api.state.overview = overviewOf({}, { cant_check: 1 });
    renderMonitoringApp();
    expect(await screen.findByRole("button", { name: "1 rule can't be checked right now." })).toBeTruthy();
    expect(screen.queryByText(/All quiet/)).toBeNull();
  });

  it("All quiet counts rules", async () => {
    const api = seedHealthy({ health: { s1: health("up", 5), s2: health("up", 5) }, overview: overviewOf({}, { rules: 3 }) });
    const view = renderMonitoringApp();
    expect(await screen.findByText("All quiet · 3 rules, none firing")).toBeTruthy();
    view.unmount();
    api.state.overview = overviewOf({}, { rules: 1 });
    renderMonitoringApp();
    expect(await screen.findByText("All quiet · 1 rule, not firing")).toBeTruthy();
  });

  it("cant-check line appears and opens Alerts", async () => {
    seedHealthy({ overview: overviewOf({}, { cant_check: 2 }) });
    renderMonitoringApp();
    fireEvent.click(await screen.findByRole("button", { name: "2 rules can't be checked right now." }));
    expect(await screen.findByRole("button", { name: "New alert rule" })).toBeTruthy();
  });

  it("one rule that can't be checked reads in the singular", async () => {
    seedHealthy({ overview: overviewOf({}, { cant_check: 1 }) });
    renderMonitoringApp();
    expect(await screen.findByRole("button", { name: "1 rule can't be checked right now." })).toBeTruthy();
  });

  it("says when the alert checks are behind", async () => {
    seedHealthy({ overview: overviewOf({ engine: { enabled: true, running: true, last_tick_at: T, rules: 3, behind: 2, note: "OmniKrux is 2 checks behind." } }) });
    renderMonitoringApp();
    expect(await screen.findByText("OmniKrux is 2 checks behind.")).toBeTruthy();
  });

  it("rows show firing counts, and a count opens the project", async () => {
    seedHealthy({ overview: overviewOf({ firing: [firingRow()], by_project: { p1: 2 }, by_group: { g1: 3 } }, { firing: 2 }) });
    renderMonitoringApp();
    const card = await rowOf(/Dev cluster/);
    const count = await within(card).findByRole("button", { name: "2 firing in Dev cluster" });
    expect(count.textContent).toBe("2 firing");
    expect(within(screen.getByRole("button", { name: /Everything/ })).getByText("3 firing")).toBeTruthy();
  });

  it("no counts and no quiet line when the overview can't be read", async () => {
    seedHealthy({ overview: overviewOf({ by_project: { p1: 2 } }, { firing: 2 }) });
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) =>
      String(url).includes("/alerts/overview") ? Promise.resolve(new Response("{}", { status: 500 })) : real(url, init));
    renderMonitoringApp();
    expect(await screen.findByText(/Alerts couldn't be read, so what is firing isn't shown\./)).toBeTruthy();
    expect(screen.queryByText(/All quiet/)).toBeNull();
    expect(screen.queryByText("2 firing")).toBeNull();
  });

  it("the warning is the row's description, not part of its name", async () => {
    seedHealthy();
    renderMonitoringApp();
    const card = await screen.findByRole("button", { name: "Dev cluster" });
    expect(card.getAttribute("aria-describedby")).toBeTruthy();
    expect(document.getElementById(card.getAttribute("aria-describedby")!)?.textContent).toMatch(/may include data from other clusters/);
    expect(screen.queryByRole("button", { name: /may include data/ })).toBeNull();
  });

  it("a refresh that fails after a good read keeps the rows with a note and drops the counts", async () => {
    seedHealthy({ overview: overviewOf({ firing: [firingRow()], by_project: { p1: 2 } }, { firing: 1 }) });
    const real = globalThis.fetch;
    let fail = false;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) =>
      fail && String(url).includes("/alerts/overview") ? Promise.resolve(new Response("{}", { status: 500 })) : real(url, init));
    const view = renderMonitoringApp();
    expect(await screen.findByRole("button", { name: "2 firing in Dev cluster" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Alerts, 1 firing" })).toBeTruthy();
    fail = true;
    await act(async () => { await view.client.refetchQueries({ queryKey: alertsKeys.overview }); });
    expect(await screen.findByText(/Couldn't refresh: showing the state from/)).toBeTruthy();
    expect(screen.getByText("PodCrashLooping")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "2 firing in Dev cluster" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Alerts, \d+ firing/ })).toBeNull();
  });

  it("a link with no cluster filter warns that it may include other clusters", async () => {
    seedHealthy();
    renderMonitoringApp();
    const card = await rowOf(/Dev cluster/);
    expect(within(card).getAllByText(
      /may include data from other clusters: OmniKrux couldn't tell which label separates them\. Add a filter so alerts and charts stay on this project\.$/,
    ).length).toBeGreaterThan(0);
  });

  it("recently opened lists existing items only", async () => {
    seedHealthy();
    recordRecent({ kind: "project", id: "gone" }, 1);
    recordRecent({ kind: "group", id: "g1" }, 2);
    recordRecent({ kind: "project", id: "p1" }, 3);
    renderMonitoringApp();
    const section = await screen.findByRole("region", { name: "Recently opened" });
    const items = within(section).getAllByRole("button");
    expect(items.map((b) => b.textContent)).toEqual([expect.stringContaining("Dev cluster"), expect.stringContaining("Everything")]);
    fireEvent.click(items[1]);
    await waitFor(() => expect(selectedTab().textContent).toContain("Everything"));
  });

  it("has no Recently opened section when nothing was opened", async () => {
    seedHealthy();
    renderMonitoringApp();
    await screen.findByRole("button", { name: /Dev cluster/ });
    expect(screen.queryByText("Recently opened")).toBeNull();
  });

  it("a failed load shows the words and Try again", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: "The database is busy." }), { status: 500, headers: { "content-type": "application/json" } })));
    renderMonitoringApp();
    expect((await screen.findAllByText("The database is busy.")).length).toBeGreaterThan(0);
    const page = document.querySelector<HTMLElement>("[data-monitoring-page]")!;
    expect(within(page).getByRole("button", { name: "Try again" })).toBeTruthy();
  });
});

describe("sourceCoverage", () => {
  it("counts up, down and unknown", () => {
    const sources = [source("a", "A"), source("b", "B"), source("c", "C")];
    const out = sourceCoverage(sources, { a: health("up"), b: health("down") }, () => {});
    expect([out.total, out.gaps.map((g) => g.kind)]).toEqual([3, ["unreachable", "never"]]);
  });
});

describe("Home focus on leaving", () => {
  const onMain = () => document.activeElement?.tagName === "MAIN";

  it("a card hands the keyboard to the workspace", async () => {
    seedHealthy();
    renderMonitoringApp();
    const card = await screen.findByRole("button", { name: /Dev cluster/ });
    card.focus();
    fireEvent.click(card);
    await waitFor(() => expect(selectedTab().textContent).toContain("Dev cluster"));
    expect(onMain()).toBe(true);
  });

  it("Home reached by Back leaves the search alone, so Forward still works", async () => {
    seedHealthy();
    const { navigate, back } = renderMonitoringApp();
    const search = (await screen.findByRole("combobox", { name: "Search Monitoring" })) as HTMLInputElement;
    await waitFor(() => expect(document.activeElement).toBe(search));
    navigate({ page: "project", id: "p1" }, "push");
    await screen.findByRole("heading", { level: 1, name: "Dev cluster" });
    (document.querySelector("main") as HTMLElement).focus();
    back();
    const again = (await screen.findByRole("combobox", { name: "Search Monitoring" })) as HTMLInputElement;
    await new Promise((r) => setTimeout(r, 20));
    expect(document.activeElement).not.toBe(again);
  });

  it("Enter in the search hands the keyboard to the workspace", async () => {
    seedHealthy();
    renderMonitoringApp();
    const search = (await screen.findByRole("combobox", { name: "Search Monitoring" })) as HTMLInputElement;
    await waitFor(() => expect(document.activeElement).toBe(search));
    fireEvent.change(search, { target: { value: "every" } });
    fireEvent.keyDown(search, { key: "Enter" });
    await waitFor(() => expect(selectedTab().textContent).toContain("Everything"));
    expect(onMain()).toBe(true);
  });
});

describe("Home errors in plain words", () => {
  const DOWN = "Can't reach the console's server. Check that it's running, then try again.";

  it("an unreachable server says so on Home, not the browser's words", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    renderMonitoringApp();
    const page = document.querySelector<HTMLElement>("[data-monitoring-page]")!;
    expect(await within(page).findByText(DOWN)).toBeTruthy();
    expect(page.textContent).not.toContain("Failed to fetch");
  });

  it("first use says so when the clusters can't be read", async () => {
    installFakeMonitoringApi({}, async (url: string) => {
      if (url === "/api/clusters") throw new TypeError("Failed to fetch");
      return json([]);
    });
    renderMonitoringApp();
    expect(await screen.findByRole("heading", { name: "Set up your first project" })).toBeTruthy();
    expect(await screen.findByText(DOWN)).toBeTruthy();
    expect(document.body.textContent).not.toContain("Failed to fetch");
  });
});

describe("Home, states and words", () => {
  it("the 6 hour chart asks the first Prometheus source, only once it answers", async () => {
    const loki = { ...source("s2", "Loki · kind"), type: "loki" as const };
    const prom = source("s1", "Prometheus · kind");
    const real = globalThis.fetch;
    const asked: unknown[] = [];
    installFakeMonitoringApi({
      sources: [loki, prom],
      projects: [withLinks(seedProject("p1", "Dev cluster"), loki, prom)],
      health: { s1: health("up"), s2: health("up") },
    }, clustersFallback([]));
    const fake = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/query")) { asked.push(JSON.parse(String(init?.body))); return Promise.resolve(json({ result_type: "matrix", series: [], streams: [], warnings: [], truncated: false, source_id: "s1", source_name: "p", source_type: "prometheus", project_id: "p1", applied_filter: "", query: "avg(up)", took_ms: 1 })); }
      return fake(url, init) ?? real(url, init);
    });
    renderMonitoringApp();
    const card = await rowOf(/Dev cluster/);
    expect(await within(card).findByText("no data")).toBeTruthy();
    expect(asked).toHaveLength(1);
    expect(asked[0]).toMatchObject({ source_id: "s1", project_id: "p1", kind: "range", query: "avg(up)" });
  });

  it("a chart that can't be read says so in words", async () => {
    const prom = source("s1", "Prometheus · kind");
    installFakeMonitoringApi({
      sources: [prom],
      projects: [withLinks(seedProject("p1", "Dev cluster"), prom)],
      health: { s1: health("down", 0, "connection refused") },
    }, clustersFallback([]));
    renderMonitoringApp();
    const card = await rowOf(/Dev cluster/);
    expect(await within(card).findAllByText("can't check")).toHaveLength(2);
  });

  it("the frame shows at once, and rows fill when projects arrive", async () => {
    installFakeMonitoringApi({ projects: [seedProject("p1", "Dev cluster")] }, clustersFallback([]));
    const fake = globalThis.fetch;
    let release: () => void = () => {};
    const held = new Promise<void>((r) => { release = r; });
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (String(url) === "/api/monitoring/projects") await held;
      return fake(url, init);
    });
    renderMonitoringApp();
    expect(await screen.findByRole("heading", { name: "Monitoring", level: 1 })).toBeTruthy();
    expect(screen.getByRole("combobox", { name: "Search Monitoring" })).toBeTruthy();
    expect(screen.getByRole("columnheader", { name: "Targets up, last 6 h" })).toBeTruthy();
    expect(within(screen.getByRole("table")).getByText("Loading projects…")).toBeTruthy();
    release();
    expect(await screen.findByRole("button", { name: "Dev cluster" })).toBeTruthy();
  });

  it("a source that answers reads as answering on a card", async () => {
    const prom = source("s1", "Prometheus · kind");
    installFakeMonitoringApi({
      sources: [prom],
      projects: [withLinks(seedProject("p1", "Dev cluster"), prom)],
      health: { s1: { ...health("down", 0, "Prometheus · kind answered, but not as a Prometheus API (HTTP 404). Check the address and the type."), answered: true } },
    }, clustersFallback([]));
    renderMonitoringApp();
    const card = await rowOf(/Dev cluster/);
    await waitFor(() => expect(card.textContent).toContain("answered, but not as a Prometheus API"));
    expect(card.textContent).not.toContain("Can't be reached");
  });

  it("recently opened names the project", async () => {
    installFakeMonitoringApi({
      projects: [seedProject("p1", "Dev cluster")],
      dashboards: { d1: seedDashboard("d1", { kind: "project", id: "p1", name: "Dev cluster" }, spec("API latency", [])) },
    }, clustersFallback([]));
    recordRecent({ kind: "dashboard", id: "d1" }, 1);
    renderMonitoringApp();
    const section = await screen.findByRole("region", { name: "Recently opened" });
    const [item] = within(section).getAllByRole("button");
    expect(item.textContent).toContain("API latency · Dev cluster");
  });

  it("an empty group says it has no projects", async () => {
    installFakeMonitoringApi({
      projects: [seedProject("p1", "Dev cluster")],
      groups: [group("g1", "Nothing yet", [])],
    }, clustersFallback([]));
    renderMonitoringApp();
    const card = await screen.findByRole("button", { name: /Nothing yet/ });
    expect(card.textContent).toContain("No projects yet");
    expect(card.textContent).not.toContain("Sources not checked yet");
  });
});

describe("Home, a project without sources", () => {
  it("a project with no sources says so, and its chart and alerts are not guessed", async () => {
    installFakeMonitoringApi({ projects: [seedProject("p1", "Empty one")] }, clustersFallback([]));
    renderMonitoringApp();
    const card = await rowOf(/Empty one/);
    expect(within(card).getByText("No sources yet")).toBeTruthy();
    expect(await within(card).findByText("no metrics source")).toBeTruthy();
    expect(await within(card).findByText("can't check")).toBeTruthy();
  });
});

describe("Home, rows say only what was read", () => {
  const quietRow = async (extra: Partial<FakeMonitoringState>) => {
    seedHealthy({ overview: overviewOf(), ...extra });
    renderMonitoringApp();
    return rowOf(/Dev cluster/);
  };

  it("none firing is green only when every source was read", async () => {
    const prom = source("s1", "Prometheus · kind");
    const card = await quietRow({ sources: [prom], projects: [withLinks(seedProject("p1", "Dev cluster"), prom)], health: { s1: health("up") } });
    expect((await within(card).findByText("none firing")).className).toContain("okWord");
    expect(within(card).queryByText(/not read/)).toBeNull();
  });

  it("a source not read makes none firing muted, with the count under it", async () => {
    const card = await quietRow({});
    const word = await within(card).findByText("none firing");
    expect(word.className).not.toContain("okWord");
    expect(within(card).getByText("1 source not read")).toBeTruthy();
  });

  it("no alert rules at all reads no rules yet, never green", async () => {
    const prom = source("s1", "Prometheus · kind");
    const card = await quietRow({ sources: [prom], projects: [withLinks(seedProject("p1", "Dev cluster"), prom)], health: { s1: health("up") }, overview: overviewOf({}, { rules: 0 }) });
    expect(await within(card).findByText("no rules yet")).toBeTruthy();
    expect(within(card).queryByText("none firing")).toBeNull();
  });
});

describe("Home, the row and its numbers", () => {
  it("the whole row opens the project, the name button too, and selecting text does not", async () => {
    seedHealthy();
    renderMonitoringApp();
    const row = await rowOf(/Dev cluster/);
    const sel = vi.spyOn(window, "getSelection").mockReturnValue({ toString: () => "Dev" } as Selection);
    fireEvent.click(within(row).getByText("1 up, 1 down"));
    expect(selectedTab().textContent).toContain("Home");
    sel.mockRestore();
    fireEvent.click(within(row).getByText("1 up, 1 down"));
    await waitFor(() => expect(selectedTab().textContent).toContain("Dev cluster"));
  });

  it("dashboards counts every dashboard the tree lists, ready-made views included", async () => {
    seedHealthy({ dashboards: { d1: seedDashboard("d1", { kind: "project", id: "p1", name: "Dev cluster" }, spec("API latency", [])) } });
    renderMonitoringApp();
    const row = await rowOf(/Dev cluster/);
    await waitFor(() => expect(within(row).getAllByRole("cell")[1].textContent).not.toBe("…"));
    const tree = (await (await fetch("/api/monitoring/tree")).json()) as { projects: { dashboards: unknown[] }[] };
    expect(within(row).getAllByRole("cell")[1].textContent).toBe(String(tree.projects[0].dashboards.length));
  });

  it("an unreachable source is listed on top only when no project row names it", async () => {
    const prom = source("s1", "Prometheus · kind");
    const stray = source("s9", "Stray Loki");
    installFakeMonitoringApi({
      sources: [prom, stray],
      projects: [withLinks(seedProject("p1", "Dev cluster"), prom)],
      health: { s1: health("down", 0, "refused here"), s9: health("down", 0, "stray refused") },
    }, clustersFallback([]));
    renderMonitoringApp();
    const row = await rowOf(/Dev cluster/);
    expect(await within(row).findByText("Prometheus · kind · refused here")).toBeTruthy();
    expect(await screen.findByText("0 of 2 sources read, 2 unreachable")).toBeTruthy();
    expect(screen.getAllByText(/refused here/)).toHaveLength(1);
    expect(screen.getByText("stray refused")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Prometheus · kind" })).toBeNull();
  });
});

describe("Home, the chart window moves with the page clock", () => {
  afterEach(() => { vi.useRealTimers(); });

  it("asks again after a step, and not between steps", async () => {
    const prom = source("s1", "Prometheus · kind");
    const asked: { end: number }[] = [];
    installFakeMonitoringApi({
      sources: [prom], projects: [withLinks(seedProject("p1", "Dev cluster"), prom)], health: { s1: health("up") },
    }, clustersFallback([]));
    const fake = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      if (String(url).endsWith("/query")) {
        asked.push(JSON.parse(String(init?.body)));
        return Promise.resolve(json({ result_type: "matrix", series: [], streams: [], warnings: [], truncated: false, source_id: "s1", source_name: "p", source_type: "prometheus", project_id: "p1", applied_filter: "", query: "avg(up)", took_ms: 1 }));
      }
      return fake(url, init);
    });
    vi.useFakeTimers({ toFake: ["Date", "setInterval", "clearInterval"] });
    vi.setSystemTime(new Date("2026-12-22T10:00:10Z"));
    renderMonitoringApp();
    await waitFor(() => expect(asked).toHaveLength(1));
    await act(async () => { vi.advanceTimersByTime(60_000); });
    expect(asked).toHaveLength(1);
    await act(async () => { vi.advanceTimersByTime(5 * 60_000); });
    await waitFor(() => expect(asked).toHaveLength(2));
    expect(asked[1].end - asked[0].end).toBe(300);
  });
});
