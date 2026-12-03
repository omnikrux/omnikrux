import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { GroupOut } from "../api/types";
import { metric, source, catalogOf } from "../catalog/fixtures";
import type { CatalogOut } from "../catalog/api";
import { JSON_FIRST, type EditingState } from "../dashboards/editor/editorState";
import { editSessions } from "../dashboards/editor/useDashboardEditor";
import type { DashboardSpec, OwnerKind } from "../dashboards/schema";
import { installFakeMonitoringApi, type FakeMonitoringApi } from "../test/fakeMonitoringApi";
import { gate, intercept, linkedProject, panel, seedDashboard, spec } from "../test/dashboardSeeds";
import { renderMonitoringApp, tabsWith } from "../test/renderMonitoringApp";
import { buildFinderIndex, findPanels } from "./finder";
import { CAT } from "./catalogs.testdata";

// The chart chunk as a stub (panels and previews).
vi.mock("../charts", async () => {
  const { createElement } = await import("react");
  return {
    default: ({ data }: { data: { series: unknown[] } }) => createElement("span", null, `chart ${data.series.length}`),
    MiniChart: () => createElement("span", null, "mini chart"),
  };
});

// CodeMirror doesn't run in jsdom: the JSON editor is a textarea.
vi.mock("../../features/actions/lazyCodeMirror", () => ({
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
const ok = { result_type: "matrix" as const, series: [{ labels: { job: "api" }, points: [[1, 1]] as [number, number][] }] };

/** The finder tests' catalog as the server would send it for one project. */
const shopCatalog = (projectId: string): CatalogOut => catalogOf(projectId, source("s1", {
  built_at: new Date(Date.now() - 5 * 60_000).toISOString(),
  metrics: CAT.metrics.map((m) => metric(m.name, { type: m.type, labels: m.labels, series: m.series, family: m.family })),
}));
const ERRORS_BY_ROUTE = findPanels(buildFinderIndex(CAT), "errors by route")[0];

const doc = (): DashboardSpec => spec("API latency", [
  panel("p-1", "Requests", "up", { x: 0, y: 0, w: 12, h: 8 }),
]);

function shop(owner: { kind: OwnerKind; id: string; name: string } = { kind: "project", id: "p1", name: "Shop" }, groups: GroupOut[] = []) {
  return installFakeMonitoringApi({
    projects: [linkedProject("p1", "Shop", "s1"), linkedProject("p2", "Stage", "s1")],
    groups,
    catalogs: { p1: shopCatalog("p1"), p2: shopCatalog("p2") },
    dashboards: { d1: seedDashboard("d1", owner, doc()) },
    queryAnswers: { up: ok },
  }, async () => json([]));
}

const panels = () => screen.getByRole("group", { name: "Panels" });
const tile = (title: string) => {
  const found = within(panels()).getAllByRole("region").find((t) => t.getAttribute("aria-label")?.startsWith(`${title},`));
  if (!found) throw new Error(`no tile ${title}`);
  return found;
};
const dialog = () => screen.getByRole("dialog", { name: "Add panel" });
const input = () => within(dialog()).getByRole("combobox", { name: "What do you want to see" });
const options = () => within(within(dialog()).getByRole("listbox", { name: "Results" })).getAllByRole("option");
const active = () => document.getElementById(input().getAttribute("aria-activedescendant") ?? "");
const draft = (): EditingState => {
  const s = [...editSessions.values()].find((x) => x.mode === "edit");
  if (!s || s.mode !== "edit") throw new Error("not editing");
  return s;
};
const notBody = () => expect(document.activeElement).not.toBe(document.body);
const grid = () => panels().parentElement!.querySelector<HTMLElement>('[role="status"][aria-live="polite"]')!;

async function editing(api: FakeMonitoringApi = shop()) {
  const user = userEvent.setup();
  renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
  const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
  await waitFor(() => expect(document.activeElement).toBe(title));
  await user.keyboard("e");
  await screen.findByRole("button", { name: "Save dashboard" });
  await waitFor(() => expect(document.activeElement).toBe(tile("Requests")));
  return { user, api };
}

async function opened(api?: FakeMonitoringApi) {
  const ctx = await editing(api);
  await ctx.user.keyboard("a");
  await waitFor(() => expect(document.activeElement).toBe(input()));
  return ctx;
}

async function typed(text: string, api?: FakeMonitoringApi) {
  const ctx = await opened(api);
  await ctx.user.keyboard(text);
  await waitFor(() => expect(options()[0].textContent).toContain(ERRORS_BY_ROUTE.title));
  return ctx;
}

describe("Add panel search", () => {
  it("a opens Add panel with focus in the input and suggestions listed", async () => {
    await opened();
    expect(input().getAttribute("placeholder")).toBe("Type what you want to see, like errors by route");
    expect(dialog().getAttribute("aria-modal")).toBe("true");
    // With no text: the suggestions under their heading, then Empty panel last.
    expect(await within(dialog()).findByText("Suggested for Shop · from what Prometheus has")).toBeTruthy();
    const list = options();
    expect(list.length).toBeGreaterThan(1);
    expect(list.at(-1)!.textContent).toContain("Empty panel");
    expect(list.at(-1)!.textContent).toContain("Write the query yourself.");
    expect(input().getAttribute("aria-controls")).toBe(within(dialog()).getByRole("listbox").id);
    expect(active()).toBe(list[0]);
    expect(list[0].getAttribute("aria-selected")).toBe("true");
    expect(within(dialog()).getByText("Enter adds the first")).toBeTruthy();
    expect(within(dialog()).getByText("Known metrics from 5 min ago")).toBeTruthy();
    expect(within(dialog()).getByRole("button", { name: "Refresh list" })).toBeTruthy();
  });

  it("typing finds results and the first is active", async () => {
    await typed("errors by route");
    const list = options();
    expect(list[0].textContent).toContain("HTTP requests errors per second by route");
    expect(active()).toBe(list[0]);
    expect(within(dialog()).getByText("Enter adds the first")).toBeTruthy();
    expect(within(list[0]).getByText("Enter to add")).toBeTruthy();
    expect(list.at(-1)!.textContent).toContain("Empty panel");
  });

  it("arrows move the active result and the hint follows", async () => {
    const { user } = await typed("errors by route");
    const list = options();
    await user.keyboard("{ArrowDown}");
    expect(active()).toBe(list[1]);
    expect(list[1].getAttribute("aria-selected")).toBe("true");
    expect(list[0].getAttribute("aria-selected")).toBe("false");
    expect(within(dialog()).getByText("Enter adds the highlighted one")).toBeTruthy();
    await user.keyboard("{ArrowUp}");
    expect(active()).toBe(list[0]);
    expect(within(dialog()).getByText("Enter adds the first")).toBeTruthy();
    // Wrapping: up from the first is Empty panel, down from there is the first again.
    await user.keyboard("{ArrowUp}");
    expect(active()).toBe(list.at(-1));
    await user.keyboard("{ArrowDown}");
    expect(active()).toBe(list[0]);
    expect(document.activeElement).toBe(input());
  });

  it("Enter adds the active result to the draft and focuses the new tile", async () => {
    const { user } = await typed("errors by route");
    await user.keyboard("{Enter}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add panel" })).toBeNull());
    const added = draft().draft.panels.at(-1)!;
    expect(added.title).toBe("HTTP requests errors per second by route");
    expect(added.queries[0].expr).toBe(ERRORS_BY_ROUTE.expr);
    expect(added.queries[0].source).toEqual({ type: "prometheus", id: "s1" });
    expect(draft().selected).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(tile("HTTP requests errors per second by route")));
    notBody();
    expect(grid().textContent).toBe('Added "HTTP requests errors per second by route". Enter opens its settings.');
    // Enter on it opens its settings.
    await user.keyboard("{Enter}");
    expect(await screen.findByRole("complementary", { name: "Panel settings" })).toBeTruthy();
  });

  it("Ctrl+End then Enter adds an empty panel and focuses Query A", async () => {
    const { user } = await typed("errors by route");
    await user.keyboard("{Control>}{End}{/Control}");
    expect(active()).toBe(options().at(-1));
    expect(within(dialog()).getByText("Enter adds the highlighted one")).toBeTruthy();
    await user.keyboard("{Enter}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add panel" })).toBeNull());
    expect(tile("New panel").getAttribute("aria-label")).toBe("New panel, 12 by 8, column 13, row 1");
    const field = await screen.findByRole("textbox", { name: "Query A" });
    await waitFor(() => expect(document.activeElement).toBe(field));
    expect(screen.getByRole("complementary", { name: "Panel settings" })).toBeTruthy();
  });

  it("Esc clears, then closes back to the tile", async () => {
    const { user } = await editing();
    await user.click(screen.getByRole("button", { name: "Add panel" }));
    await waitFor(() => expect(document.activeElement).toBe(input()));
    await user.keyboard("errors");
    await user.keyboard("{Escape}");
    expect(input()).toHaveProperty("value", "");
    expect(screen.getByRole("dialog", { name: "Add panel" })).toBeTruthy();
    expect(document.activeElement).toBe(input());
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("dialog", { name: "Add panel" })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Add panel" }));
    // After `a`, Esc goes back to the panel tile that had the keyboard.
    tile("Requests").focus();
    await user.keyboard("a");
    await waitFor(() => expect(document.activeElement).toBe(input()));
    await user.keyboard("{Escape}");
    expect(document.activeElement).toBe(tile("Requests"));
    expect(draft().draft.panels).toHaveLength(1);
  });

  it("nothing matches says so, keeps Empty panel, and Enter adds nothing (R37)", async () => {
    const { user } = await opened();
    const before = draft().draft.panels.length;
    await user.keyboard("zzzz no such metric");
    expect(await within(dialog()).findByText('No panel matches "zzzz no such metric". Try other words, or pick Empty panel and write the query yourself.')).toBeTruthy();
    const list = options();
    expect(list).toHaveLength(1);
    expect(list[0].textContent).toContain("Empty panel");
    expect(list[0].getAttribute("aria-selected")).toBe("false");
    await user.keyboard("{Enter}");
    expect(screen.getByRole("dialog", { name: "Add panel" })).toBeTruthy();
    expect(draft().draft.panels).toHaveLength(before);
    // Moving to Empty panel on purpose still adds it.
    await user.keyboard("{ArrowDown}");
    expect(active()).toBe(list[0]);
    await user.keyboard("{Enter}");
    await waitFor(() => expect(draft().draft.panels).toHaveLength(before + 1));
  });

  it("a group dashboard adds a panel with a null source", async () => {
    const g: GroupOut = { id: "g1", name: "Everything", project_ids: ["p1", "p2"], created_at: "", updated_at: "" };
    const api = shop({ kind: "group", id: "g1", name: "Everything" }, [g]);
    const { user } = await typed("errors by route", api);
    // Each member's catalog is read on its own.
    const reads = api.requests.filter((r) => r.url.includes("/catalog")).map((r) => r.url.split("?")[0]);
    expect(new Set(reads)).toEqual(new Set(["/api/monitoring/projects/p1/catalog", "/api/monitoring/projects/p2/catalog"]));
    await user.keyboard("{Enter}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add panel" })).toBeNull());
    expect(draft().draft.panels.at(-1)!.queries[0].source).toEqual({ type: "prometheus", id: null });
    // Previews ran per project, each with its project.
    const previews = api.requests.filter((r) => r.url === "/api/monitoring/query/batch")
      .flatMap((r) => (r.body as { queries: { project_id: string; query: string }[] }).queries)
      .filter((q) => q.query !== "up");
    expect(previews.length).toBeGreaterThan(0);
    expect(previews.every((q) => q.project_id === "p1" || q.project_id === "p2")).toBe(true);
  });

  it("Refresh list asks for a fresh catalog", async () => {
    const { user, api } = await opened();
    await within(dialog()).findByText("Known metrics from 5 min ago");
    await user.click(within(dialog()).getByRole("button", { name: "Refresh list" }));
    await waitFor(() => expect(api.requests.some((r) => r.url === "/api/monitoring/projects/p1/catalog?refresh=true")).toBe(true));
    expect(screen.getByRole("dialog", { name: "Add panel" })).toBeTruthy();
  });

  it("insertPanel is refused while the JSON text doesn't apply", async () => {
    const { user } = await editing();
    await user.click(screen.getByRole("tab", { name: "JSON" }));
    const area = await screen.findByRole("textbox", { name: "Dashboard JSON" }) as HTMLTextAreaElement;
    fireEvent.input(area, { target: { value: "{ nope" } });
    await waitFor(() => expect(screen.getByTestId("json-state").textContent).toMatch(/^✗/));
    await user.click(screen.getByRole("tab", { name: "Dashboard" }));
    tile("Requests").focus();
    await user.keyboard("a");
    await waitFor(() => expect(document.activeElement).toBe(input()));
    await user.keyboard("errors by route");
    await waitFor(() => expect(options()[0].textContent).toContain(ERRORS_BY_ROUTE.title));
    await user.keyboard("{Enter}");
    // The search stays open, nothing is added, and the grid says why.
    expect(screen.getByRole("dialog", { name: "Add panel" })).toBeTruthy();
    expect(draft().draft.panels).toHaveLength(1);
    expect(grid().textContent).toBe(JSON_FIRST);
    expect(document.activeElement).toBe(input());
    // Behind the modal dialog the grid isn't heard: the dialog says it as an alert, every time.
    const first = within(dialog()).getByRole("alert");
    expect(first.textContent).toBe(JSON_FIRST);
    const said = grid().firstElementChild;
    await user.keyboard("{Enter}");
    // The grid says it again too: the same words as a new node.
    expect(grid().textContent).toBe(JSON_FIRST);
    expect(grid().firstElementChild).not.toBe(said);
    const again = within(dialog()).getByRole("alert");
    expect(again.textContent).toBe(JSON_FIRST);
    expect(again).not.toBe(first);
    expect(within(dialog()).getAllByRole("alert")).toHaveLength(1);
    expect(draft().draft.panels).toHaveLength(1);
  });

  it("Enter before the list follows adds the first match of what is typed", async () => {
    await opened();
    // Typed and Enter in one go: the 150 ms haven't passed, so the list still shows suggestions.
    fireEvent.change(input(), { target: { value: "errors by route" } });
    fireEvent.keyDown(input(), { key: "Enter" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add panel" })).toBeNull());
    expect(draft().draft.panels.at(-1)!.title).toBe(ERRORS_BY_ROUTE.title);
    await waitFor(() => expect(document.activeElement).toBe(tile(ERRORS_BY_ROUTE.title)));
  });

  it("only spaces count as no text, so Enter adds what is highlighted", async () => {
    const { user } = await opened();
    await within(dialog()).findByText("Suggested for Shop · from what Prometheus has");
    await user.keyboard("   ");
    await new Promise((r) => setTimeout(r, 200));
    await user.keyboard("{Control>}{End}{/Control}");
    expect(active()).toBe(options().at(-1));
    await user.keyboard("{Enter}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add panel" })).toBeNull());
    expect(tile("New panel")).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Query A" })));
  });

  it("clicking a result adds it and focuses the new tile", async () => {
    const { user } = await typed("errors by route");
    await user.click(options()[0]);
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add panel" })).toBeNull());
    expect(draft().draft.panels.at(-1)!.queries[0].expr).toBe(ERRORS_BY_ROUTE.expr);
    await waitFor(() => expect(document.activeElement).toBe(tile(ERRORS_BY_ROUTE.title)));
  });

  it("the picker keeps technical notes in the help tip", async () => {
    const note = "Labels per metric come from the first 50000 series.";
    const base = shopCatalog("p1");
    const api = shop();
    api.state.catalogs.p1 = { ...base, sources: base.sources.map((x) => ({ ...x, notes: [note] })) };
    const { user } = await opened(api);
    await within(dialog()).findByText("Suggested for Shop · from what Prometheus has");
    // Not a line of the list, but behind the ? beside the heading.
    expect(within(dialog()).queryByRole("tooltip")).toBeNull();
    const tip = within(dialog()).getByRole("button", { name: "About this list" });
    act(() => tip.focus());
    expect(within(dialog()).getByRole("tooltip").textContent).toBe(note);
    await user.keyboard("{Escape}");
    expect(within(dialog()).queryByRole("tooltip")).toBeNull();
    expect(dialog()).toBeTruthy();
    expect(document.activeElement).toBe(tip);
  });

  it("the help tip sits in the heading row", async () => {
    const note = "Labels per metric come from the first 50000 series.";
    const base = shopCatalog("p1");
    const api = shop();
    api.state.catalogs.p1 = { ...base, sources: base.sources.map((x) => ({ ...x, notes: [note] })) };
    const { user } = await opened(api);
    const tip = () => within(dialog()).getByRole("button", { name: "About this list" });
    const inRow = () => {
      const row = tip().closest("[data-heading-row]") as HTMLElement;
      expect(row).toBeTruthy();
      expect(within(row).getByRole("heading", { level: 3 }).textContent!.length).toBeGreaterThan(0);
      expect(row.lastElementChild!.contains(tip())).toBe(true);
    };
    await within(dialog()).findByText("Suggested for Shop · from what Prometheus has");
    inRow();
    // While searching, the tip keeps a heading beside it too.
    await user.keyboard("errors by route");
    await waitFor(() => expect(options()[0].textContent).toContain(ERRORS_BY_ROUTE.title));
    inRow();
  });

  it("the card shows the short query and the full one in its title", async () => {
    await opened();
    const long = options().slice(0, -1).map((o) => o.querySelector<HTMLElement>("[aria-hidden='true'][title]")!).find((q) => q.title.length > 60);
    expect(long).toBeTruthy();
    expect(long!.textContent!.length).toBeLessThanOrEqual(60);
    expect(long!.textContent!.endsWith("…")).toBe(true);
    expect(long!.title.startsWith(long!.textContent!.slice(0, -1))).toBe(true);
  });

  it("Empty panel is a plain action tile with its own words", async () => {
    await opened();
    const empty = options().at(-1)!;
    expect(empty.textContent).toContain("Empty panel");
    expect(empty.textContent).toContain("Write the query yourself.");
    expect(within(dialog()).queryByText("Known metrics from 5 min ago")).toBeTruthy();
  });

  it("says it is reading the catalog while it loads", async () => {
    const api = shop();
    const held = gate();
    intercept((url, pass) => (url.includes("/catalog") ? held.opened.then(pass) : null));
    await opened(api);
    // Said in the list's status region, which stays mounted, so screen readers hear it.
    const status = within(dialog()).getByRole("status");
    expect(status.textContent).toBe("Reading what Shop's sources have…");
    // Empty panel is there while it reads.
    expect(options()).toHaveLength(1);
    held.open();
    expect(await within(dialog()).findByText("Suggested for Shop · from what Prometheus has")).toBeTruthy();
    expect(within(dialog()).queryByText("Reading what Shop's sources have…")).toBeNull();
    expect(within(dialog()).getByRole("status")).toBe(status);
  });

  it("a catalog that can't be read says why, and Try again reads it", async () => {
    const api = shop();
    delete api.state.catalogs.p1;
    const { user } = await opened(api);
    const why = await within(dialog()).findByText(/^Couldn't read the metrics: /);
    expect(why.textContent).toBe("Couldn't read the metrics: That project no longer exists.");
    expect(why).toBe(within(dialog()).getByRole("status"));
    expect(options()).toHaveLength(1);
    api.state.catalogs.p1 = shopCatalog("p1");
    await user.click(within(dialog()).getByRole("button", { name: "Try again" }));
    expect(await within(dialog()).findByText("Suggested for Shop · from what Prometheus has")).toBeTruthy();
    expect(api.requests.some((r) => r.url === "/api/monitoring/projects/p1/catalog?refresh=true")).toBe(true);
    // The keyboard stayed in the search.
    expect(document.activeElement).toBe(input());
  });
});

describe("Add panel search: grid keys and marks", () => {
  /** Three cards to a row: each option reports a place by its index. */
  const threeAcross = () => vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockImplementation(function (this: HTMLElement) {
    const at = Number(/o(\d+)$/.exec(this.id)?.[1]);
    if (Number.isNaN(at)) return new DOMRect();
    return new DOMRect((at % 3) * 200, Math.floor(at / 3) * 120, 196, 110);
  });

  it("down moves to the card below, up back, left and right by card", async () => {
    threeAcross();
    const { user } = await opened();
    await within(dialog()).findByText("Suggested for Shop · from what Prometheus has");
    const list = options();
    expect(list.length).toBeGreaterThan(4);
    await user.keyboard("{ArrowDown}");
    expect(active()).toBe(list[3]);
    notBody();
    await user.keyboard("{ArrowUp}");
    expect(active()).toBe(list[0]);
    await user.keyboard("{ArrowRight}");
    expect(active()).toBe(list[1]);
    await user.keyboard("{ArrowLeft}");
    expect(active()).toBe(list[0]);
    expect(document.activeElement).toBe(input());
  });

  it("left and right keep editing the typed text", async () => {
    threeAcross();
    const { user } = await opened();
    await user.keyboard("abc{ArrowLeft}");
    expect((input() as HTMLInputElement).selectionStart).toBe(2);
    expect(active()).toBe(options()[0]);
  });

  it("a suggestion on the dashboard says Added in the picker", async () => {
    const { user } = await opened();
    await within(dialog()).findByText("Suggested for Shop · from what Prometheus has");
    const first = options()[0];
    const title = first.querySelector("span > span")!.textContent!;
    await user.keyboard("{Enter}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Add panel" })).toBeNull());
    await user.keyboard("a");
    await waitFor(() => expect(document.activeElement).toBe(input()));
    await within(dialog()).findByText("Added");
    expect(options().filter((o) => o.textContent?.includes("Added"))).toHaveLength(1);
    expect(options().find((o) => o.textContent?.includes("Added"))!.textContent).toContain(title);
    // Typed text marks it too.
    await user.keyboard("requests");
    await waitFor(() => expect(options().some((o) => o.textContent?.includes("Added"))).toBe(true));
  });
});
