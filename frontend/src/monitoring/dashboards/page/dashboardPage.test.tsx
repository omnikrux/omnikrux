import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { focusManager, onlineManager } from "@tanstack/react-query";
import type { QueryRequest } from "../../api/types";
import type { GroupOut } from "../../api/types";
import { readRecent, recordRecent } from "../../home/recent";
import { installFakeMonitoringApi, type FakeMonitoringApi } from "../../test/fakeMonitoringApi";
import { gate, intercept, linkedProject, panel, seedDashboard, serverFailure, spec, variable } from "../../test/dashboardSeeds";
import { renderMonitoringApp, tabsWith } from "../../test/renderMonitoringApp";
import type { ReadyMadeOut, ReadyUpdateOut } from "../api";
import { rangeWords } from "../time";
import { editSessions } from "../editor/useDashboardEditor";
import { writeDraft } from "../drafts/draftStore";

// The chart chunk as a stub: it prints how many series it was given.
vi.mock("../../charts", async () => {
  const { createElement } = await import("react");
  // Focusable, like a table header or a log line in the real charts.
  return { default: ({ data }: { data: { series: unknown[] } }) => createElement("button", { type: "button" }, `chart ${data.series.length}`) };
});

beforeEach(() => { localStorage.clear(); editSessions.clear(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const fallback = async () => json([]);
const REFUSED = "Can't reach Prometheus: the connection was refused. Check the address and that the tool is running.";
const SHOP = { kind: "project" as const, id: "p1", name: "Shop" };
const ok = { result_type: "matrix" as const, series: [{ labels: { job: "api" }, points: [[1, 1]] as [number, number][] }] };

const batches = (api: FakeMonitoringApi) =>
  api.requests.filter((r) => r.url === "/api/monitoring/query/batch").map((r) => (r.body as { queries: QueryRequest[] }).queries);

function shop(extra: Parameters<typeof installFakeMonitoringApi>[0] = {}) {
  const doc = spec("API latency", [panel("p-1", "Requests", "up")]);
  return installFakeMonitoringApi({
    projects: [linkedProject("p1", "Shop", "s1")],
    dashboards: { d1: seedDashboard("d1", SHOP, doc) },
    queryAnswers: { up: ok },
    ...extra,
  }, fallback);
}

const notBody = () => expect(document.activeElement).not.toBe(document.body);

describe("Dashboard page", () => {
  it("opens with focus on the title and records it as recent", async () => {
    const user = userEvent.setup();
    shop();
    renderMonitoringApp();
    const find = await screen.findByRole("combobox", { name: "Find anything" });
    await user.click(find);
    await user.type(find, "API lat");
    await user.click(await screen.findByRole("option", { name: /API latency/ }));
    const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    expect(readRecent()[0]).toMatchObject({ kind: "dashboard", id: "d1" });
    // The tab is named after the dashboard; the crumb names and opens its owner.
    expect(screen.getAllByRole("tab").some((t) => t.textContent?.includes("API latency"))).toBe(true);
    expect(await screen.findByText("chart 1")).toBeTruthy();
    await user.click(screen.getByRole("link", { name: "Shop" }));
    expect(await screen.findByRole("heading", { name: "Shop" })).toBeTruthy();
  });

  it("Home's Recently opened opens the dashboard itself", async () => {
    const user = userEvent.setup();
    shop();
    recordRecent({ kind: "dashboard", id: "d1" }, 1);
    renderMonitoringApp();
    const section = await screen.findByRole("region", { name: "Recently opened" });
    await user.click(within(section).getByRole("button", { name: /API latency/ }));
    expect(await screen.findByRole("heading", { level: 1, name: "API latency" })).toBeTruthy();
  });

  it("suggestions are read only while editing with the column or Add panel open", async () => {
    const user = userEvent.setup();
    const api = shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    expect(await screen.findByText("chart 1")).toBeTruthy();
    const catalogReads = () => api.requests.filter((r) => r.url.includes("/catalog")).length;
    const queries = () => batches(api).flat().map((q) => q.query);
    // Viewing: no catalog read, no previews; only the dashboard's own panel runs.
    expect(catalogReads()).toBe(0);
    expect(queries().every((q) => q === "up")).toBe(true);
    // Editing a dashboard with panels: the column starts closed, and still nothing is read.
    await user.keyboard("e");
    await screen.findByRole("button", { name: "Save dashboard" });
    const toggle = screen.getByRole("button", { name: "Suggestions" });
    expect(toggle.getAttribute("aria-pressed")).toBe("false");
    await new Promise((r) => setTimeout(r, 300));
    expect(catalogReads()).toBe(0);
    // The Suggestions button opens the column: now they are read.
    await user.click(toggle);
    expect(screen.getByRole("complementary", { name: "Suggestions" })).toBeTruthy();
    await waitFor(() => expect(catalogReads()).toBe(1));
    notBody();
  });

  it("header tabs, time, refresh and edit by key", async () => {
    const user = userEvent.setup();
    const api = shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    expect(await screen.findByText("chart 1")).toBeTruthy();

    const views = screen.getByRole("tablist", { name: "Dashboard views" });
    expect(within(views).getAllByRole("tab").map((t) => [t.textContent, t.getAttribute("aria-keyshortcuts")]))
      .toEqual([["Dashboard", "1"], ["JSON", "2"], ["Versions", "3"]]);
    await user.keyboard("2");
    const jsonTab = within(views).getByRole("tab", { name: "JSON" });
    expect(jsonTab.getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(jsonTab);
    expect(screen.getByLabelText("Dashboard JSON").textContent).toContain('"title": "API latency"');
    await user.keyboard("1");
    expect(within(views).getByRole("tab", { name: "Dashboard" }).getAttribute("aria-selected")).toBe("true");
    notBody();

    await user.keyboard("t");
    const menu = screen.getByRole("menu", { name: "Time range" });
    expect(within(menu).getAllByRole("menuitemradio")).toHaveLength(10);
    const checked = within(menu).getByRole("menuitemradio", { name: "Last 6 hours" });
    expect(checked.getAttribute("aria-checked")).toBe("true");
    expect(menu.contains(document.activeElement)).toBe(true);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu", { name: "Time range" })).toBeNull();
    const time = screen.getByRole("button", { name: "Last 6 hours" });
    expect(document.activeElement).toBe(time);
    // A second click on the button closes the menu instead of reopening it.
    await user.click(time);
    expect(screen.getByRole("menu", { name: "Time range" })).toBeTruthy();
    await user.click(time);
    expect(screen.queryByRole("menu", { name: "Time range" })).toBeNull();
    expect(document.activeElement).toBe(time);
    expect(time.getAttribute("aria-keyshortcuts")).toBe("t");

    const before = batches(api).length;
    await user.keyboard("r");
    await waitFor(() => expect(batches(api).length).toBe(before + 1));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Refresh now" }));
    await new Promise((r) => setTimeout(r, 30));
    expect(batches(api).length).toBe(before + 1);

    // `e` enters edit mode: Edit gives way to Save dashboard, and the keyboard goes to the first panel.
    await user.keyboard("e");
    expect(screen.getByRole("button", { name: "Save dashboard" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    notBody();
  });

  it("picking a time range replaces the view and re-runs panels", async () => {
    const user = userEvent.setup();
    const api = shop();
    const { current } = renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    const first = batches(api)[0][0];
    expect((first.end as number) - (first.start as number)).toBeGreaterThanOrEqual(6 * 3600);

    await user.click(screen.getByRole("button", { name: "Last 6 hours" }));
    await user.click(screen.getByRole("menuitemradio", { name: "Last 1 hour" }));
    expect(current().tabs[0].view).toMatchObject({ page: "dashboard", id: "d1", time: { from: "now-1h", to: "now" } });
    expect(current().tabs[0].back).toEqual([]);
    await waitFor(() => expect(batches(api).length).toBe(2));
    const next = batches(api)[1][0];
    expect((next.end as number) - (next.start as number)).toBeLessThan(2 * 3600);
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Last 1 hour" }));
  });

  it("the custom form shows its formats up front", async () => {
    const user = userEvent.setup();
    shop();
    const { current } = renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await user.click(await screen.findByRole("button", { name: "Last 6 hours" }));
    await user.click(screen.getByRole("menuitem", { name: "Custom range…" }));
    // Before any error, once.
    expect(screen.getAllByText("Use now, now-6h, now-7d, or a local time like 2026-11-25 10:00.")).toHaveLength(1);
    const from = screen.getByLabelText("From");
    await user.clear(from);
    await user.type(from, "2026-11-25 10:00");
    const to = screen.getByLabelText("To");
    await user.clear(to);
    await user.type(to, "2026-11-25 12:00");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    const view = current().tabs[0].view as { time: { from: string; to: string } };
    expect(view.time.from).toBe(new Date(2026, 10, 25, 10, 0).toISOString().replace(/\.\d{3}Z$/, "Z"));
    expect(view.time.to).toBe(new Date(2026, 10, 25, 12, 0).toISOString().replace(/\.\d{3}Z$/, "Z"));
    notBody();
  });

  it("a range change dims the old result until the new one arrives", async () => {
    const user = userEvent.setup();
    shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    const panelEl = () => document.querySelector<HTMLElement>('[data-panel-id="p-1"]')!;
    expect(panelEl().dataset.stale).toBeUndefined();

    const held = gate();
    intercept((url, pass) => (url === "/api/monitoring/query/batch" ? held.opened.then(pass) : null));
    await user.click(screen.getByRole("button", { name: "Last 6 hours" }));
    await user.click(screen.getByRole("menuitemradio", { name: "Last 7 days" }));
    // The last result stays, dimmed, and is marked as on its way; never read as current.
    await waitFor(() => expect(panelEl().dataset.stale).toBe("true"));
    expect(panelEl().getAttribute("aria-busy")).toBe("true");
    expect(within(panelEl()).getByText("chart 1")).toBeTruthy();
    expect(panelEl().querySelector('[class*="progress"]')).not.toBeNull();
    act(() => held.open());
    await waitFor(() => expect(panelEl().dataset.stale).toBeUndefined());
    expect(panelEl().getAttribute("aria-busy")).toBeNull();
    expect(panelEl().querySelector('[class*="progress"]')).toBeNull();
    notBody();
  });

  it("moving a custom window of the same length dims the old result, and a plain refresh doesn't", async () => {
    const user = userEvent.setup();
    shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", time: { from: "2026-11-24T10:00:00Z", to: "2026-11-24T12:00:00Z" } }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    const panelEl = () => document.querySelector<HTMLElement>('[data-panel-id="p-1"]')!;
    const held = gate();
    intercept((url, pass) => (url === "/api/monitoring/query/batch" ? held.opened.then(pass) : null));
    await user.click(screen.getByRole("button", { name: rangeWords({ from: "2026-11-24T10:00:00Z", to: "2026-11-24T12:00:00Z" }, Math.floor(Date.now() / 1000)) }));
    await user.click(screen.getByRole("menuitem", { name: "Custom range…" }));
    const from = screen.getByLabelText("From");
    await user.clear(from);
    await user.type(from, "2026-11-25T10:00:00Z");
    const to = screen.getByLabelText("To");
    await user.clear(to);
    await user.type(to, "2026-11-25T12:00:00Z");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    await waitFor(() => expect(panelEl().dataset.stale).toBe("true"));
    expect(panelEl().getAttribute("aria-busy")).toBe("true");
    act(() => held.open());
    await waitFor(() => expect(panelEl().dataset.stale).toBeUndefined());
  });

  it("a plain refresh of a relative range never dims", async () => {
    const user = userEvent.setup();
    shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    const panelEl = () => document.querySelector<HTMLElement>('[data-panel-id="p-1"]')!;
    const held = gate();
    intercept((url, pass) => (url === "/api/monitoring/query/batch" ? held.opened.then(pass) : null));
    await user.click(screen.getByRole("button", { name: "Refresh now" }));
    await new Promise((r) => setTimeout(r, 30));
    expect(panelEl().dataset.stale).toBeUndefined();
    expect(panelEl().getAttribute("aria-busy")).toBeNull();
    act(() => held.open());
  });

  it("a custom range checks its fields and keeps the menu open", async () => {
    const user = userEvent.setup();
    shop();
    const { current } = renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await user.click(await screen.findByRole("button", { name: "Last 6 hours" }));
    await user.click(screen.getByRole("menuitem", { name: "Custom range…" }));
    const from = screen.getByLabelText("From") as HTMLInputElement;
    expect(from.placeholder).toBe("now-6h");
    expect((screen.getByLabelText("To") as HTMLInputElement).placeholder).toBe("now");
    await user.clear(from);
    await user.type(from, "yesterday");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    // The problem says what is wrong; the formats, said up front, are said once (R42).
    expect(screen.getAllByText("Use now, now-6h, now-7d, or a local time like 2026-11-25 10:00.")).toHaveLength(1);
    expect(screen.getByText(`"yesterday" isn't a time OmniKrux reads.`)).toBeTruthy();
    expect(from.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getByRole("menu", { name: "Time range" })).toBeTruthy();
    await user.clear(from);
    await user.type(from, "now-2h");
    await user.click(screen.getByRole("button", { name: "Apply" }));
    expect(current().tabs[0].view).toMatchObject({ time: { from: "now-2h", to: "now" } });
    expect(screen.queryByRole("menu", { name: "Time range" })).toBeNull();
    notBody();
  });

  it("each panel shows its own state", async () => {
    const doc = spec("Mixed", [
      panel("a", "Answer", "up", { x: 0, y: 0, w: 6 }),
      panel("b", "Quiet", "nothing", { x: 6, y: 0, w: 6 }),
      panel("c", "Far", "far", { x: 12, y: 0, w: 6 }),
      panel("d", "Broken", "bad{", { x: 18, y: 0, w: 6 }),
    ]);
    installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { d1: seedDashboard("d1", SHOP, doc) },
      queryAnswers: {
        up: ok,
        nothing: { result_type: "matrix", series: [] },
        far: { error: { code: "unreachable", message: REFUSED }, status: 502 },
        "bad{": { error: { code: "bad_query", message: "parse error: unexpected end of input" }, status: 400 },
      },
    }, fallback);
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const region = async (name: string) => within(await screen.findByRole("region", { name }));
    expect(await (await region("Answer")).findByText("chart 1")).toBeTruthy();
    expect(await (await region("Quiet")).findByText("No data in this time range.")).toBeTruthy();
    const far = await region("Far");
    expect(await far.findByRole("heading", { name: "Source unreachable" })).toBeTruthy();
    expect(far.getByText(REFUSED)).toBeTruthy();
    expect(far.getByRole("button", { name: "Try again" })).toBeTruthy();
    const broken = await region("Broken");
    expect(await broken.findByRole("heading", { name: "Query error" })).toBeTruthy();
    expect(broken.getByText("parse error: unexpected end of input")).toBeTruthy();
    expect(screen.getByText(/^Read \d\d:\d\d:\d\d$/)).toBeTruthy();
  });

  it("a failed refresh replaces the chart with the reason", async () => {
    const user = userEvent.setup();
    const api = shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    api.state.queryAnswers.up = { error: { code: "unreachable", message: REFUSED }, status: 502 };
    await user.click(screen.getByRole("button", { name: "Refresh now" }));
    expect(await screen.findByRole("heading", { name: "Source unreachable" })).toBeTruthy();
    expect(screen.queryByText("chart 1")).toBeNull();
    expect(screen.getByText(REFUSED)).toBeTruthy();
    // Try again runs it once more.
    api.state.queryAnswers.up = ok;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("chart 1")).toBeTruthy();
    notBody();
  });

  it("auto-refresh reads a new window on each tick, not while the page is hidden", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      const api = shop();
      renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", refresh: "10s" }) });
      expect(await screen.findByText("chart 1")).toBeTruthy();
      expect((screen.getByRole("combobox", { name: "Auto-refresh" }) as HTMLSelectElement).value).toBe("10s");
      const first = batches(api).length;
      act(() => { vi.advanceTimersByTime(10_000); });
      await waitFor(() => expect(batches(api).length).toBe(first + 1));
      expect(screen.getByText("chart 1")).toBeTruthy();
      const hidden = vi.spyOn(document, "visibilityState", "get").mockReturnValue("hidden");
      act(() => { vi.advanceTimersByTime(30_000); });
      await new Promise((r) => setTimeout(r, 30));
      expect(batches(api).length).toBe(first + 1);
      hidden.mockRestore();
    } finally {
      vi.useRealTimers();
    }
  });

  it("a panel that fails while its chart has the keyboard hands it to the panel's title", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      const api = shop();
      renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", refresh: "10s" }) });
      const chart = await screen.findByRole("button", { name: "chart 1" });
      chart.focus();
      api.state.queryAnswers.up = { error: { code: "unreachable", message: REFUSED }, status: 502 };
      act(() => { vi.advanceTimersByTime(10_000); });
      expect(await screen.findByRole("heading", { name: "Source unreachable" })).toBeTruthy();
      expect(document.activeElement).toBe(screen.getByRole("heading", { level: 2, name: "Requests" }));
    } finally {
      vi.useRealTimers();
    }
  });

  it("focusing the window never sends the old window again", async () => {
    const api = shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    const sent = batches(api).length;
    act(() => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
      onlineManager.setOnline(false);
      onlineManager.setOnline(true);
      window.dispatchEvent(new Event("focus"));
    });
    await new Promise((r) => setTimeout(r, 30));
    // Other reads (the tree, the dashboard) may refresh on focus; a panel's fixed window never does.
    expect(batches(api).length).toBe(sent);
    focusManager.setFocused(undefined);
  });

  it("with auto-refresh on, focusing the window after a missed tick reads a new window", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      const api = shop();
      renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", refresh: "10s" }) });
      expect(await screen.findByText("chart 1")).toBeTruthy();
      const first = batches(api)[0][0];
      const later = Date.now() + 61_000;
      const clock = vi.spyOn(Date, "now").mockReturnValue(later);
      act(() => { focusManager.setFocused(true); window.dispatchEvent(new Event("focus")); });
      await waitFor(() => expect(batches(api).length).toBe(2));
      expect(batches(api)[1][0].start).toBeGreaterThan(first.start as number);
      clock.mockRestore();
      focusManager.setFocused(undefined);
    } finally {
      vi.useRealTimers();
    }
  });

  it("while panels load the page says Updating…, then when they were read", async () => {
    const user = userEvent.setup();
    shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    expect(screen.getByText(/^Read \d\d:\d\d:\d\d$/)).toBeTruthy();
    const held = gate();
    intercept((url, pass) => (url.endsWith("/query/batch") ? held.opened.then(pass) : null));
    await user.click(screen.getByRole("button", { name: "Refresh now" }));
    expect(await screen.findByText("Updating…")).toBeTruthy();
    held.open();
    expect(await screen.findByText(/^Read \d\d:\d\d:\d\d$/)).toBeTruthy();
  });

  it("a project that can't be read says why, and Try again reads it", async () => {
    const user = userEvent.setup();
    shop();
    let broken = true;
    intercept((url) => (broken && url === "/api/monitoring/projects/p1"
      ? Promise.resolve(new Response(JSON.stringify({ detail: "The project couldn't be read." }), { status: 500 }))
      : null));
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect((await screen.findByRole("alert")).textContent).toContain("The project couldn't be read.");
    expect(screen.queryByText("Loading…")).toBeNull();
    expect(screen.queryByRole("region", { name: "Requests" })).toBeNull();
    broken = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("chart 1")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
    notBody();
  });

  it("an owner read that fails while the keyboard is on Suggestions keeps the keyboard on the page", async () => {
    const user = userEvent.setup();
    shop();
    const held = gate();
    intercept((url) => (url === "/api/monitoring/projects/p1"
      ? held.opened.then(() => new Response(JSON.stringify({ detail: "The project couldn't be read." }), { status: 500 }))
      : null));
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    await user.keyboard("e");
    const toggle = await screen.findByRole("button", { name: "Suggestions" });
    toggle.focus();
    expect(document.activeElement).toBe(toggle);
    // The read fails: Suggestions goes with the rail, and the keyboard lands on the title, not <body>.
    await act(async () => { held.open(); await held.opened; });
    expect((await screen.findByRole("alert")).textContent).toContain("The project couldn't be read.");
    expect(screen.queryByRole("button", { name: "Suggestions" })).toBeNull();
    notBody();
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1, name: "API latency" }));
  });

  it("a group whose projects can't be read says why, and Try again reads them", async () => {
    const user = userEvent.setup();
    const g: GroupOut = { id: "g1", name: "Everything", project_ids: ["p1", "p2"], created_at: "", updated_at: "" };
    installFakeMonitoringApi({
      projects: [linkedProject("p1", "Dev", "s1"), linkedProject("p2", "Stage", "s1")],
      groups: [g],
      dashboards: { d1: seedDashboard("d1", { kind: "group", id: "g1", name: "Everything" }, spec("Fleet", [panel("p-1", "Up", "up")])) },
      queryAnswers: { up: ok },
    }, fallback);
    let broken = true;
    intercept((url) => (broken && url === "/api/monitoring/projects"
      ? Promise.resolve(new Response(JSON.stringify({ detail: "The projects couldn't be read." }), { status: 500 }))
      : null));
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect((await screen.findByRole("alert")).textContent).toContain("The projects couldn't be read.");
    expect(screen.queryByRole("button", { name: /^Projects:/ })).toBeNull();
    expect(screen.queryByText("Loading…")).toBeNull();
    broken = false;
    await user.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("chart 2")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Projects: All" })).toBeTruthy();
    notBody();
  });

  it("a group dashboard runs per project and narrows by Projects", async () => {
    const user = userEvent.setup();
    const g: GroupOut = { id: "g1", name: "Everything", project_ids: ["p1", "p2"], created_at: "", updated_at: "" };
    const api = installFakeMonitoringApi({
      projects: [linkedProject("p1", "Dev", "s1"), linkedProject("p2", "Stage", "s1")],
      groups: [g],
      dashboards: { d1: seedDashboard("d1", { kind: "group", id: "g1", name: "Everything" }, spec("Fleet", [panel("p-1", "Up", "up")])) },
      queryAnswers: { up: ok },
    }, fallback);
    const { current } = renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await waitFor(() => expect(batches(api).length).toBe(1));
    expect(batches(api)[0].map((q) => q.project_id)).toEqual(["p1", "p2"]);
    expect(await screen.findByText("chart 2")).toBeTruthy();

    await user.click(screen.getByRole("button", { name: "Projects: All" }));
    await user.click(screen.getByRole("checkbox", { name: "Stage" }));
    await waitFor(() => expect(batches(api).length).toBe(2));
    expect(batches(api)[1].map((q) => q.project_id)).toEqual(["p1"]);
    expect(current().tabs[0].view).toMatchObject({ vars: { __projects: ["p1"] } });
    expect(screen.getByRole("button", { name: "Projects: Dev" })).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByRole("checkbox", { name: "Stage" }));
  });

  it("ready-made views offer Copy to edit and show their notes", async () => {
    const user = userEvent.setup();
    const id = "ready:p1:pods";
    const ready: ReadyMadeOut = {
      key: "pods", id, title: "Pod health", description: "Pods", missing: [], checked: true, check_message: null, source_name: null,
      notes: ["Restarts need kube-state-metrics; this Prometheus doesn't have it."],
    };
    const api = installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { [id]: seedDashboard(id, SHOP, spec("Pod health", [panel("p-1", "Pods", "up")]), true) },
      readyMade: { p1: [ready] },
      queryAnswers: { up: ok },
    }, fallback);
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id }) });
    expect(await screen.findByRole("heading", { level: 1, name: "Pod health" })).toBeTruthy();
    // The page's own mark (the tree, open to the project, has its Ready-made heading too).
    expect(within(document.querySelector("[data-monitoring-page]") as HTMLElement).getByText("Ready-made")).toBeTruthy();
    expect(screen.getByText("Ready-made views are generated from what Shop's Prometheus has. Copy one to change it.")).toBeTruthy();
    expect(await screen.findByText(ready.notes[0])).toBeTruthy();
    expect(screen.getByRole("button", { name: "Copy to edit" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    expect(within(screen.getByRole("tablist", { name: "Dashboard views" })).getAllByRole("tab").map((t) => t.textContent))
      .toEqual(["Dashboard", "JSON"]);
    await user.click(screen.getByRole("button", { name: "More actions" }));
    expect(screen.getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Copy dashboard…", "Export as JSON"]);
    await user.keyboard("{Escape}");
    notBody();
    expect(api.requests.some((r) => r.url.includes("/versions"))).toBe(false);
  });

  it("the menu offers to import a dashboard into this owner", async () => {
    shop();
    const user = userEvent.setup();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await screen.findByRole("heading", { level: 1 });
    await user.click(await screen.findByRole("button", { name: "More actions" }));
    expect(screen.getByRole("menuitem", { name: "Import a dashboard into Shop…" })).toBeTruthy();
    expect(screen.queryByRole("menuitem", { name: "Import into Shop…" })).toBeNull();
    await user.keyboard("{Escape}");
    notBody();
  });

  it("the Logs overview says it comes from Loki, not Prometheus", async () => {
    const id = "ready:p1:logs";
    const ready: ReadyMadeOut = { key: "logs", id, title: "Logs overview", description: "Logs", missing: [], checked: true, check_message: null, source_name: null, notes: [] };
    installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { [id]: seedDashboard(id, SHOP, spec("Logs overview", [panel("p-1", "Pods", "up")]), true) },
      readyMade: { p1: [ready] },
      queryAnswers: { up: ok },
    }, fallback);
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id }) });
    expect(await screen.findByText("Ready-made views are generated from what Shop's Loki has. Copy one to change it.")).toBeTruthy();
  });

  it("Copy to edit on a ready-made view's JSON tab copies it, like the header's", async () => {
    const user = userEvent.setup();
    const id = "ready:p1:pods";
    const ready: ReadyMadeOut = { key: "pods", id, title: "Pod health", description: "Pods", missing: [], checked: true, check_message: null, source_name: null, notes: [] };
    const api = installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { [id]: seedDashboard(id, SHOP, spec("Pod health", [panel("p-1", "Pods", "up")]), true) },
      readyMade: { p1: [ready] },
      queryAnswers: { up: ok },
    }, fallback);
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id }) });
    await screen.findByRole("heading", { level: 1, name: "Pod health" });
    await user.click(within(screen.getByRole("tablist", { name: "Dashboard views" })).getByRole("tab", { name: "JSON" }));
    const copy = within(screen.getByRole("tabpanel")).getByRole("button", { name: "Copy to edit" });
    expect(copy.getAttribute("aria-disabled")).toBeNull();
    await user.click(copy);
    await waitFor(() => expect(api.requests.filter((r) => r.method === "POST" && r.url === "/api/monitoring/dashboards/copy")).toHaveLength(1));
    expect(api.requests.find((r) => r.url === "/api/monitoring/dashboards/copy")?.body).toEqual({ from_id: id, owner_kind: "project", owner_id: "p1" });
    expect(await screen.findByText('Copied "Pod health". Changes go to your copy.')).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save dashboard" })).toBeTruthy();
    notBody();
  });

  it("a re-read that fails on focus keeps the page and edit mode, and says so in place", async () => {
    const user = userEvent.setup();
    shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    await screen.findByText("chart 1");
    await user.keyboard("e");
    await screen.findByRole("button", { name: "Save dashboard" });
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    const tile = document.activeElement;
    let broken = true;
    intercept((url) => (broken && url === "/api/monitoring/dashboards/d1"
      ? Promise.resolve(new Response(JSON.stringify({ detail: { code: "unavailable", message: "The console's database didn't answer. Try again." } }), { status: 503 }))
      : null));
    act(() => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
    });
    const notice = await screen.findByRole("alert");
    expect(notice.textContent).toBe("Couldn't read this dashboard again, so it shows as last read. The console's database didn't answer. Try again.Try again");
    // The page, its edit session and the keyboard stay where they were.
    expect(screen.getByText("Editing")).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1, name: "API latency" })).toBeTruthy();
    expect(document.activeElement).toBe(tile);
    focusManager.setFocused(undefined);
    // Try again reads it; the notice and its button go, and the keyboard doesn't fall to <body>.
    broken = false;
    const again = within(notice).getByRole("button", { name: "Try again" });
    again.focus();
    await user.click(again);
    await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
    expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1, name: "API latency" }));
    expect(screen.getByText("Editing")).toBeTruthy();
  });

  it("a dashboard that can't be read at all offers Try again with the keyboard", async () => {
    const user = userEvent.setup();
    shop();
    let broken = true;
    intercept((url) => (broken && url === "/api/monitoring/dashboards/d1"
      ? Promise.resolve(new Response(JSON.stringify({ detail: { code: "unavailable", message: "The console's database didn't answer. Try again." } }), { status: 503 }))
      : null));
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect((await screen.findByRole("alert")).textContent).toBe("The console's database didn't answer. Try again.");
    const again = screen.getByRole("button", { name: "Try again" });
    await waitFor(() => expect(document.activeElement).toBe(again));
    broken = false;
    await user.click(again);
    const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
    await waitFor(() => expect(document.activeElement).toBe(title));
  });

  it("a dashboard that no longer exists offers Go to Home", async () => {
    shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "gone" }) });
    expect(await screen.findByText("This dashboard no longer exists.")).toBeTruthy();
    const home = screen.getByRole("button", { name: "Go to Home" });
    await waitFor(() => expect(document.activeElement).toBe(home));
    fireEvent.click(home);
    expect(await screen.findByRole("heading", { name: "Monitoring" })).toBeTruthy();
  });
});

describe("Renaming in the header", () => {
  const puts = (api: FakeMonitoringApi) => api.requests.filter((r) => r.method === "PUT" && r.url === "/api/monitoring/dashboards/d1");
  const workspaceTab = () => within(screen.getByRole("tablist", { name: "Monitoring tabs" })).getAllByRole("tab")[0];

  async function opened() {
    const user = userEvent.setup();
    const api = shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    return { user, api, title };
  }

  it("the title is a field in edit mode and saves with the dashboard", async () => {
    const { user, api, title } = await opened();
    expect(within(title).queryByRole("textbox")).toBeNull();
    await user.keyboard("e");
    await screen.findByRole("button", { name: "Save dashboard" });
    const field = within(title).getByRole("textbox", { name: "Dashboard title" }) as HTMLInputElement;
    expect(field.value).toBe("API latency");
    expect(field.maxLength).toBe(120);
    await user.clear(field);
    await user.type(field, "Checkout latency");
    // Letters typed in the field are the field's: `e`, `t` and `r` did nothing else.
    expect(screen.queryByRole("menu", { name: "Time range" })).toBeNull();
    await user.keyboard("{Control>}s{/Control}");
    await waitFor(() => expect(puts(api)).toHaveLength(1));
    expect((puts(api)[0].body as { spec: { title: string } }).spec.title).toBe("Checkout latency");
    expect(await screen.findByRole("button", { name: "Edit" })).toBeTruthy();
    expect(screen.getByRole("heading", { level: 1, name: "Checkout latency" })).toBe(title);
    expect(within(title).queryByRole("textbox")).toBeNull();
    notBody();
  });

  it("Rename… opens edit mode on the title", async () => {
    const { user, title } = await opened();
    await user.click(screen.getByRole("button", { name: "More actions" }));
    const items = screen.getAllByRole("menuitem").map((m) => m.textContent);
    expect(items[0]).toBe("Rename…");
    await user.click(screen.getByRole("menuitem", { name: "Rename…" }));
    const field = await within(title).findByRole("textbox", { name: "Dashboard title" }) as HTMLInputElement;
    await waitFor(() => expect(document.activeElement).toBe(field));
    expect([field.selectionStart, field.selectionEnd]).toEqual([0, "API latency".length]);
    expect(screen.getByRole("button", { name: "Save dashboard" })).toBeTruthy();
    // Typing replaces the selected title.
    await user.keyboard("Orders");
    expect(field.value).toBe("Orders");
  });

  it("a blank title can't be saved", async () => {
    const { user, api, title } = await opened();
    await user.keyboard("e");
    await screen.findByRole("button", { name: "Save dashboard" });
    const field = within(title).getByRole("textbox", { name: "Dashboard title" });
    await user.clear(field);
    const problem = screen.getByText("Give the dashboard a title.");
    expect(field.getAttribute("aria-invalid")).toBe("true");
    expect(field.getAttribute("aria-describedby")).toBe(problem.id);
    await user.click(screen.getByRole("button", { name: "Save dashboard" }));
    // Refused like any invalid draft: still editing, and the reason is said.
    const alert = await screen.findByRole("alert");
    expect(alert.textContent).toContain("Use 1 to 120 characters");
    expect(screen.getByRole("button", { name: "Save dashboard" })).toBeTruthy();
    expect(puts(api).every((r) => (r.body as { spec: { title: string } }).spec.title === "")).toBe(true);
    // Typed again, the note goes.
    await user.type(field, "Orders");
    expect(screen.queryByText("Give the dashboard a title.")).toBeNull();
    notBody();
  });

  it("the tab label follows the title being edited", async () => {
    const { user, title } = await opened();
    expect(workspaceTab().textContent).toContain("API latency");
    await user.keyboard("e");
    await screen.findByRole("button", { name: "Save dashboard" });
    const field = within(title).getByRole("textbox", { name: "Dashboard title" });
    await user.clear(field);
    await user.type(field, "Orders");
    expect(workspaceTab().textContent).toContain("Orders");
    // Blank: the tab keeps the saved name.
    await user.clear(field);
    expect(workspaceTab().textContent).toContain("API latency");
    await user.type(field, "Orders");
    // Discarded: the saved name again.
    await user.click(screen.getByRole("button", { name: "Discard" }));
    await user.click(await screen.findByRole("button", { name: "Discard changes" }));
    await waitFor(() => expect(workspaceTab().textContent).toContain("API latency"));
    expect(workspaceTab().textContent).not.toContain("Orders");
    notBody();
  });
});

describe("Updated, refreshing and saving", () => {
  const two = (n: number) => String(n).padStart(2, "0");
  const clock = (ms: number) => { const d = new Date(ms); return `${two(d.getHours())}:${two(d.getMinutes())}:${two(d.getSeconds())}`; };

  it("Read moves after a variable change", async () => {
    const user = userEvent.setup();
    let now = new Date(2026, 10, 25, 10, 0, 0).getTime();
    vi.spyOn(Date, "now").mockImplementation(() => now);
    const doc = spec("Pods", [panel("p-1", "Restarts", 'up{namespace="$namespace"}')], [variable("namespace", "Namespace")]);
    installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { d1: seedDashboard("d1", SHOP, doc) },
      labelValues: { "p1|namespace": ["api", "web"] },
      queryAnswers: { 'up{namespace="api"}': ok, 'up{namespace="web"}': ok },
    }, fallback);
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText(`Read ${clock(now)}`)).toBeTruthy();
    now += 5000;
    await user.click(screen.getByRole("button", { name: "Namespace: api" }));
    await user.click(within(screen.getByRole("group", { name: "Namespace" })).getByRole("radio", { name: "web" }));
    expect(await screen.findByText(`Read ${clock(now)}`)).toBeTruthy();
  });

  it("a fixed range can't auto refresh", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      const api = shop();
      renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", refresh: "10s", time: { from: "2026-11-19T09:00:00Z", to: "2026-11-19T10:00:00Z" } }) });
      expect(await screen.findByText("chart 1")).toBeTruthy();
      const select = screen.getByRole("combobox", { name: "Auto-refresh" }) as HTMLSelectElement;
      expect(select.disabled).toBe(true);
      expect(select.title).toBe("A fixed time range doesn't change. Pick a range that ends now to refresh it.");
      expect(select.value).toBe("");
      const first = batches(api).length;
      act(() => { vi.advanceTimersByTime(60_000); });
      await new Promise((r) => setTimeout(r, 30));
      expect(batches(api).length).toBe(first);
    } finally {
      vi.useRealTimers();
    }
  });

  it("a range that ends now, or at a relative time, keeps its refresh select", async () => {
    shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", refresh: "10s", time: { from: "now-2h", to: "now-1h" } }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    const select = screen.getByRole("combobox", { name: "Auto-refresh" }) as HTMLSelectElement;
    expect(select.disabled).toBe(false);
    expect(select.title).toBe("");
  });

  it("save says Saved", async () => {
    const user = userEvent.setup();
    const api = shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    await user.keyboard("e");
    await screen.findByRole("button", { name: "Save dashboard" });
    expect(screen.queryByText('Saved "API latency".')).toBeNull();
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    await user.keyboard("{Control>}s{/Control}");
    await waitFor(() => expect(api.requests.some((r) => r.method === "PUT")).toBe(true));
    const note = await screen.findByText('Saved "API latency".');
    expect(note.closest('[role="status"]')).toBeTruthy();
    notBody();
    // It goes after 4 seconds.
    await waitFor(() => expect(screen.queryByText('Saved "API latency".')).toBeNull(), { timeout: 6000 });
  }, 10_000);

  it("a save whose alert rules could not be updated says so under the save", async () => {
    const user = userEvent.setup();
    shop();
    intercept((url, pass) => (url === "/api/monitoring/dashboards/d1" ? pass().then(async (r) => {
      if (r.status !== 200) return r;
      const body = await r.clone().json();
      return new Response(JSON.stringify(body.id === "d1" && body.version > 1 ? { ...body, alert_sync_failed: true } : body), { status: 200, headers: { "content-type": "application/json" } });
    }) : null));
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    await user.keyboard("e");
    await screen.findByRole("button", { name: "Save dashboard" });
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    await user.keyboard("{Control>}s{/Control}");
    expect(await screen.findByText('Saved "API latency". The alert rules could not be updated. They will retry.')).toBeTruthy();
  });
});

describe("The header's structure", () => {
  it("always wraps, and an offered draft's banner is its own row under the heading", async () => {
    const { readFileSync } = await import("node:fs");
    const read = (file: string) => readFileSync(`src/monitoring/dashboards/${file}`, "utf8");
    const css = read("page/DashboardPage.module.css");
    const drafts = read("drafts/Drafts.module.css");
    // No rule sets the header to nowrap (a full-row child would be squeezed into the title row).
    expect(css).not.toMatch(/\.header\s*\{[^}]*nowrap/);
    expect(css).not.toMatch(/\.controls\s*\{[^}]*nowrap/);
    expect(css).toMatch(/\.header\s*\{[^}]*flex-wrap:\s*wrap/);
    expect(css).toMatch(/\.titleProblem\s*\{[^}]*flex-basis:\s*100%/);
    expect(drafts).toMatch(/\.banner\s*\{[^}]*flex:\s*1 1 100%/);
    // The banner is a child of the header, after the heading and before the views.
    shop();
    writeDraft({ v: 1, dashboardId: "d1", baseVersion: 1, savedAt: 1, draft: spec("API latency", []), jsonText: null, writer: "w-other" });
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const banner = await screen.findByRole("region", { name: "Unsaved draft" });
    const header = banner.parentElement!;
    expect(header.tagName).toBe("HEADER");
    const kids = [...header.children];
    expect(kids[0].contains(screen.getByRole("heading", { level: 1 }))).toBe(true);
    expect(kids.indexOf(banner)).toBe(1);
    expect(kids[2].getAttribute("role")).toBe("tablist");
  });

  it("in edit mode the controls follow the title and the views take the next row, in drawing and keyboard order", async () => {
    // jsdom lays nothing out: the rules and the order are checked here; the browser measured two
    // rows at 1280 and 1440 px (title and controls, then the views).
    const { readFileSync } = await import("node:fs");
    const css = readFileSync("src/monitoring/dashboards/page/DashboardPage.module.css", "utf8");
    // From 1100 px the edit header is a grid: title and controls in the first row, the views (and
    // the title's problem) in rows of their own, and no CSS order to make drawing and keys disagree.
    const wide = css.slice(css.indexOf("@media (min-width: 1100px)"));
    expect(wide).toMatch(/\.header\[data-editing\]\s*\{[^}]*display:\s*grid/);
    expect(wide).toMatch(/\.header\[data-editing\] > \.controls\s*\{[^}]*grid-row:\s*1/);
    expect(css).not.toMatch(/(?<![\w-])order:/);
    // The wide controls' 6 px gap comes after the base rule, so it is the one used.
    expect(css.indexOf("@media (min-width: 1100px)")).toBeGreaterThan(css.search(/\n\.controls\s*\{/));
    const user = userEvent.setup();
    shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    const header = title.closest("header")!;
    const kids = () => [...header.children];
    // Viewing: heading, views, controls, as drawn.
    expect(kids()[1].getAttribute("role")).toBe("tablist");
    expect(header.hasAttribute("data-editing")).toBe(false);
    const views = screen.getByRole("tablist", { name: "Dashboard views" });
    await user.keyboard("e");
    const save = await screen.findByRole("button", { name: "Save dashboard" });
    notBody();
    expect(header.hasAttribute("data-editing")).toBe(true);
    // Editing: heading, controls, views. The views are not remounted.
    expect(kids()[1].contains(save)).toBe(true);
    expect(kids()[2]).toBe(views);
    expect(screen.getByRole("tablist", { name: "Dashboard views" })).toBe(views);
    // Tab goes from the title through the first row's controls, then to the views.
    screen.getByRole("textbox", { name: "Dashboard title" }).focus();
    const reached: Element[] = [];
    for (let i = 0; i < 12 && !views.contains(document.activeElement); i++) {
      await user.tab();
      notBody();
      reached.push(document.activeElement!);
    }
    expect(views.contains(document.activeElement)).toBe(true);
    expect(reached).toContain(save);
    expect(reached.indexOf(save)).toBeLessThan(reached.length - 1);
  });
});

describe("Copy to edit", () => {
  const ID = "ready:p1:pods";
  const ready: ReadyMadeOut = { key: "pods", id: ID, title: "Pod health", description: "Pods", missing: [], checked: true, check_message: null, source_name: null, notes: [] };
  const seedReady = () => installFakeMonitoringApi({
    projects: [linkedProject("p1", "Shop", "s1")],
    dashboards: { [ID]: seedDashboard(ID, SHOP, spec("Pod health", [panel("p-1", "Pods", 'up{namespace="$namespace"}')], [variable("namespace", "Namespace", { default: ["api"] })]), true) },
    readyMade: { p1: [ready] },
    labelValues: { "p1|namespace": ["api", "demo"] },
    queryAnswers: { 'up{namespace="api"}': ok, 'up{namespace="demo"}': ok },
  }, fallback);

  it("copy to edit opens at the top with the note in view", async () => {
    const user = userEvent.setup();
    const scrolled: unknown[] = [];
    const had = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView");
    Element.prototype.scrollIntoView = function (this: Element) { scrolled.push(this); };
    try {
      seedReady();
      renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: ID }) });
      await user.click(await screen.findByRole("button", { name: "Copy to edit" }));
      const note = await screen.findByText('Copied "Pod health". Changes go to your copy.');
      expect(note.closest('[role="status"]')).toBeTruthy();
      const heading = screen.getByRole("heading", { level: 1 });
      await waitFor(() => expect(document.activeElement).toBe(heading));
      expect(scrolled.some((el) => el instanceof HTMLElement && el.tagName === "SECTION")).toBe(true);
      expect(screen.getByRole("button", { name: "Save dashboard" })).toBeTruthy();
      notBody();
    } finally {
      if (had) Object.defineProperty(Element.prototype, "scrollIntoView", had);
      else delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });

  it("copy to edit keeps the chosen namespace", async () => {
    const user = userEvent.setup();
    const api = seedReady();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: ID, vars: { namespace: ["demo"] } }) });
    expect(await screen.findByRole("button", { name: "Namespace: demo" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Copy to edit" }));
    await waitFor(() => expect(api.requests.some((r) => r.url === "/api/monitoring/dashboards/copy")).toBe(true));
    expect(api.requests.find((r) => r.url === "/api/monitoring/dashboards/copy")?.body)
      .toEqual({ from_id: ID, owner_kind: "project", owner_id: "p1", defaults: { namespace: ["demo"] } });
    // The copy opens with demo chosen, not the document's own default.
    expect(await screen.findByText('Copied "Pod health". Changes go to your copy.')).toBeTruthy();
    expect(await screen.findByRole("button", { name: "Namespace: demo" })).toBeTruthy();
  });
});

describe("A copy of a ready-made view", () => {
  const OFFER = "This is a copy of the ready-made view Cluster health, which has changed since. Nothing here changes until you update.";
  const KEY = "omnikrux.monitoring.readyUpdate.d1";
  const copied = () => {
    const d = seedDashboard("d1", SHOP, spec("Cluster health", [panel("p-1", "CPU requested", "old_cpu")]));
    d.out = { ...d.out, ready_copy_of: "Cluster health" };
    return d;
  };
  const newer = (digest: string): ReadyUpdateOut => ({
    key: "cluster" as const, title: "Cluster health", digest,
    document: spec("Cluster health", [panel("p-1", "CPU requested", "up")]), panels: { "p-1": "p-1" },
  });
  const seed = (update: ReturnType<typeof newer> | null) => installFakeMonitoringApi({
    projects: [linkedProject("p1", "Shop", "s1")],
    dashboards: { d1: copied() },
    readyUpdates: { d1: update },
    queryAnswers: { up: ok, old_cpu: ok },
  }, fallback);
  const asked = (api: FakeMonitoringApi) => api.requests.filter((r) => r.url === "/api/monitoring/dashboards/d1/ready-update").length;

  it("a changed view offers Update to the newer version", async () => {
    seed(newer("a".repeat(64)));
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const line = await screen.findByText(OFFER);
    const note = line.closest('[role="status"]');
    expect(note).toBeTruthy();
    const update = within(note as HTMLElement).getByRole("button", { name: "Update to the newer version" });
    const later = within(note as HTMLElement).getByRole("button", { name: "Not now" });
    // The update comes first, in drawing and keyboard order.
    expect(update.compareDocumentPosition(later) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Under the header, above the panels.
    const panelEl = document.querySelector("[data-panel-id]") as HTMLElement;
    expect((note as HTMLElement).compareDocumentPosition(panelEl) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    // Viewing changed nothing: no edit mode, no save.
    expect(screen.queryByRole("button", { name: "Save dashboard" })).toBeNull();
    notBody();
  });

  it("a restored draft that already holds the update doesn't offer it again (R41)", async () => {
    const user = userEvent.setup();
    const api = seed(newer("a".repeat(64)));
    const first = renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await screen.findByText(OFFER);
    await user.click(screen.getByRole("button", { name: "Update to the newer version" }));
    expect(await screen.findByText("Updated to the newer version of Cluster health. Check the panels, then save, or undo.")).toBeTruthy();
    window.dispatchEvent(new Event("pagehide"));
    const stored = () => JSON.parse(localStorage.getItem("omnikrux.monitoring.draft.d1") ?? "null");
    await waitFor(() => expect(stored()?.ready?.digest).toBe("a".repeat(64)));
    // A reload: the page and its memory go, the draft stays.
    first.unmount();
    editSessions.clear();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const banner = await screen.findByRole("region", { name: "Unsaved draft" });
    await user.click(within(banner).getByRole("button", { name: "Restore draft" }));
    expect(await screen.findByText("Updated to the newer version of Cluster health. Check the panels, then save, or undo.")).toBeTruthy();
    expect(screen.queryByText(OFFER)).toBeNull();
    // Its save still records the update, so the note doesn't come back after.
    await user.keyboard("{Control>}s{/Control}");
    await waitFor(() => expect(api.requests.some((r) => r.method === "PUT" && (r.body as { ready_digest?: string }).ready_digest === "a".repeat(64))).toBe(true));
  });

  it("a blocked update says why, in place of the offer and its buttons", async () => {
    seed({ ...newer("a".repeat(64)), blocked: "The source is down, so nothing can be compared." });
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText("The source is down, so nothing can be compared.")).toBeTruthy();
    expect(screen.queryByText(OFFER)).toBeNull();
    expect(screen.queryByRole("button", { name: "Update to the newer version" })).toBeNull();
  });

  it("Not now hides the note for this version", async () => {
    const user = userEvent.setup();
    const api = seed(newer("a".repeat(64)));
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await screen.findByText(OFFER);
    await user.click(screen.getByRole("button", { name: "Not now" }));
    expect(screen.queryByText(OFFER)).toBeNull();
    expect(localStorage.getItem(KEY)).toBe("a".repeat(64));
    notBody();
    // Opened again: still hidden for this version.
    cleanup();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByRole("heading", { level: 1, name: "Cluster health" })).toBeTruthy();
    await waitFor(() => expect(asked(api)).toBe(2));
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(screen.queryByText(OFFER)).toBeNull();
    // A newer version of the view is offered again.
    cleanup();
    api.state.readyUpdates.d1 = newer("b".repeat(64));
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText(OFFER)).toBeTruthy();
  });

  it("Not now still works where the browser keeps nothing", async () => {
    const user = userEvent.setup();
    seed(newer("a".repeat(64)));
    vi.spyOn(Storage.prototype, "setItem").mockImplementation(() => { throw new Error("blocked"); });
    vi.spyOn(Storage.prototype, "getItem").mockImplementation(() => { throw new Error("blocked"); });
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await screen.findByText(OFFER);
    await user.click(screen.getByRole("button", { name: "Not now" }));
    expect(screen.queryByText(OFFER)).toBeNull();
    notBody();
  });

  it("no note on a copy whose view hasn't changed", async () => {
    const api = seed(null);
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByRole("heading", { level: 1, name: "Cluster health" })).toBeTruthy();
    await waitFor(() => expect(asked(api)).toBe(1));
    await act(async () => { await new Promise((r) => setTimeout(r, 0)); });
    expect(screen.queryByText(OFFER)).toBeNull();
    expect(screen.queryByRole("button", { name: "Update to the newer version" })).toBeNull();
    // A dashboard that isn't a copy of a view never asks.
    cleanup();
    const other = shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    expect(other.requests.some((r) => r.url.endsWith("/ready-update"))).toBe(false);
  });
});

describe("A dashboard whose sources are gone", () => {
  const BANNER = "No source of this dashboard answers, so its panels can't be read.";
  const PAUSED = "Paused while no source answers.";
  const GONE = "Can't reach kind-gone, so it can't be read. Check that the cluster is running. If it's gone for good, an Administrator can remove it in Settings.";
  const down = { error: { code: "unreachable" as const, message: GONE }, status: 502 };
  const doc = () => spec("Cluster overview", [
    panel("p-1", "CPU", "cpu", { x: 0, y: 0, w: 12 }),
    panel("p-2", "Memory", "memory", { x: 12, y: 0, w: 12 }),
  ]);
  const gone = (answers: Record<string, unknown> = { cpu: down, memory: down }, extra: Parameters<typeof installFakeMonitoringApi>[0] = {}) => installFakeMonitoringApi({
    projects: [linkedProject("p1", "Shop", "s1", "s2")],
    dashboards: { d1: seedDashboard("d1", SHOP, doc()) },
    queryAnswers: answers as never,
    ...extra,
  }, fallback);
  const region = (name: string) => within(screen.getByRole("region", { name }));

  it("a dashboard whose every source is unreachable says so once", async () => {
    gone();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const banner = (await screen.findByText(BANNER)).closest("[data-sources-down]") as HTMLElement;
    expect(banner).toBeTruthy();
    // The first panel's words, once, in the banner; one Try again on the page.
    expect(within(banner).getByText(GONE)).toBeTruthy();
    expect(screen.getAllByText(GONE)).toHaveLength(1);
    expect(screen.getAllByRole("button", { name: "Try again" })).toHaveLength(1);
    expect(within(banner).getByRole("button", { name: "Try again" })).toBeTruthy();
    // Each panel: only "Source unreachable", its reason kept for assistive technology.
    for (const name of ["CPU", "Memory"]) {
      const line = region(name).getByRole("heading", { name: "Source unreachable" });
      expect(region(name).queryByText(GONE)).toBeNull();
      expect(region(name).queryByRole("button")).toBeNull();
      const compact = line.closest("[data-compact]") as HTMLElement;
      expect(compact.getAttribute("title")).toBe(GONE);
      expect(compact.getAttribute("aria-description")).toBe(GONE);
    }
    notBody();
  });

  it("one unreachable source of two keeps the per-panel boxes", async () => {
    gone({ cpu: down, memory: ok });
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    expect(await region("CPU").findByText(GONE)).toBeTruthy();
    expect(region("CPU").getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.queryByText(BANNER)).toBeNull();
    expect(document.querySelector("[data-compact]")).toBeNull();
  });

  it("a ready-made view's notes wait while the banner says no source answers", async () => {
    const id = "ready:p1:pods";
    const UNREAD = `OmniKrux couldn't read this Loki's labels (${GONE}), so its log panels assume namespace and pod labels and may stay empty.`;
    const ready: ReadyMadeOut = {
      key: "pods", id, title: "Pod health", description: "Pods", missing: [], checked: false, check_message: null, source_name: null, notes: [UNREAD],
    };
    installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { [id]: seedDashboard(id, SHOP, spec("Pod health", [panel("p-1", "CPU", "cpu"), panel("p-2", "Memory", "memory", { x: 12 })]), true) },
      readyMade: { p1: [ready] },
      queryAnswers: { cpu: down, memory: down },
    }, fallback);
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id }) });
    await screen.findByText(BANNER);
    await act(async () => { await new Promise((r) => setTimeout(r, 30)); });
    // One banner: the note that would repeat its words waits; where the view comes from stays.
    expect(screen.getByText("Ready-made views are generated from what Shop's Prometheus has. Copy one to change it.")).toBeTruthy();
    expect(screen.queryByText(UNREAD)).toBeNull();
    expect(screen.getAllByText(new RegExp(GONE.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")))).toHaveLength(1);
    notBody();
  });

  it("the banner never shows while a healthy panel waits for its first answer", async () => {
    gone({ cpu: down, memory: ok });
    // The healthy panel's answer is held; the gone source refuses at once.
    const held = gate();
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
      const pass = () => inner(input, init);
      return url === "/api/monitoring/query/batch" && String(init?.body).includes("memory") ? held.opened.then(pass) : pass();
    }));
    let shown = false;
    const seen = new MutationObserver(() => {
      if (screen.queryByText(BANNER) || document.querySelector("[data-compact]")) shown = true;
    });
    seen.observe(document.body, { childList: true, subtree: true, characterData: true, attributes: true });
    try {
      renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
      const cpu = await screen.findByRole("region", { name: "CPU" });
      expect(await within(cpu).findByText(GONE)).toBeTruthy();
      await act(async () => { await new Promise((r) => setTimeout(r, 30)); });
      expect(screen.queryByText(BANNER)).toBeNull();
      act(() => held.open());
      expect(await screen.findByText("chart 1")).toBeTruthy();
      expect(screen.queryByText(BANNER)).toBeNull();
      expect(shown).toBe(false);
      notBody();
    } finally {
      seen.disconnect();
    }
  });

  it("the keyboard on a panel's Try again goes to the banner's when the last source goes down", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      const api = gone({ cpu: down, memory: ok });
      renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", refresh: "30s" }) });
      expect(await screen.findByText("chart 1")).toBeTruthy();
      const own = await within(await screen.findByRole("region", { name: "CPU" })).findByRole("button", { name: "Try again" });
      own.focus();
      expect(document.activeElement).toBe(own);
      // The healthy source stops answering at the next auto-refresh.
      api.state.queryAnswers.memory = down;
      act(() => { vi.advanceTimersByTime(30_000); });
      const banner = (await screen.findByText(BANNER)).closest("[data-sources-down]") as HTMLElement;
      await waitFor(() => expect(region("CPU").queryByRole("button", { name: "Try again" })).toBeNull());
      notBody();
      expect(document.activeElement).toBe(within(banner).getByRole("button", { name: "Try again" }));
    } finally {
      vi.useRealTimers();
    }
  });

  it("auto-refresh pauses while no source answers and Try again runs again", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      const api = gone();
      renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", refresh: "30s" }) });
      await screen.findByText(BANNER);
      const select = screen.getByRole("combobox", { name: "Auto-refresh" }) as HTMLSelectElement;
      await waitFor(() => expect(select.title).toBe(PAUSED));
      expect(select.getAttribute("aria-description")).toBe(PAUSED);
      // The choice itself stays: it applies again once a source answers.
      expect(select.value).toBe("30s");
      await waitFor(() => expect(batches(api).length).toBe(2));
      act(() => { vi.advanceTimersByTime(5 * 60_000); });
      await new Promise((r) => setTimeout(r, 30));
      expect(batches(api)).toHaveLength(2);
      // Try again: one run of every panel, with the keyboard kept on the button.
      const again = within(screen.getByText(BANNER).closest("[data-sources-down]") as HTMLElement).getByRole("button", { name: "Try again" });
      again.focus();
      fireEvent.click(again);
      await waitFor(() => expect(batches(api)).toHaveLength(4));
      await new Promise((r) => setTimeout(r, 30));
      expect(screen.getByText(BANNER)).toBeTruthy();
      expect(document.activeElement).toBe(again);
      // Still no source answers: still paused.
      act(() => { vi.advanceTimersByTime(60_000); });
      await new Promise((r) => setTimeout(r, 30));
      expect(batches(api)).toHaveLength(4);
      notBody();
    } finally {
      vi.useRealTimers();
    }
  });

  it("the banner goes and refresh resumes when a source answers", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      const api = gone();
      renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", refresh: "30s" }) });
      await screen.findByText(BANNER);
      api.state.queryAnswers.memory = ok;
      const again = screen.getByRole("button", { name: "Try again" });
      again.focus();
      fireEvent.click(again);
      expect(await screen.findByText("chart 1")).toBeTruthy();
      await waitFor(() => expect(screen.queryByText(BANNER)).toBeNull());
      // Mixed answers: the unreachable panel has its own box again.
      expect(region("CPU").getByText(GONE)).toBeTruthy();
      expect(region("CPU").getByRole("button", { name: "Try again" })).toBeTruthy();
      // The keyboard was on the banner's Try again: it lands on the title, never on <body>.
      notBody();
      expect(document.activeElement).toBe(screen.getByRole("heading", { level: 1, name: "Cluster overview" }));
      const select = screen.getByRole("combobox", { name: "Auto-refresh" }) as HTMLSelectElement;
      expect(select.title).toBe("");
      const sent = batches(api).length;
      act(() => { vi.advanceTimersByTime(30_000); });
      await waitFor(() => expect(batches(api).length).toBe(sent + 2));
    } finally {
      vi.useRealTimers();
    }
  });

  it("the ready-made update note waits while no source answers", async () => {
    const d = seedDashboard("d1", SHOP, doc());
    d.out = { ...d.out, ready_copy_of: "Cluster health" };
    gone(undefined, {
      dashboards: { d1: d },
      readyUpdates: { d1: { key: "cluster", title: "Cluster health", digest: "b".repeat(64), document: doc(), panels: { "p-1": "p-1" } } },
    });
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await screen.findByText(BANNER);
    await new Promise((r) => setTimeout(r, 30));
    expect(screen.queryByRole("button", { name: "Update to the newer version" })).toBeNull();
  });
});

describe("A dashboard whose sources are gone, fix round 1", () => {
  const BANNER = "No source of this dashboard answers, so its panels can't be read.";
  const PAUSED = "Paused while no source answers.";
  const GONE = "Can't reach kind-gone, so it can't be read. Check that the cluster is running. If it's gone for good, an Administrator can remove it in Settings.";
  const down = { error: { code: "unreachable" as const, message: GONE }, status: 502 };
  const allDown = new Proxy({} as never, { get: () => down });
  const banner = () => screen.getByText(BANNER).closest("[data-sources-down]") as HTMLElement;
  const byVariable = () => spec("Pod health", [
    panel("p-1", "CPU", 'cpu{namespace="$namespace"}', { x: 0, y: 0, w: 12 }),
    panel("p-2", "Memory", 'memory{namespace="$namespace"}', { x: 12, y: 0, w: 12 }),
  ], [variable("namespace", "Namespace")]);

  it("the offer's keyboard goes to Try again when no source answers", async () => {
    const d = seedDashboard("d1", SHOP, spec("Cluster overview", [panel("p-1", "CPU", "cpu"), panel("p-2", "Memory", "memory", { x: 12 })]));
    d.out = { ...d.out, ready_copy_of: "Cluster health" };
    installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { d1: d },
      readyUpdates: { d1: { key: "cluster", title: "Cluster health", digest: "c".repeat(64), document: spec("Cluster health", []), panels: {} } },
      queryAnswers: allDown,
    }, fallback);
    const held = gate();
    intercept((url, pass) => (url === "/api/monitoring/query/batch" ? held.opened.then(pass) : null));
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const update = await screen.findByRole("button", { name: "Update to the newer version" });
    update.focus();
    expect(document.activeElement).toBe(update);
    act(() => held.open());
    await screen.findByText(BANNER);
    expect(screen.queryByRole("button", { name: "Update to the newer version" })).toBeNull();
    notBody();
    expect(document.activeElement).toBe(within(banner()).getByRole("button", { name: "Try again" }));
  });

  it("a dashboard whose variable reads from the unreachable source shows the banner and pauses", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      const api = installFakeMonitoringApi({
        projects: [linkedProject("p1", "Shop", "s1")],
        dashboards: { d1: seedDashboard("d1", SHOP, byVariable()) },
        queryAnswers: allDown,
      }, fallback);
      intercept((url) => (url.includes("/label-values") ? serverFailure(502, "unreachable", GONE) : null));
      renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", refresh: "30s" }) });
      await screen.findByText(BANNER);
      expect(within(banner()).getByText(GONE)).toBeTruthy();
      for (const name of ["CPU", "Memory"]) {
        expect(within(screen.getByRole("region", { name })).getByRole("heading", { name: "Source unreachable" })).toBeTruthy();
      }
      const select = screen.getByRole("combobox", { name: "Auto-refresh" }) as HTMLSelectElement;
      await waitFor(() => expect(select.title).toBe(PAUSED));
      act(() => { vi.advanceTimersByTime(5 * 60_000); });
      await new Promise((r) => setTimeout(r, 30));
      expect(batches(api)).toHaveLength(0);
      expect(screen.getByText(BANNER)).toBeTruthy();
      notBody();
    } finally {
      vi.useRealTimers();
    }
  });

  it("a new time range or variable value with every source still down keeps the banner and the pause", async () => {
    vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
    try {
      const user = userEvent.setup();
      const api = installFakeMonitoringApi({
        projects: [linkedProject("p1", "Shop", "s1")],
        dashboards: { d1: seedDashboard("d1", SHOP, byVariable()) },
        queryAnswers: allDown,
        labelValues: { "p1|namespace": ["api", "web"] },
      }, fallback);
      renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", refresh: "30s" }) });
      await screen.findByText(BANNER);
      await waitFor(() => expect(batches(api)).toHaveLength(2));
      // The banner never leaves while the panels run again.
      let left = false;
      const watch = new MutationObserver(() => { if (!document.querySelector("[data-sources-down]")) left = true; });
      watch.observe(document.body, { childList: true, subtree: true });
      // A new time range: every panel runs again and still nothing answers.
      await user.click(screen.getByRole("button", { name: "Last 6 hours" }));
      await user.click(screen.getByRole("menuitemradio", { name: "Last 1 hour" }));
      await waitFor(() => expect(batches(api)).toHaveLength(4));
      await new Promise((r) => setTimeout(r, 30));
      // A new variable value: the same.
      await user.click(screen.getByRole("button", { name: "Namespace: api" }));
      await user.click(within(screen.getByRole("group", { name: "Namespace" })).getByRole("radio", { name: "web" }));
      await waitFor(() => expect(batches(api)).toHaveLength(6));
      await new Promise((r) => setTimeout(r, 30));
      watch.disconnect();
      expect(left).toBe(false);
      expect(screen.getByText(BANNER)).toBeTruthy();
      expect((screen.getByRole("combobox", { name: "Auto-refresh" }) as HTMLSelectElement).title).toBe(PAUSED);
      act(() => { vi.advanceTimersByTime(5 * 60_000); });
      await new Promise((r) => setTimeout(r, 30));
      expect(batches(api)).toHaveLength(6);
      notBody();
    } finally {
      vi.useRealTimers();
    }
  });
});
