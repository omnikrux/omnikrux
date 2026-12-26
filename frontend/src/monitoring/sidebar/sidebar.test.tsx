import { readFileSync } from "node:fs";
import { resolve } from "node:path";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import type { GroupOut } from "../api/types";
import { readRecent, recordRecent } from "../home/recent";
import { installFakeMonitoringApi } from "../test/fakeMonitoringApi";
import { renderMonitoringApp, seedProject, tabsWith } from "../test/renderMonitoringApp";
import { seedDashboard, spec } from "../test/dashboardSeeds";
import { hitLine } from "../search/search";
import { treeRows } from "./treeModel";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const group = (id: string, name: string, projectIds: string[]): GroupOut =>
  ({ id, name, project_ids: projectIds, created_at: "2026-01-01T00:00:00Z", updated_at: "2026-01-01T00:00:00Z" });

function seedTwo(fallback?: Parameters<typeof installFakeMonitoringApi>[1]) {
  return installFakeMonitoringApi({
    projects: [seedProject("p1", "A", "kubernetes", { id: "c1", provider: "aks" }), seedProject("p2", "B")],
    groups: [group("g1", "Both", ["p1", "p2"])],
  }, fallback);
}

const tree = () => screen.getByRole("tree", { name: "Projects and groups" });
const rowTexts = () => [...tree().querySelectorAll<HTMLElement>("[data-row-kind]")].map((el) => `${el.dataset.rowKind}:${el.dataset.rowLabel}`);
const activeTab = () => within(screen.getByRole("tablist", { name: "Monitoring tabs" })).getAllByRole("tab").find((t) => t.getAttribute("aria-selected") === "true")!;
const find = () => screen.getByRole("combobox", { name: "Find anything" }) as HTMLInputElement;

describe("Monitoring sidebar", () => {
  it("sidebar lists sections, groups and projects", async () => {
    seedTwo();
    renderMonitoringApp();
    const nav = screen.getByRole("navigation", { name: "Monitoring" });
    expect(within(nav).getByText("Monitoring")).toBeTruthy();
    expect(within(nav).getByText("Alt 2")).toBeTruthy();
    expect(find().getAttribute("placeholder")).toBe("Find anything");
    await screen.findByRole("treeitem", { name: "Both" });
    expect(rowTexts()).toEqual(["section:Groups", "group:Both", "section:Projects", "project:A", "project:B"]);
    expect(screen.getByRole("button", { name: "Home" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("button", { name: "Explore" }).hasAttribute("aria-current")).toBe(false);
    // The colour dot follows the cluster's provider; a project of your own is lilac.
    const dot = (name: string) => screen.getByRole("treeitem", { name }).querySelector<HTMLElement>("[data-dot]")!.style.background;
    expect(dot("A")).toBe("var(--aks)");
    expect(dot("B")).toBe("var(--focus)");
  });

  it("shows the empty lines, the source count, and the + buttons open their pages", async () => {
    installFakeMonitoringApi({ sources: [] });
    renderMonitoringApp();
    expect(await screen.findByText("Combine projects into a group with +")).toBeTruthy();
    expect(screen.getByText("No projects yet")).toBeTruthy();
    expect(within(screen.getByRole("button", { name: /^Sources/ })).getByText("0")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "New project" }));
    await waitFor(() => expect(activeTab().textContent).toContain("New project"));
    fireEvent.click(screen.getByRole("button", { name: "New group" }));
    await waitFor(() => expect(activeTab().textContent).toContain("New group"));
  });

  it("arrow keys move through the tree and → opens a group", async () => {
    seedTwo();
    renderMonitoringApp();
    const groupRow = await screen.findByRole("treeitem", { name: "Both" });
    expect(groupRow.tabIndex).toBe(0);
    expect(screen.getByRole("treeitem", { name: "A" }).tabIndex).toBe(-1);
    groupRow.focus();
    expect(groupRow.getAttribute("aria-expanded")).toBe("false");
    fireEvent.keyDown(groupRow, { key: "ArrowRight" });
    expect(await screen.findByRole("treeitem", { name: "Go to project A" })).toBeTruthy();
    expect(screen.getByRole("treeitem", { name: "Go to project B" })).toBeTruthy();
    expect(groupRow.getAttribute("aria-expanded")).toBe("true");
    expect(document.activeElement).toBe(groupRow);
    expect(JSON.parse(localStorage.getItem("omnikrux.monitoring.sidebar") ?? "[]")).toEqual(["group:g1"]);
    fireEvent.keyDown(groupRow, { key: "ArrowDown" });
    const shortcut = screen.getByRole("treeitem", { name: "Go to project A" });
    expect(document.activeElement).toBe(shortcut);
    expect(shortcut.tabIndex).toBe(0);
    fireEvent.keyDown(shortcut, { key: "ArrowLeft" });
    expect(document.activeElement).toBe(groupRow);
    fireEvent.keyDown(groupRow, { key: "ArrowLeft" });
    expect(screen.queryByRole("treeitem", { name: "Go to project A" })).toBeNull();
    expect(document.activeElement).toBe(groupRow);
    // Down from the group skips the Projects heading; a project opens to its dashboards.
    fireEvent.keyDown(groupRow, { key: "ArrowDown" });
    const a = screen.getByRole("treeitem", { name: "A" });
    expect(document.activeElement).toBe(a);
    fireEvent.keyDown(a, { key: "ArrowRight" });
    expect(screen.getByText("No dashboards yet")).toBeTruthy();
    fireEvent.keyDown(a, { key: "ArrowUp" });
    expect(document.activeElement).toBe(groupRow);
    expect(document.activeElement).not.toBe(document.body);
  });

  it("a row removed under the keyboard hands it back to the tree", async () => {
    const api = seedTwo();
    const { client } = renderMonitoringApp();
    const b = await screen.findByRole("treeitem", { name: "B" });
    b.focus();
    api.state.projects = api.state.projects.filter((p) => p.id !== "p2");
    api.state.groups[0].project_ids = ["p1"];
    await client.invalidateQueries();
    await waitFor(() => expect(screen.queryByRole("treeitem", { name: "B" })).toBeNull());
    await waitFor(() => expect(document.activeElement?.getAttribute("role")).toBe("treeitem"));
  });

  it("Enter on a shortcut opens the project in the active tab", async () => {
    seedTwo();
    renderMonitoringApp();
    const groupRow = await screen.findByRole("treeitem", { name: "Both" });
    groupRow.focus();
    fireEvent.keyDown(groupRow, { key: "ArrowRight" });
    fireEvent.keyDown(groupRow, { key: "ArrowDown" });
    const shortcut = screen.getByRole("treeitem", { name: "Go to project A" });
    fireEvent.keyDown(shortcut, { key: "Enter" });
    await waitFor(() => expect(activeTab().textContent).toContain("A"));
    expect(within(screen.getByRole("tablist", { name: "Monitoring tabs" })).getAllByRole("tab")).toHaveLength(1);
    expect(readRecent().map((r) => `${r.kind}:${r.id}`)).toEqual(["project:p1"]);
    // Ctrl+Enter opens the group in a new tab, and the group is remembered as recent too.
    fireEvent.keyDown(groupRow, { key: "Enter", ctrlKey: true });
    await waitFor(() => expect(within(screen.getByRole("tablist", { name: "Monitoring tabs" })).getAllByRole("tab")).toHaveLength(2));
    await waitFor(() => expect(activeTab().textContent).toContain("Both"));
    await waitFor(() => expect(readRecent().map((r) => `${r.kind}:${r.id}`)).toEqual(["group:g1", "project:p1"]));
    // Ctrl+click on a project row opens a third tab.
    fireEvent.click(screen.getByRole("treeitem", { name: "B" }), { ctrlKey: true });
    await waitFor(() => expect(within(screen.getByRole("tablist", { name: "Monitoring tabs" })).getAllByRole("tab")).toHaveLength(3));
  });

  it("switching to a tab or reloading doesn't reorder Recently opened", async () => {
    seedTwo();
    recordRecent({ kind: "group", id: "g1" }, 2);
    recordRecent({ kind: "project", id: "p1" }, 1);
    const before = () => readRecent().map((r) => `${r.kind}:${r.id}`);
    expect(before()).toEqual(["group:g1", "project:p1"]);
    // The active tab shows project A as the app loads: shown, not opened.
    renderMonitoringApp({ tabs: tabsWith({ page: "project", id: "p1" }, { page: "group", id: "g1" }) });
    await screen.findByRole("treeitem", { name: "Both" });
    const strip = within(screen.getByRole("tablist", { name: "Monitoring tabs" }));
    await waitFor(() => expect(strip.getAllByRole("tab")[0].textContent).toContain("A"));
    fireEvent.click(strip.getAllByRole("tab")[1]);
    fireEvent.click(strip.getAllByRole("tab")[0]);
    await waitFor(() => expect(activeTab().textContent).toContain("A"));
    expect(before()).toEqual(["group:g1", "project:p1"]);
    // Opening it from the tree does record it.
    fireEvent.click(screen.getByRole("treeitem", { name: "A" }));
    expect(before()).toEqual(["project:p1", "group:g1"]);
  });

  it("slash focuses Find and Enter opens the top hit", async () => {
    seedTwo();
    renderMonitoringApp();
    await screen.findByRole("treeitem", { name: "Both" });
    // Home's own search takes the keyboard as it opens; "/" is for when it is elsewhere.
    (document.activeElement as HTMLElement).blur();
    fireEvent.keyDown(document.body, { key: "/" });
    expect(document.activeElement).toBe(find());
    fireEvent.change(find(), { target: { value: "bo" } });
    const list = screen.getByRole("listbox", { name: "Find results" });
    expect(within(list).getAllByRole("option")[0].textContent).toContain("Both");
    expect(find().getAttribute("aria-expanded")).toBe("true");
    fireEvent.keyDown(find(), { key: "Enter" });
    await waitFor(() => expect(activeTab().textContent).toContain("Both"));
    expect(find().value).toBe("");
    expect(document.activeElement).toBe(screen.getByRole("main"));
    // "/" typed into another field is that field's: Find doesn't take the keyboard.
    for (const tag of ["input", "textarea"] as const) {
      const field = document.body.appendChild(document.createElement(tag));
      field.focus();
      fireEvent.keyDown(field, { key: "/" });
      expect(document.activeElement).toBe(field);
      field.remove();
    }
  });

  it("Esc in Find clears, then returns to main", async () => {
    seedTwo();
    renderMonitoringApp();
    await screen.findByRole("treeitem", { name: "Both" });
    find().focus();
    fireEvent.change(find(), { target: { value: "A" } });
    fireEvent.keyDown(find(), { key: "Escape" });
    expect(find().value).toBe("");
    expect(document.activeElement).toBe(find());
    fireEvent.keyDown(find(), { key: "Escape" });
    expect(document.activeElement).toBe(screen.getByRole("main"));
  });

  it("find says nothing while it is empty", async () => {
    installFakeMonitoringApi({
      projects: Array.from({ length: 10 }, (_, i) => seedProject(`p${i}`, `Shop ${i}`)),
    });
    renderMonitoringApp();
    await screen.findByRole("treeitem", { name: "Shop 0" });
    const findArea = find().closest("div")!.parentElement!;
    // Empty: no live line at all, so nothing is announced.
    expect(within(findArea).queryByRole("status")).toBeNull();
    find().focus();
    expect(within(findArea).queryByRole("status")).toBeNull();
    // More than eight match: eight are listed and the rest are counted.
    fireEvent.change(find(), { target: { value: "shop" } });
    expect(within(screen.getByRole("listbox", { name: "Find results" })).getAllByRole("option")).toHaveLength(8);
    expect(within(findArea).getByRole("status").textContent).toBe("2 more: keep typing to narrow them down.");
    // A page is found by name, its line says what it is once.
    fireEvent.change(find(), { target: { value: "explo" } });
    const hit = within(screen.getByRole("listbox", { name: "Find results" })).getByRole("option");
    expect(hit.textContent).toBe("ExplorePage");
    expect(within(findArea).getByRole("status").textContent).toBe("");
    fireEvent.change(find(), { target: { value: "zzz" } });
    expect(within(findArea).getByRole("status").textContent).toBe("Nothing matches “zzz”.");
    fireEvent.change(find(), { target: { value: "" } });
    expect(within(findArea).queryByRole("status")).toBeNull();
    expect(document.activeElement).toBe(find());
  });

  it("long names in the tree and the New dashboards line carry their full text", async () => {
    const LONG = "A project whose name is far too long for the sidebar to show whole";
    installFakeMonitoringApi({ projects: [seedProject("p1", LONG)] });
    renderMonitoringApp({ tabs: tabsWith({ page: "project", id: "p1" }) });
    const row = await screen.findByRole("treeitem", { name: LONG });
    expect(row.querySelector(`[title="${LONG}"]`)?.textContent).toBe(LONG);
    await waitFor(() => expect(document.querySelector("[data-new-dashboard-note]")?.getAttribute("title")).toBe(`New dashboards go to ${LONG}`));
  });

  it("Find subtitles name the cluster, not its id", async () => {
    seedTwo(async (url) => new Response(JSON.stringify(url === "/api/clusters" ? [{ id: "c1", name: "East cluster", provider: "aks" }] : []), {
      status: 200, headers: { "content-type": "application/json" },
    }));
    renderMonitoringApp();
    await screen.findByRole("treeitem", { name: "Both" });
    find().focus();
    fireEvent.change(find(), { target: { value: "A" } });
    await waitFor(() => expect(screen.getByRole("option", { name: /^AProject/ }).textContent).toContain("Kubernetes · East cluster"));
  });

  it("opening a dashboard from Find reveals and marks it in the tree", async () => {
    const A = { kind: "project" as const, id: "p1", name: "A" };
    const BOTH = { kind: "group" as const, id: "g1", name: "Both" };
    installFakeMonitoringApi({
      projects: [seedProject("p1", "A"), seedProject("p2", "B")],
      groups: [group("g1", "Both", ["p1", "p2"])],
      dashboards: {
        d1: seedDashboard("d1", A, spec("Alpha", [])),
        d3: seedDashboard("d3", BOTH, spec("Overview", [])),
        "ready:p1:logs": seedDashboard("ready:p1:logs", A, spec("Logs overview", []), true),
      },
      readyMade: { p1: [{ key: "logs", id: "ready:p1:logs", title: "Logs overview", description: "", missing: [], notes: [], checked: true, check_message: null }] },
    });
    const scrolled: [Element, unknown][] = [];
    const had = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView");
    const rect = Element.prototype.getBoundingClientRect;
    Element.prototype.scrollIntoView = function (this: Element, arg?: boolean | ScrollIntoViewOptions) { scrolled.push([this, arg]); };
    // The tree shows 0 to 400 px; every row sits below that, out of view.
    Element.prototype.getBoundingClientRect = function (this: Element) {
      const [top, bottom] = this.getAttribute("role") === "treeitem" ? [900, 920] : [0, 400];
      return { top, bottom, left: 0, right: 240, width: 240, height: bottom - top, x: 0, y: top, toJSON() {} } as DOMRect;
    };
    try {
      renderMonitoringApp();
      await screen.findByRole("treeitem", { name: "Both" });
      // Everything folded: the dashboard has no row yet.
      expect(screen.queryByRole("treeitem", { name: "Logs overview, ready-made" })).toBeNull();
      find().focus();
      fireEvent.change(find(), { target: { value: "logs over" } });
      fireEvent.keyDown(find(), { key: "Enter" });
      await waitFor(() => expect(activeTab().textContent).toContain("Logs overview"));
      // Its project opens to it, the row is the current page and is scrolled into view; the
      // keyboard stays with the page.
      const row = await screen.findByRole("treeitem", { name: "Logs overview, ready-made" });
      expect(row.getAttribute("aria-current")).toBe("page");
      expect(screen.getByRole("treeitem", { name: "A" }).getAttribute("aria-expanded")).toBe("true");
      await waitFor(() => expect(scrolled.some(([el, arg]) => el === row && JSON.stringify(arg) === JSON.stringify({ block: "nearest" }))).toBe(true));
      const page = document.querySelector("[data-monitoring-page]") as HTMLElement;
      await waitFor(() => expect(document.activeElement === screen.getByRole("main") || page.contains(document.activeElement)).toBe(true));
      expect(tree().contains(document.activeElement)).toBe(false);
      expect(document.activeElement).not.toBe(document.body);
      // A group's dashboard in a new tab: the group opens to it.
      fireEvent.change(find(), { target: { value: "overview" } });
      fireEvent.keyDown(find(), { key: "Enter", ctrlKey: true });
      await waitFor(() => expect(activeTab().textContent).toContain("Overview"));
      const overview = await screen.findByRole("treeitem", { name: "Overview" });
      await waitFor(() => expect(overview.getAttribute("aria-current")).toBe("page"));
      expect(screen.getByRole("treeitem", { name: "Both" }).getAttribute("aria-expanded")).toBe("true");
      expect(document.activeElement).not.toBe(document.body);
      // Back to the first tab: its row is marked and scrolled to again.
      scrolled.length = 0;
      fireEvent.click(within(screen.getByRole("tablist", { name: "Monitoring tabs" })).getAllByRole("tab")[0]);
      await waitFor(() => expect(screen.getByRole("treeitem", { name: "Logs overview, ready-made" }).getAttribute("aria-current")).toBe("page"));
      await waitFor(() => expect(scrolled.some(([el]) => el === screen.getByRole("treeitem", { name: "Logs overview, ready-made" }))).toBe(true));
      expect(screen.getByRole("treeitem", { name: "Overview" }).hasAttribute("aria-current")).toBe(false);
      expect(document.activeElement).not.toBe(document.body);
    } finally {
      Element.prototype.getBoundingClientRect = rect;
      if (had) Object.defineProperty(Element.prototype, "scrollIntoView", had);
      else delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });

  it("the drawer's tree scrolls to the open page's row when it opens", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("900px"), media: q, addEventListener() {}, removeEventListener() {} }));
    const A = { kind: "project" as const, id: "p1", name: "A" };
    installFakeMonitoringApi({
      projects: [seedProject("p1", "A"), seedProject("p2", "B")],
      dashboards: { "ready:p1:logs": seedDashboard("ready:p1:logs", A, spec("Logs overview", []), true) },
      readyMade: { p1: [{ key: "logs", id: "ready:p1:logs", title: "Logs overview", description: "", missing: [], notes: [], checked: true, check_message: null }] },
    });
    const scrolled: [Element, unknown][] = [];
    const had = Object.getOwnPropertyDescriptor(Element.prototype, "scrollIntoView");
    const rect = Element.prototype.getBoundingClientRect;
    Element.prototype.scrollIntoView = function (this: Element, arg?: boolean | ScrollIntoViewOptions) { scrolled.push([this, arg]); };
    // A folded drawer has no box at all; open, its tree shows 0 to 400 px and the rows sit below.
    Element.prototype.getBoundingClientRect = function (this: Element) {
      const [top, bottom] = this.closest("nav[hidden]") ? [0, 0] : this.getAttribute("role") === "treeitem" ? [900, 920] : [0, 400];
      return { top, bottom, left: 0, right: 240, width: bottom === 0 ? 0 : 240, height: bottom - top, x: 0, y: top, toJSON() {} } as DOMRect;
    };
    try {
      renderMonitoringApp();
      const toggle = () => screen.getByRole("button", { name: "Projects and pages" });
      fireEvent.click(toggle());
      await screen.findByRole("treeitem", { name: "A" });
      fireEvent.change(find(), { target: { value: "logs over" } });
      fireEvent.keyDown(find(), { key: "Enter" });
      // The drawer closes with the dashboard open: nothing to scroll while it is folded.
      await waitFor(() => expect(activeTab().textContent).toContain("Logs overview"));
      expect(toggle().getAttribute("aria-expanded")).toBe("false");
      await waitFor(() => expect(document.getElementById(toggle().getAttribute("aria-controls")!)!.querySelector('[aria-current="page"][role="treeitem"]')).not.toBeNull());
      expect(scrolled.filter(([el]) => el.getAttribute("role") === "treeitem")).toEqual([]);
      expect(document.activeElement).not.toBe(document.body);
      // Opened again: its tree scrolls to the open page's row.
      fireEvent.click(toggle());
      const row = screen.getByRole("treeitem", { name: "Logs overview, ready-made" });
      await waitFor(() => expect(scrolled.some(([el, arg]) => el === row && JSON.stringify(arg) === JSON.stringify({ block: "nearest" }))).toBe(true));
      expect(document.activeElement).not.toBe(document.body);
    } finally {
      Element.prototype.getBoundingClientRect = rect;
      if (had) Object.defineProperty(Element.prototype, "scrollIntoView", had);
      else delete (Element.prototype as { scrollIntoView?: unknown }).scrollIntoView;
    }
  });

  it("the new-dashboard line follows the page", async () => {
    seedTwo();
    // Opened before: B. Home has no owner of its own, so the line doesn't name B.
    recordRecent({ kind: "project", id: "p2" }, 1);
    renderMonitoringApp();
    const note = () => document.querySelector("[data-new-dashboard-note]")!;
    await screen.findByRole("treeitem", { name: "Both" });
    await waitFor(() => expect(note().textContent).toBe("Pick where it goes when you create it."));
    fireEvent.click(screen.getByRole("treeitem", { name: "A" }));
    await waitFor(() => expect(note().textContent).toBe("New dashboards go to A"));
    fireEvent.click(screen.getByRole("button", { name: "Home" }));
    await waitFor(() => expect(note().textContent).toBe("Pick where it goes when you create it."));
    expect(note().hasAttribute("title")).toBe(false);
    // The dialog still offers the most recent one.
    fireEvent.click(within(screen.getByRole("navigation", { name: "Monitoring" })).getByRole("button", { name: "New dashboard" }));
    const dialog = await screen.findByRole("dialog", { name: "New dashboard" });
    expect((within(dialog).getByLabelText("Goes to") as HTMLSelectElement).value).toBe("project:p1");
    fireEvent.click(within(dialog).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(document.activeElement).not.toBe(document.body);
    fireEvent.click(screen.getByRole("treeitem", { name: "Both" }));
    await waitFor(() => expect(note().textContent).toBe("New dashboards go to Both"));
    fireEvent.click(screen.getByRole("button", { name: "Alerts" }));
    await waitFor(() => expect(note().textContent).toBe("Pick where it goes when you create it."));
  });

  it("the Find box spans the drawer at 375 px", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: q.includes("900px"), media: q, addEventListener() {}, removeEventListener() {} }));
    seedTwo();
    renderMonitoringApp();
    fireEvent.click(screen.getByRole("button", { name: "Projects and pages" }));
    await screen.findByRole("treeitem", { name: "Both" });
    const box = find().closest("[data-find]")!;
    expect(box.getAttribute("data-span")).toBe("drawer");
    expect(find().getAttribute("placeholder")).toBe("Find anything");
    expect(document.activeElement).not.toBe(document.body);
    cleanup();
    vi.unstubAllGlobals();
    // A wide window: the sidebar's own column, no drawer.
    seedTwo();
    renderMonitoringApp();
    await screen.findByRole("treeitem", { name: "Both" });
    expect(find().closest("[data-find]")!.hasAttribute("data-span")).toBe(false);
  });

  it("find results keep the whole project name", async () => {
    const DEV = { kind: "project" as const, id: "p1", name: "M6 walkthrough dev" };
    const SECOND = { kind: "project" as const, id: "p2", name: "M6 walkthrough second" };
    const logs = (p: string) => ({ key: "logs" as const, id: `ready:${p}:logs`, title: "Logs overview", description: "", missing: [], notes: [], checked: true, check_message: null });
    installFakeMonitoringApi({
      projects: [seedProject("p1", DEV.name), seedProject("p2", SECOND.name)],
      dashboards: {
        "ready:p1:logs": seedDashboard("ready:p1:logs", DEV, spec("Logs overview", []), true),
        "ready:p2:logs": seedDashboard("ready:p2:logs", SECOND, spec("Logs overview", []), true),
      },
      readyMade: { p1: [logs("p1")], p2: [logs("p2")] },
    });
    renderMonitoringApp();
    await screen.findByRole("treeitem", { name: SECOND.name });
    find().focus();
    fireEvent.change(find(), { target: { value: "logs" } });
    const hits = await waitFor(() => {
      const found = within(screen.getByRole("listbox", { name: "Find results" })).getAllByRole("option");
      expect(found).toHaveLength(2);
      return found;
    });
    // Line 1 the title; line 2 the kind (which shortens first) and the owner, whole, in its own part.
    expect(hits.map((h) => h.querySelector("[data-hit-owner]")?.textContent)).toEqual([DEV.name, SECOND.name]);
    expect(hits.map((h) => h.querySelector("[data-hit-kind]")?.textContent)).toEqual(["Ready-made view", "Ready-made view"]);
    expect(hits[1].querySelector("[data-hit-line]")?.getAttribute("title")).toBe(`Ready-made view · ${SECOND.name}`);
    expect(hitLine({ kind: "dashboard", id: "d", name: "X", subtitle: "Dashboard · Shop", owner: "Shop", view: { page: "dashboard", id: "d" } }))
      .toEqual({ kind: "Dashboard", owner: "Shop" });
    expect(hitLine({ kind: "page", id: "home", name: "Home", subtitle: "Page", view: { page: "home" } })).toEqual({ kind: "Page", owner: null });
    expect(document.activeElement).toBe(find());
  });

  it("a find result's kind and project name are never cut: the name wraps", () => {
    const css = readFileSync(resolve(process.cwd(), "src/monitoring/sidebar/Sidebar.module.css"), "utf8");
    const rule = (name: string) => new RegExp(`\\.${name} \\{([^}]*)\\}`).exec(css)?.[1] ?? "";
    const owner = rule("hitOwner");
    // At any width (1600, 700 and 375 px alike) the owner keeps every letter: no cap, no ellipsis.
    expect(owner).not.toMatch(/max-width/);
    expect(owner).not.toMatch(/text-overflow/);
    expect(owner).not.toMatch(/overflow: hidden/);
    expect(owner).toMatch(/white-space: normal/);
    expect(owner).toMatch(/overflow-wrap: anywhere/);
    // The kind ("Ready-made view") never shrinks.
    expect(rule("hitKind")).toMatch(/flex: none/);
    expect(rule("hitKind")).not.toMatch(/text-overflow/);
  });

  it("treeRows lays out the sections", () => {
    const out = treeRows({
      projects: [{ id: "p1", name: "A", kind: "custom", cluster_id: null, color: "custom", dashboards: [] }],
      groups: [{ id: "g1", name: "G", project_ids: ["p1"], dashboards: [] }],
      source_count: 0,
    }, new Set(["group:g1", "project:p1"]));
    expect(out.map((r) => [r.kind, r.level, r.label])).toEqual([
      ["section", 0, "Groups"], ["group", 0, "G"], ["shortcut", 1, "A"],
      ["section", 0, "Projects"], ["project", 0, "A"], ["empty", 1, "No dashboards yet"],
    ]);
  });
  it("tree lists dashboards then ready-made views", async () => {
    const A = { kind: "project" as const, id: "p1", name: "A" };
    const BOTH = { kind: "group" as const, id: "g1", name: "Both" };
    installFakeMonitoringApi({
      projects: [seedProject("p1", "A"), seedProject("p2", "B")],
      groups: [group("g1", "Both", ["p1", "p2"])],
      dashboards: {
        d1: seedDashboard("d1", A, spec("Zeta", [])),
        d2: seedDashboard("d2", A, spec("Alpha", [])),
        d3: seedDashboard("d3", BOTH, spec("Overview", [])),
        "ready:p1:nodes": seedDashboard("ready:p1:nodes", A, spec("Node health", []), true),
      },
      readyMade: { p1: [{ key: "nodes", id: "ready:p1:nodes", title: "Node health", description: "", missing: [], notes: [], checked: true, check_message: null }] },
    });
    localStorage.setItem("omnikrux.monitoring.sidebar", JSON.stringify(["group:g1", "project:p1", "project:p2"]));
    renderMonitoringApp();
    await screen.findByRole("treeitem", { name: "Overview" });
    expect(rowTexts()).toEqual([
      "section:Groups", "group:Both", "shortcut:A", "shortcut:B", "dashboard:Overview",
      "section:Projects", "project:A", "dashboard:Alpha", "dashboard:Zeta", "subheading:Ready-made", "dashboard:Node health",
      "project:B", "empty:No dashboards yet",
    ]);
    const ready = screen.getByRole("treeitem", { name: "Node health, ready-made" });
    expect(ready.querySelector("svg[aria-hidden='true']")).not.toBeNull();
    expect(screen.getByRole("treeitem", { name: "Alpha" }).querySelector("svg")).toBeNull();
    expect(within(ready).queryByText("ready-made")).toBeNull();
    // Enter opens the dashboard in this tab; its row is the current page.
    const alpha = screen.getByRole("treeitem", { name: "Alpha" });
    alpha.focus();
    fireEvent.keyDown(alpha, { key: "Enter" });
    await waitFor(() => expect(activeTab().textContent).toContain("Alpha"));
    await waitFor(() => expect(screen.getByRole("treeitem", { name: "Alpha" }).getAttribute("aria-current")).toBe("page"));
    expect(screen.getByRole("treeitem", { name: "Zeta" }).hasAttribute("aria-current")).toBe(false);
    // A group's dashboard opens from the group too; ← goes back to the group.
    const overview = screen.getByRole("treeitem", { name: "Overview" });
    overview.focus();
    fireEvent.keyDown(overview, { key: "ArrowLeft" });
    expect(document.activeElement).toBe(screen.getByRole("treeitem", { name: "Both" }));
    fireEvent.click(overview);
    await waitFor(() => expect(activeTab().textContent).toContain("Overview"));
    await waitFor(() => expect(screen.getByRole("treeitem", { name: "Overview" }).getAttribute("aria-current")).toBe("page"));
  });

  it("treeRows gives dashboard rows their view and ready-made flag", () => {
    const out = treeRows({
      projects: [{ id: "p1", name: "A", kind: "custom", cluster_id: null, color: "custom", dashboards: [
        { id: "ready:p1:nodes", title: "Node health", ready_made: true }, { id: "d1", title: "Mine", ready_made: false },
      ] }],
      groups: [{ id: "g1", name: "G", project_ids: ["p1"], dashboards: [{ id: "d2", title: "Shared", ready_made: false }] }],
      source_count: 0,
    }, new Set(["group:g1", "project:p1"]));
    expect(out.filter((r) => r.kind === "dashboard").map((r) => [r.label, r.view, r.readyMade])).toEqual([
      ["Shared", { page: "dashboard", id: "d2" }, false],
      ["Mine", { page: "dashboard", id: "d1" }, false],
      ["Node health", { page: "dashboard", id: "ready:p1:nodes" }, true],
    ]);
  });

  it("the sidebar Alerts item counts firing alerts", async () => {
    const api = seedTwo();
    api.state.overview = { ...api.state.overview, counts: { ...api.state.overview.counts, rules: 4, firing: 3 } };
    renderMonitoringApp();
    const item = await screen.findByRole("button", { name: "Alerts, 3 firing" });
    expect(item.textContent).toContain("3");
  });

  it("the sidebar Alerts item has no count when nothing fires", async () => {
    seedTwo();
    renderMonitoringApp();
    await screen.findByRole("treeitem", { name: "Both" });
    const item = screen.getByRole("button", { name: "Alerts" });
    expect(item.textContent).toBe("Alerts");
  });

  it("the sidebar has a Servers item that opens the Servers page", async () => {
    seedTwo();
    renderMonitoringApp();
    await screen.findByRole("treeitem", { name: "Both" });
    fireEvent.click(screen.getByRole("button", { name: "Servers" }));
    expect(await screen.findByRole("region", { name: "Servers" })).toBeTruthy();
  });

  it("the sidebar shows no count when the overview can't be read", async () => {
    const api = seedTwo();
    api.state.overview = { ...api.state.overview, counts: { ...api.state.overview.counts, firing: 3 } };
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) =>
      String(url).includes("/alerts/overview") ? Promise.resolve(new Response("{}", { status: 500 })) : real(url, init));
    renderMonitoringApp();
    await screen.findByRole("treeitem", { name: "Both" });
    expect(screen.getByRole("button", { name: "Alerts" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /firing/ })).toBeNull();
  });

  it("the Import icon opens Import for the current project", async () => {
    seedTwo();
    const app = renderMonitoringApp({ tabs: tabsWith({ page: "project", id: "p2" }) });
    await screen.findByRole("treeitem", { name: "Both" });
    const icon = screen.getByRole("button", { name: "Import" });
    expect(icon.hasAttribute("aria-disabled")).toBe(false);
    expect(icon.getAttribute("title")).toBe("Import dashboards (I)");
    expect(icon.getAttribute("aria-keyshortcuts")).toBe("i");
    // Ctrl+click: a new tab, for the open project; this one stays.
    fireEvent.click(icon, { ctrlKey: true });
    await waitFor(() => expect(app.current().tabs).toHaveLength(2));
    expect(app.current().tabs[1].view).toEqual({ page: "import", target: { kind: "project", id: "p2" } });
    fireEvent.click(within(screen.getByRole("tablist", { name: "Monitoring tabs" })).getAllByRole("tab")[0]);
    await waitFor(() => expect(app.current().active).toBe("start0"));
    expect(app.current().tabs[0].view).toEqual({ page: "project", id: "p2" });
    // A click: in the active tab.
    fireEvent.click(screen.getByRole("button", { name: "Import" }));
    await waitFor(() => expect(app.current().tabs[0].view).toEqual({ page: "import", target: { kind: "project", id: "p2" } }));
    expect(app.current().tabs[0].back).toContainEqual({ page: "project", id: "p2" });
    expect(app.current().tabs).toHaveLength(2);
  });

  it("the Import icon on the Import page keeps its target", async () => {
    seedTwo();
    const app = renderMonitoringApp({ tabs: tabsWith({ page: "import", target: { kind: "group", id: "g1" } }) });
    await screen.findByRole("treeitem", { name: "Both" });
    fireEvent.click(screen.getByRole("button", { name: "Import" }), { ctrlKey: true });
    await waitFor(() => expect(app.current().tabs).toHaveLength(2));
    expect(app.current().tabs[1].view).toEqual({ page: "import", target: { kind: "group", id: "g1" } });
    // New dashboards from here go there too.
    expect(screen.getByText("Both", { selector: "b" })).toBeTruthy();
  });

  it("the Import icon stays on with no project", async () => {
    installFakeMonitoringApi({ projects: [] });
    const app = renderMonitoringApp();
    expect(await screen.findByText("Set up a project first.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Import" }));
    await waitFor(() => expect(app.current().tabs[0].view).toEqual({ page: "import" }));
  });

  it("ready-made views sit under a Ready-made heading", () => {
    const out = treeRows({
      projects: [{ id: "p1", name: "A", kind: "custom", cluster_id: null, color: "custom", dashboards: [
        { id: "ready:p1:logs", title: "Logs overview", ready_made: true }, { id: "d1", title: "Mine", ready_made: false },
      ] }],
      groups: [], source_count: 0,
    }, new Set(["project:p1"]));
    expect(out.filter((r) => r.level === 1).map((r) => [r.kind, r.label])).toEqual([
      ["dashboard", "Mine"], ["subheading", "Ready-made"], ["dashboard", "Logs overview"],
    ]);
    const none = treeRows({
      projects: [{ id: "p1", name: "A", kind: "custom", cluster_id: null, color: "custom", dashboards: [{ id: "d1", title: "Mine", ready_made: false }] }],
      groups: [], source_count: 0,
    }, new Set(["project:p1"]));
    expect(none.some((r) => r.kind === "subheading")).toBe(false);
  });

  it("arrow keys skip the Ready-made heading", async () => {
    const A = { kind: "project" as const, id: "p1", name: "A" };
    installFakeMonitoringApi({
      projects: [seedProject("p1", "A")],
      dashboards: { "ready:p1:nodes": seedDashboard("ready:p1:nodes", A, spec("Node health", []), true) },
      readyMade: { p1: [{ key: "nodes", id: "ready:p1:nodes", title: "Node health", description: "", missing: [], notes: [], checked: true, check_message: null }] },
    });
    localStorage.setItem("omnikrux.monitoring.sidebar", JSON.stringify(["project:p1"]));
    renderMonitoringApp();
    const project = await screen.findByRole("treeitem", { name: "A" });
    await screen.findByRole("treeitem", { name: "Node health, ready-made" });
    expect(tree().querySelector("[data-row-kind='subheading']")?.getAttribute("role")).toBe("none");
    project.focus();
    fireEvent.keyDown(project, { key: "ArrowRight" });
    const ready = screen.getByRole("treeitem", { name: "Node health, ready-made" });
    expect(document.activeElement).toBe(ready);
    fireEvent.keyDown(ready, { key: "ArrowUp" });
    expect(document.activeElement).toBe(project);
    fireEvent.keyDown(project, { key: "ArrowDown" });
    expect(document.activeElement).toBe(ready);
    expect(document.activeElement).not.toBe(document.body);
  });

  it("a saved dashboard and a ready-made view with one name are told apart", async () => {
    const A = { kind: "project" as const, id: "p1", name: "A" };
    installFakeMonitoringApi({
      projects: [seedProject("p1", "A")],
      dashboards: {
        d1: seedDashboard("d1", A, spec("Cluster health", [])),
        "ready:p1:cluster": seedDashboard("ready:p1:cluster", A, spec("Cluster health", []), true),
      },
      readyMade: { p1: [{ key: "cluster", id: "ready:p1:cluster", title: "Cluster health", description: "", missing: [], notes: [], checked: true, check_message: null }] },
    });
    localStorage.setItem("omnikrux.monitoring.sidebar", JSON.stringify(["project:p1"]));
    renderMonitoringApp();
    await screen.findByRole("treeitem", { name: "Cluster health, ready-made" });
    expect(screen.getAllByText("Cluster health")).toHaveLength(2);
    expect(screen.getByRole("treeitem", { name: "Cluster health" })).toBeTruthy();
    expect(rowTexts().slice(-3)).toEqual(["dashboard:Cluster health", "subheading:Ready-made", "dashboard:Cluster health"]);
  });
});
