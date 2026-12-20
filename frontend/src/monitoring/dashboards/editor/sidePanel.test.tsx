import { readFileSync } from "node:fs";
import { join } from "node:path";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { GroupOut } from "../../api/types";
import { installFakeMonitoringApi, type FakeMonitoringApi } from "../../test/fakeMonitoringApi";
import { linkedProject, linkTo, panel, seedDashboard, spec } from "../../test/dashboardSeeds";
import { renderMonitoringApp, tabsWith } from "../../test/renderMonitoringApp";
import { newAlert, validateDashboard, type DashboardSpec, type PanelSpec } from "../schema";
import { changeType } from "./ChartTab";
import { legendAfterSplit, sourceChoices } from "./QueryTab";
import { editSessions } from "./useDashboardEditor";

// The chart chunk as a stub.
vi.mock("../../charts", async () => {
  const { createElement } = await import("react");
  return { default: ({ data }: { data: { series: unknown[] } }) => createElement("span", null, `chart ${data.series.length}`) };
});

// CodeMirror does not run in jsdom: the JSON editor is a textarea.
vi.mock("../../../features/actions/lazyCodeMirror", () => ({
  loadCodeMirror: () => Promise.resolve({
    mergeView: () => ({ destroy: () => {} }),
    editor: (parent: HTMLElement, doc: string, onChange: (text: string) => void, label: string) => {
      const area = document.createElement("textarea");
      area.value = doc;
      area.setAttribute("aria-label", label);
      area.addEventListener("input", () => onChange(area.value));
      parent.append(area);
      return { focus: () => area.focus(), destroy: () => area.remove() };
    },
  }),
}));

beforeEach(() => { localStorage.clear(); editSessions.clear(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const SHOP = { kind: "project" as const, id: "p1", name: "Shop" };
const ok = { result_type: "matrix" as const, series: [{ labels: { job: "api" }, points: [[1, 1]] as [number, number][] }] };

const doc = (): DashboardSpec => spec("API latency", [
  panel("p-1", "Requests", "up", { x: 0, y: 0, w: 8, h: 8 }),
  panel("p-2", "Errors", "errors", { x: 12, y: 0, w: 12, h: 8 }),
]);

function shop(): FakeMonitoringApi {
  return installFakeMonitoringApi({
    projects: [linkedProject("p1", "Shop", "s1")],
    dashboards: { d1: seedDashboard("d1", SHOP, doc()) },
    queryAnswers: { up: ok, errors: ok },
  }, async () => json([]));
}

const batches = (api: FakeMonitoringApi) => api.requests.filter((r) => r.url === "/api/monitoring/query/batch");
const panels = () => screen.getByRole("group", { name: "Panels" });
const tile = (title: string) => {
  const found = within(panels()).getAllByRole("region").find((t) => t.getAttribute("aria-label")?.startsWith(`${title},`));
  if (!found) throw new Error(`no tile ${title}`);
  return found;
};
const draftPanel = (id: string): PanelSpec => {
  const s = editSessions.get("start0");
  if (s?.mode !== "edit") throw new Error("not editing");
  return s.draft.panels.find((p) => p.id === id)!;
};
const settings = () => screen.getByRole("complementary", { name: "Panel settings" });
const notBody = () => expect(document.activeElement).not.toBe(document.body);
const tabNamed = (name: string) => within(settings()).getByRole("tab", { name });

async function editing(api = shop()) {
  const user = userEvent.setup();
  const app = renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
  const title = await screen.findByRole("heading", { level: 1 });
  await waitFor(() => expect(document.activeElement).toBe(title));
  await screen.findAllByText(/^chart /);
  await user.keyboard("e");
  await screen.findByRole("button", { name: "Save dashboard" });
  return { user, api, app };
}

/** Edit mode with the first tile's settings open (Enter on it). */
async function openSettings(api?: FakeMonitoringApi) {
  const out = await editing(api);
  await out.user.keyboard("{Enter}");
  await screen.findByRole("complementary", { name: "Panel settings" });
  return out;
}

describe("The panel side panel", () => {
  it("Enter on a tile opens settings on Query", async () => {
    const { user } = await editing();
    expect(document.activeElement).toBe(tile("Requests"));
    await user.keyboard("{Enter}");
    const aside = settings();
    expect(within(aside).getByRole("heading", { name: "Requests" })).toBeTruthy();
    expect(within(aside).getByRole("button", { name: "Close panel settings" })).toBeTruthy();
    const tablist = within(aside).getByRole("tablist", { name: "Panel settings" });
    expect(within(tablist).getAllByRole("tab").map((t) => t.textContent)).toEqual(["Query", "Chart", "Options", "Alert"]);
    const query = tabNamed("Query");
    expect(document.activeElement).toBe(within(aside).getByRole("textbox", { name: "Query A" }));
    expect(query.getAttribute("aria-selected")).toBe("true");
    // ←/→ move between tabs once the keyboard is on one.
    query.focus();
    // ←/→ move between tabs; the keyboard stays on the tabs.
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(tabNamed("Chart"));
    expect(tabNamed("Chart").getAttribute("aria-selected")).toBe("true");
    await user.keyboard("{ArrowLeft}");
    expect(document.activeElement).toBe(tabNamed("Query"));
    // A project dashboard: its first source of each type that exists, then each linked source.
    const source = within(aside).getByRole("combobox", { name: "Source" });
    expect(within(source).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Default: s1 name",
      "s1 name",
    ]);
    expect(within(aside).getByRole("textbox", { name: "Query A" })).toBeTruthy();
    expect(within(aside).getByText("Ctrl+Enter runs it now.")).toBeTruthy();
    // One query: nothing to remove.
    expect(within(aside).queryByRole("button", { name: /Remove query/ })).toBeNull();
    // The tile keeps its selection highlight.
    expect(tile("Requests").hasAttribute("data-selected")).toBe(true);
  });

  it("Esc closes settings and returns to the tile", async () => {
    const { user } = await openSettings();
    await user.click(within(settings()).getByRole("textbox", { name: "Query A" }));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("complementary", { name: "Panel settings" })).toBeNull();
    expect(document.activeElement).toBe(tile("Requests"));
    expect(tile("Requests").hasAttribute("data-selected")).toBe(true);
    expect(screen.getByText("Editing")).toBeTruthy();

    // Esc on the tile while its settings are open closes them first, then goes to Save dashboard.
    await user.keyboard("{Enter}");
    settings();
    tile("Requests").focus();
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("complementary", { name: "Panel settings" })).toBeNull();
    expect(document.activeElement).toBe(tile("Requests"));
    await user.keyboard("{Escape}");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Save dashboard" }));

    // The close button returns to the tile too.
    tile("Requests").focus();
    await user.keyboard("{Enter}");
    await user.click(within(settings()).getByRole("button", { name: "Close panel settings" }));
    expect(document.activeElement).toBe(tile("Requests"));
  });

  it("the Query tab never offers an Alertmanager", () => {
    const project = { ...linkedProject("p1", "Shop", "s1"), links: [linkTo("s1"), linkTo("am", "alertmanager")] };
    const choices = sourceChoices({ kind: "project", project }, "project", { type: "prometheus", id: null });
    expect(choices.map((c) => c.label)).toEqual(["Default: s1 name", "s1 name"]);
  });

  it("group source choices are per project", async () => {
    const g: GroupOut = { id: "g1", name: "Everything", project_ids: ["p1", "p2"], created_at: "", updated_at: "" };
    const api = installFakeMonitoringApi({
      projects: [linkedProject("p1", "Dev", "s1"), linkedProject("p2", "Stage", "s1")],
      groups: [g],
      dashboards: { d1: seedDashboard("d1", { kind: "group", id: "g1", name: "Everything" }, spec("Fleet", [panel("p-1", "Up", "up")])) },
      queryAnswers: { up: ok, "up2": ok },
    }, async () => json([]));
    const { user } = await openSettings(api);
    const source = within(settings()).getByRole("combobox", { name: "Source" });
    expect(within(source).getAllByRole("option").map((o) => o.textContent)).toEqual([
      "Each project's Prometheus-compatible source",
      "Each project's Loki source",
    ]);
    // A query edit runs on each project, with its project.
    const field = within(settings()).getByRole("textbox", { name: "Query A" });
    await user.click(field);
    await user.keyboard("{End}2{Control>}{Enter}{/Control}");
    await waitFor(() => expect(batches(api).at(-1)?.body).toMatchObject({ queries: [{ query: "up2", project_id: "p1" }, { query: "up2", project_id: "p2" }] }));
  });

  it("the Style select offers Bars", async () => {
    const { user } = await openSettings();
    await user.click(tabNamed("Chart"));
    const style = within(settings()).getByRole("combobox", { name: "Style" });
    expect(within(style).getAllByRole("option").map((o) => o.textContent)).toEqual(["Lines", "Area", "Stacked", "Bars"]);
    await user.selectOptions(style, "Bars");
    expect((draftPanel("p-1").options as { style: string }).style).toBe("bars");
  });

  it("the table chart tab offers Show the value column", async () => {
    const { user } = await openSettings();
    await user.click(tabNamed("Chart"));
    await user.click(within(settings()).getByRole("radio", { name: "Table" }));
    const box = within(settings()).getByRole("checkbox", { name: "Show the value column" }) as HTMLInputElement;
    expect(box.checked).toBe(true);
    expect((draftPanel("p-1").options as { valueColumn: boolean }).valueColumn).toBe(true);
    await user.click(box);
    expect((draftPanel("p-1").options as { valueColumn: boolean }).valueColumn).toBe(false);
    expect(box.checked).toBe(false);
    notBody();
    // Only a table offers it.
    await user.click(within(settings()).getByRole("radio", { name: "Bar" }));
    expect(within(settings()).queryByRole("checkbox", { name: "Show the value column" })).toBeNull();
  });

  it("a table saved before the value column option shows it ticked", async () => {
    const table = panel("p-1", "Requests", "up", { x: 0, y: 0, w: 8, h: 8 }, "table");
    delete (table.options as { valueColumn?: boolean }).valueColumn;
    const api = installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { d1: seedDashboard("d1", SHOP, spec("API latency", [table, panel("p-2", "Errors", "errors", { x: 12, y: 0, w: 12, h: 8 })])) },
      queryAnswers: { up: ok, errors: ok },
    }, async () => json([]));
    const { user } = await openSettings(api);
    await user.click(tabNamed("Chart"));
    const box = within(settings()).getByRole("checkbox", { name: "Show the value column" }) as HTMLInputElement;
    expect(box.checked).toBe(true);
    await user.click(box);
    expect((draftPanel("p-1").options as { valueColumn: boolean }).valueColumn).toBe(false);
    expect(box.checked).toBe(false);
    notBody();
  });

  it("changing type keeps queries and unit", async () => {
    const { user } = await openSettings();
    const before = draftPanel("p-1");
    await user.click(tabNamed("Options"));
    await user.selectOptions(within(settings()).getByRole("combobox", { name: "Unit" }), "Seconds");
    await user.selectOptions(within(settings()).getByRole("combobox", { name: "Decimals" }), "2");
    await user.type(within(settings()).getByRole("textbox", { name: "Min" }), "5");
    await user.selectOptions(within(settings()).getByRole("combobox", { name: "Legend" }), "Hide");
    await user.click(within(settings()).getByRole("button", { name: "+ Add threshold" }));
    await user.click(tabNamed("Chart"));
    await user.selectOptions(within(settings()).getByRole("combobox", { name: "Style" }), "Area");
    expect(draftPanel("p-1").options).toEqual({
      unit: "s", decimals: 2, thresholds: [{ value: 80, color: "warn" }], min: 5, max: null, legend: "hidden", style: "area",
    });
    const types = within(settings()).getByRole("radiogroup", { name: "Chart type" });
    expect(within(types).getAllByRole("radio").map((r) => r.textContent)).toEqual(["Time series", "Stat", "Gauge", "Bar", "Table", "Logs"]);
    expect(within(types).getByRole("radio", { name: "Time series" }).getAttribute("aria-checked")).toBe("true");
    await user.click(within(types).getByRole("radio", { name: "Stat" }));
    const after = draftPanel("p-1");
    expect(after.type).toBe("stat");
    expect(after.queries).toEqual(before.queries);
    expect(after.title).toBe(before.title);
    expect(after.layout).toEqual(before.layout);
    // Kept: unit, decimals, thresholds. Gone: what a stat panel doesn't have (min, max, legend, style).
    expect(after.options).toEqual({ unit: "s", decimals: 2, thresholds: [{ value: 80, color: "warn" }], calc: "last", sparkline: true });
    expect(within(settings()).getByRole("combobox", { name: "Show" })).toBeTruthy();
    expect(within(settings()).getByRole("checkbox", { name: "Sparkline" })).toBeTruthy();
    // Arrows only move the focus; Enter picks.
    await user.keyboard("{ArrowRight}");
    expect(draftPanel("p-1").type).toBe("stat");
    expect(document.activeElement).toBe(within(types).getByRole("radio", { name: "Gauge" }));
    await user.keyboard("{Enter}");
    expect(draftPanel("p-1").type).toBe("gauge");
    // Back to a time series: the kept three survive the trip, the rest start from the defaults.
    await user.click(within(types).getByRole("radio", { name: "Time series" }));
    expect(draftPanel("p-1").options).toEqual({
      unit: "s", decimals: 2, thresholds: [{ value: 80, color: "warn" }], min: null, max: null, legend: "bottom", style: "lines",
    });
  });

  it("switching to Logs keeps only the first query", async () => {
    const { user } = await openSettings();
    await user.click(within(settings()).getByRole("button", { name: "+ Add query" }));
    await user.keyboard("rate(x)");
    expect(draftPanel("p-1").queries.map((q) => q.ref)).toEqual(["A", "B"]);
    const first = draftPanel("p-1").queries[0];
    await user.click(tabNamed("Chart"));
    await user.click(within(settings()).getByRole("radio", { name: "Logs" }));
    const logs = draftPanel("p-1");
    expect(logs.type).toBe("logs");
    expect(logs.queries).toEqual([first]);
    expect(logs.options).toEqual({ limit: 100, wrap: true, order: "newest" });
    await user.click(tabNamed("Query"));
    expect(within(settings()).queryByRole("textbox", { name: "Query B" })).toBeNull();
  });

  it("arrowing over Logs keeps the queries until a type is picked", async () => {
    const { user } = await openSettings();
    await user.click(within(settings()).getByRole("button", { name: "+ Add query" }));
    await user.click(tabNamed("Chart"));
    const types = within(settings()).getByRole("radiogroup", { name: "Chart type" });
    within(types).getByRole("radio", { name: "Time series" }).focus();
    await user.keyboard("{ArrowRight}{ArrowRight}{ArrowRight}{ArrowRight}{ArrowRight}");
    expect(document.activeElement).toBe(within(types).getByRole("radio", { name: "Logs" }));
    expect(draftPanel("p-1").type).toBe("timeseries");
    expect(draftPanel("p-1").queries).toHaveLength(2);
    await user.keyboard("{Enter}");
    expect(draftPanel("p-1").type).toBe("logs");
  });

  it("a gauge made from a percent or ratio panel gets its top", () => {
    const base = panel("p-1", "Used", "up", { x: 0, y: 0, w: 8, h: 8 });
    const withUnit = (unit: string) => ({ ...base, options: { ...base.options, unit } }) as PanelSpec;
    expect((changeType(withUnit("percent"), "gauge").options as { max: number | null }).max).toBe(100);
    expect((changeType(withUnit("percentunit"), "gauge").options as { max: number | null }).max).toBe(1);
    expect((changeType(withUnit("bytes"), "gauge").options as { max: number | null }).max).toBeNull();
  });

  it("a panel's alert is dropped when its type can't have one", () => {
    const withAlert = { ...panel("p-1", "Requests", "up", { x: 0, y: 0, w: 8, h: 8 }), alert: newAlert(panel("p-1", "Requests", "up"), 1) } as PanelSpec;
    for (const type of ["table", "logs"] as const) {
      const changed = changeType(withAlert, type);
      expect(changed.alert).toBeNull();
      const checked = validateDashboard(spec("D", [changed]), "project");
      expect(checked.ok ? [] : checked.problems.filter((p) => /alert/i.test(p.message))).toEqual([]);
    }
    expect(changeType(withAlert, "stat").alert).not.toBeNull();
  });

  it("logs with Prometheus says to pick Loki", async () => {
    const { user } = await openSettings();
    await user.click(tabNamed("Chart"));
    await user.click(within(settings()).getByRole("radio", { name: "Logs" }));
    expect(within(settings()).getByText("A logs panel needs a Loki query. Pick a Loki source in Query.")).toBeTruthy();
    // The panel itself says it too, never a blank tile (R36).
    expect(await within(tile("Requests")).findByText("A logs panel needs a Loki query. Pick a Loki source in Query.")).toBeTruthy();
    expect(within(settings()).getByRole("textbox", { name: "Lines" })).toBeTruthy();
    expect(within(settings()).getByRole("checkbox", { name: "Wrap long lines" })).toBeTruthy();
    expect(within(settings()).getByRole("combobox", { name: "Order" })).toBeTruthy();
    // Logs panels take one query.
    await user.click(tabNamed("Query"));
    expect(within(settings()).queryByRole("button", { name: "+ Add query" })).toBeNull();
  });

  it("an invalid number leaves the draft as it was", async () => {
    const { user } = await openSettings();
    await user.click(tabNamed("Options"));
    const min = within(settings()).getByRole("textbox", { name: "Min" });
    expect(min.getAttribute("placeholder")).toBe("Auto");
    await user.type(min, "abc");
    expect(within(settings()).getByText("Use a number.")).toBeTruthy();
    expect(min.getAttribute("aria-invalid")).toBe("true");
    expect((draftPanel("p-1").options as { min: number | null }).min).toBeNull();
    await user.clear(min);
    await user.type(min, "12");
    expect((draftPanel("p-1").options as { min: number | null }).min).toBe(12);
    expect(within(settings()).queryByText("Use a number.")).toBeNull();
    // Thresholds: a row, then its removal moves the keyboard to a neighbour.
    await user.click(within(settings()).getByRole("button", { name: "+ Add threshold" }));
    const value = within(settings()).getByRole("textbox", { name: "Threshold 1 value" });
    expect(document.activeElement).toBe(value);
    fireEvent.change(value, { target: { value: "Infinity" } });
    expect(within(settings()).getByText("Use a number.")).toBeTruthy();
    expect((draftPanel("p-1").options as { thresholds: unknown[] }).thresholds).toHaveLength(1);
    expect(Number.isFinite((draftPanel("p-1").options as { thresholds: { value: number }[] }).thresholds[0].value)).toBe(true);
    await user.click(within(settings()).getByRole("button", { name: "Remove threshold 1" }));
    expect((draftPanel("p-1").options as { thresholds: unknown[] }).thresholds).toHaveLength(0);
    expect(document.activeElement).toBe(within(settings()).getByRole("button", { name: "+ Add threshold" }));
  });

  it("removing a query moves the keyboard to its neighbour", async () => {
    const { user } = await openSettings();
    await user.click(within(settings()).getByRole("button", { name: "+ Add query" }));
    const b = within(settings()).getByRole("textbox", { name: "Query B" });
    expect(document.activeElement).toBe(b);
    await user.click(within(settings()).getByRole("button", { name: "Remove query B" }));
    expect(document.activeElement).toBe(within(settings()).getByRole("textbox", { name: "Query A" }));
    expect(draftPanel("p-1").queries.map((q) => q.ref)).toEqual(["A"]);
  });

  it("the Alert tab offers an alert to a panel without one", async () => {
    const { user } = await openSettings();
    await user.click(tabNamed("Alert"));
    const panel = within(settings()).getByRole("tabpanel");
    expect(panel.textContent).toBe("This panel has no alert.Add an alert");
    expect(within(panel).getAllByRole("button").map((b) => b.textContent)).toEqual(["Add an alert"]);
    expect(document.activeElement).toBe(tabNamed("Alert"));
  });
});

describe("A log query in a chart panel", () => {
  const LOGS = "{job=\"omnikrux-live-check\"}";
  const RATE = "sum(count_over_time({job=\"x\"}[5m]))";
  const WARNING = "This is a log query: it lists lines, and a chart can't draw lines.";
  const lines = { result_type: "streams" as const, streams: [{ labels: { job: "omnikrux-live-check" }, entries: [["1700000000000000000", "hello"]] as [string, string][] }] };
  const lokiPanel = (id: string, title: string, expr: string, x: number) => {
    const p = panel(id, title, expr, { x, y: 0, w: 12, h: 8 });
    p.queries[0].source = { type: "loki", id: null };
    return p;
  };

  function lokiShop(panels: PanelSpec[]): FakeMonitoringApi {
    return installFakeMonitoringApi({
      projects: [{ ...linkedProject("p1", "Shop"), links: [linkTo("l1", "loki")] }],
      // A chart beside them, so the page has drawn something (a log panel in a chart says a note instead).
      dashboards: { d1: seedDashboard("d1", SHOP, spec("Logs", [...panels, lokiPanel("p-9", "Rate", RATE, 12)])) },
      queryAnswers: { [LOGS]: lines, [RATE]: ok },
    }, async () => json([]));
  }
  const note = () => within(settings()).queryByRole("note");

  it("a log query in a chart panel warns and offers a logs panel", async () => {
    const { user } = await openSettings(lokiShop([lokiPanel("p-1", "Lines", LOGS, 0)]));
    const warning = within(settings()).getByRole("note");
    expect(warning.textContent).toContain(WARNING);
    expect(within(warning).getByRole("button", { name: "Switch to a logs panel" })).toBeTruthy();
    // Above the queries; a log query has no legend, but can still be hidden.
    expect(warning.compareDocumentPosition(within(settings()).getByRole("textbox", { name: "Query A" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    expect(within(settings()).queryByRole("textbox", { name: "Query A legend" })).toBeNull();
    expect(within(settings()).getByRole("checkbox", { name: "Hide query A" })).toBeTruthy();
    void user;
  });

  it("a log query's run line counts lines", async () => {
    await openSettings(lokiShop([lokiPanel("p-1", "Lines", LOGS, 0)]));
    // A chart panel holding a log query: what came back is lines, not series.
    expect(await within(settings()).findByText(/^1 line · \d+ ms$/)).toBeTruthy();
    expect(within(settings()).queryByText(/^0 series/)).toBeNull();
    notBody();
  });

  it("Switch to a logs panel keeps the query and moves the keyboard to it", async () => {
    const { user } = await openSettings(lokiShop([lokiPanel("p-1", "Lines", LOGS, 0)]));
    await user.click(within(settings()).getByRole("button", { name: "Switch to a logs panel" }));
    expect(draftPanel("p-1").type).toBe("logs");
    expect(draftPanel("p-1").queries.map((q) => q.expr)).toEqual([LOGS]);
    expect(note()).toBeNull();
    expect(document.activeElement).toBe(within(settings()).getByRole("textbox", { name: "Query A" }));
    expect(document.activeElement).not.toBe(document.body);
  });

  it("the switch keeps the log query when it is not the first", async () => {
    const mixed = lokiPanel("p-1", "Mixed", "sum(count_over_time({job=\"x\"}[5m]))", 0);
    mixed.queries.push({ ref: "B", source: { type: "loki", id: null }, expr: LOGS, legend: "", hidden: false });
    const { user } = await openSettings(lokiShop([mixed]));
    await user.click(within(settings()).getByRole("button", { name: "Switch to a logs panel" }));
    expect(draftPanel("p-1").queries.map((q) => q.expr)).toEqual([LOGS]);
    expect(document.activeElement).toBe(within(settings()).getByRole("textbox", { name: /^Query/ }));
  });

  it("the note says which queries the switch removes", async () => {
    const mixed = lokiPanel("p-1", "Mixed", RATE, 0);
    mixed.queries.push({ ref: "B", source: { type: "loki", id: null }, expr: LOGS, legend: "", hidden: false });
    mixed.queries.push({ ref: "C", source: { type: "loki", id: null }, expr: RATE, legend: "", hidden: false });
    await openSettings(lokiShop([mixed]));
    expect(note()!.textContent).toContain("A logs panel reads one query: switching removes queries A and C (Undo brings them back).");
    expect(document.activeElement).not.toBe(document.body);
  });

  it("the switch is refused while the JSON doesn't apply", async () => {
    const { user } = await openSettings(lokiShop([lokiPanel("p-1", "Lines", LOGS, 0)]));
    await user.click(screen.getByRole("tab", { name: "JSON" }));
    const area = await screen.findByRole("textbox", { name: "Dashboard JSON" }) as HTMLTextAreaElement;
    fireEvent.input(area, { target: { value: "{ nope" } });
    await waitFor(() => expect(screen.getByTestId("json-state").textContent).toMatch(/^✗/));
    // The settings close behind the JSON tab; back on the dashboard they open again, the JSON still unapplied.
    await user.click(screen.getByRole("tab", { name: "Dashboard" }));
    tile("Lines").focus();
    await user.keyboard("{Enter}");
    const button = within(settings()).getByRole("button", { name: "Switch to a logs panel" });
    await user.click(button);
    expect(within(settings()).getByRole("alert").textContent).toBe("Fix the JSON first, or discard it.");
    expect(draftPanel("p-1").type).toBe("timeseries");
    expect(document.activeElement).toBe(button);
  });

  it("a LogQL metric query in a chart panel gets no warning", async () => {
    await openSettings(lokiShop([lokiPanel("p-1", "Rate", "sum(count_over_time({job=\"x\"}[5m]))", 0)]));
    expect(note()).toBeNull();
    expect(within(settings()).getByRole("textbox", { name: "Query A legend" })).toBeTruthy();
  });

  it("the default source shows its own name", async () => {
    const api = installFakeMonitoringApi({
      projects: [{ ...linkedProject("p1", "Shop"), links: [{ ...linkTo("l1", "loki"), source_name: "Loki · kind-omnikrux-dev" }] }],
      dashboards: { d1: seedDashboard("d1", SHOP, spec("Logs", [lokiPanel("p-1", "Lines", LOGS, 0), lokiPanel("p-9", "Rate", RATE, 12)])) },
      queryAnswers: { [LOGS]: lines, [RATE]: ok },
    }, async () => json([]));
    await openSettings(api);
    const options = within(within(settings()).getByRole("combobox", { name: "Source" })).getAllByRole("option").map((o) => o.textContent);
    expect(options[0]).toBe("Default: Loki · kind-omnikrux-dev");
  });

  it("a project with no source of that type says none is linked", () => {
    const project = linkedProject("p1", "Shop", "s1");
    expect(sourceChoices({ kind: "project", project }, "project", { type: "loki", id: null }).map((c) => c.label))
      .toEqual(["Default: s1 name", "s1 name", "Default Loki source (none linked)"]);
    expect(sourceChoices({ kind: "project", project: { ...project, links: [] } }, "project", { type: "prometheus", id: null })[0].label)
      .toBe("Default Prometheus-compatible source (none linked)");
  });
});

describe("Opening the settings", () => {
  it("Enter on a tile moves into the settings", async () => {
    const { user } = await editing();
    await user.keyboard("{Enter}");
    const aside = settings();
    // The keyboard is in the settings' first text field, ready to type: not left on the tile or the tab.
    const query = within(aside).getByRole("textbox", { name: "Query A" });
    await waitFor(() => expect(document.activeElement).toBe(query));
    expect(aside.contains(document.activeElement)).toBe(true);
    notBody();
    // The same from the tile's menu.
    await user.keyboard("{Escape}");
    expect(document.activeElement).toBe(tile("Requests"));
    await user.click(within(tile("Requests")).getByRole("button", { name: "Panel actions for Requests" }));
    await user.click(screen.getByRole("menuitem", { name: "Settings" }));
    await waitFor(() => expect(document.activeElement).toBe(within(settings()).getByRole("textbox", { name: "Query A" })));
  });

  it("a new panel is scrolled into view", async () => {
    const scrolled: Element[] = [];
    const had = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView");
    Element.prototype.scrollIntoView = function (this: Element) { scrolled.push(this); };
    try {
      const { user } = await editing();
      await user.keyboard("a");
      await screen.findByRole("combobox", { name: "What do you want to see" });
      await user.keyboard("{Control>}{End}{/Control}{Enter}");
      await screen.findByRole("textbox", { name: "Query A" });
      await waitFor(() => expect(scrolled.includes(tile("New panel"))).toBe(true));
      notBody();
    } finally {
      if (had) Object.defineProperty(Element.prototype, "scrollIntoView", had);
      else delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });

  it("settings selects carry their text as a title", async () => {
    await openSettings();
    const source = within(settings()).getByRole("combobox", { name: "Source" }) as HTMLSelectElement;
    expect(source.title).toBe(source.selectedOptions[0].textContent);
  });
});

describe("Narrow settings", () => {
  const rect = (top: number, bottom: number) =>
    ({ top, bottom, left: 0, right: 700, width: 700, height: bottom - top, x: 0, y: top, toJSON() {} }) as DOMRect;

  it("narrow settings start below the dashboard header", async () => {
    // The page area is 100–700 in the window; the dashboard header ends at 160; the settings sit at
    // 300 (the page is scrolled to its top, so the header and the variables bar are above them).
    let asideTop = 300;
    const real = Element.prototype.getBoundingClientRect;
    vi.spyOn(Element.prototype, "getBoundingClientRect").mockImplementation(function (this: Element) {
      if (this.matches("[data-monitoring-page]")) return rect(100, 700);
      if (this.matches("[data-monitoring-page] > section > header")) return rect(100, 160);
      if (this.matches('aside[aria-label="Panel settings"]')) return rect(asideTop, asideTop + 200);
      return real.call(this);
    });
    await openSettings();
    const aside = settings();
    // From below the header to the bottom of the page area (not the window): Discard and Save, in
    // the header, stay in view, and the last line is never under the status bar.
    await waitFor(() => expect(aside.style.getPropertyValue("--sheet-top")).toBe("60px"));
    expect(aside.style.getPropertyValue("--sheet-h")).toBe("400px");
    expect(screen.getByRole("button", { name: "Save dashboard" })).toBeTruthy();
    // Scrolled until the settings meet the header: the sheet grows to reach the page's bottom.
    asideTop = 160;
    const page = document.querySelector("[data-monitoring-page]") as HTMLElement;
    act(() => { fireEvent.scroll(page); });
    // Placed again on the next frame.
    await waitFor(() => expect(aside.style.getPropertyValue("--sheet-h")).toBe("540px"));
    notBody();
    // The settings overlay is one state (the grid frame's query, which every viewport under 960 px
    // meets), drawn as this sheet.
    const css = readFileSync(join(process.cwd(), "src", "monitoring", "dashboards", "editor", "SidePanel.module.css"), "utf8");
    const overlay = css.slice(css.indexOf("@container (max-width: 933px)"));
    expect(overlay).toMatch(/top: var\(--sheet-top/);
    expect(overlay).toMatch(/height: var\(--sheet-h/);
    // The wide column keeps its own limits.
    expect(css.slice(0, css.indexOf("@container"))).not.toMatch(/var\(--sheet-/);
    expect(css).not.toMatch(/@media \(max-width: 959px\)/);
  });
});

describe("Panel settings width", () => {
  // jsdom lays nothing out: the rules that keep the query box inside the sheet are checked as
  // written (the browser confirms the box ends inside the column at 1280 and 700 px).
  const css = readFileSync(join(process.cwd(), "src", "monitoring", "dashboards", "editor", "SidePanel.module.css"), "utf8");
  const rule = (selector: string) => {
    const at = css.search(new RegExp(`(^|\n)${selector.replace(".", "\.")} \{`));
    expect(at, selector).toBeGreaterThanOrEqual(0);
    return css.slice(at, css.indexOf("}", at));
  };

  it("the query box and the fields around it never grow past the sheet", () => {
    for (const selector of [".code", ".input,\n.select,\n.source"]) {
      const r = selector.startsWith(".code") ? rule(".code") : css.slice(css.indexOf(selector), css.indexOf("}", css.indexOf(selector)));
      expect(r, selector).toMatch(/box-sizing: border-box/);
      expect(r, selector).toMatch(/min-width: 0/);
      expect(r, selector).toMatch(/width: 100%/);
    }
    for (const selector of [".rows", ".queries", ".query", ".run"]) expect(rule(selector), selector).toMatch(/min-width: 0/);
  });
});

describe("Split by in the Query tab", () => {
  const withLabels = () => installFakeMonitoringApi({
    projects: [linkedProject("p1", "Shop", "s1")],
    dashboards: { d1: seedDashboard("d1", SHOP, spec("API", [panel("p-1", "Requests", "rate(http_total[5m])", { x: 0, y: 0, w: 8, h: 8 })])) },
    queryAnswers: { "rate(http_total[5m])": ok },
    labelValues: { "p1|__names__": ["__name__", "job", "route", "pod", "id"] },
  }, async () => json([]));

  it("a chip writes the by clause and the legend, a second click takes it off", async () => {
    const { user } = await openSettings(withLabels());
    const row = await within(settings()).findByRole("group", { name: "Query A split by" });
    // Well-known labels first; `id` (one value per object) and `__name__` are never chips.
    await waitFor(() => expect(within(row).getAllByRole("button").map((b) => b.textContent)).toEqual(["pod", "job", "route"]));
    await user.click(within(row).getByRole("button", { name: "route" }));
    expect(draftPanel("p-1").queries[0]).toMatchObject({ expr: "sum by (route) (rate(http_total[5m]))", legend: "{{route}}" });
    expect(within(row).getByRole("button", { name: "route" }).getAttribute("aria-pressed")).toBe("true");
    await user.click(within(row).getByRole("button", { name: "pod" }));
    expect(draftPanel("p-1").queries[0]).toMatchObject({ expr: "sum by (pod) (rate(http_total[5m]))", legend: "{{pod}}" });
    await user.click(within(row).getByRole("button", { name: "pod" }));
    expect(draftPanel("p-1").queries[0]).toMatchObject({ expr: "sum(rate(http_total[5m]))", legend: "" });
  });

  it("a query it cannot rewrite says so and keeps the PromQL", async () => {
    const api = installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { d1: seedDashboard("d1", SHOP, spec("API", [panel("p-1", "Ratio", "a / b", { x: 0, y: 0, w: 8, h: 8 })])) },
      queryAnswers: { "a / b": ok },
    }, async () => json([]));
    await openSettings(api);
    expect(within(settings()).getByText(/too custom to split here/)).toBeTruthy();
    expect(within(settings()).queryByRole("group", { name: /split by/ })).toBeNull();
  });

  it("does not rewrite a query that groups by two labels", async () => {
    const q = "sum by (pod, job) (rate(http_total[5m]))";
    const api = installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { d1: seedDashboard("d1", SHOP, spec("API", [panel("p-1", "Requests", q, { x: 0, y: 0, w: 8, h: 8 })])) },
      queryAnswers: { [q]: ok },
      labelValues: { "p1|__names__": ["__name__", "job", "route", "pod"] },
    }, async () => json([]));
    const { user } = await openSettings(api);
    const row = await within(settings()).findByRole("group", { name: "Query A split by" });
    expect(within(row).getByText(/groups by several labels/)).toBeTruthy();
    await waitFor(() => expect(within(row).getAllByRole("button").length).toBeGreaterThan(0));
    for (const b of within(row).getAllByRole("button")) { expect((b as HTMLButtonElement).disabled).toBe(true); await user.click(b); }
    expect(draftPanel("p-1").queries[0].expr).toBe(q);
  });

  it("the legend keeps its own words only when they name the split", () => {
    expect(legendAfterSplit("", "pod")).toBe("{{pod}}");
    expect(legendAfterSplit("CPU", "pod")).toBe("{{pod}}");
    expect(legendAfterSplit("{{job}}", "pod")).toBe("{{pod}}");
    expect(legendAfterSplit("{{pod}}", "pod")).toBe("{{pod}}");
    expect(legendAfterSplit("{{pod}}", null)).toBe("");
    expect(legendAfterSplit("CPU", null)).toBe("CPU");
  });
});
