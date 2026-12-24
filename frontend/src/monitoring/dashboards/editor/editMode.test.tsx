import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { installFakeMonitoringApi, type FakeMonitoringApi } from "../../test/fakeMonitoringApi";
import { linkedProject, panel, seedDashboard, spec } from "../../test/dashboardSeeds";
import { renderMonitoringApp, tabsWith } from "../../test/renderMonitoringApp";
import type { DashboardSpec } from "../schema";
import { editSessions } from "./useDashboardEditor";
import { writeDraft } from "../drafts/draftStore";
import { placePanel } from "../layout";

// The chart chunk as a stub.
vi.mock("../layout", async (importOriginal) => {
  const real = await importOriginal<typeof import("../layout")>();
  return { ...real, placePanel: vi.fn(real.placePanel) };
});

vi.mock("../../charts", async () => {
  const { createElement } = await import("react");
  return { default: ({ data }: { data: { series: unknown[] } }) => createElement("span", null, `chart ${data.series.length}`) };
});

// CodeMirror doesn't run in jsdom: the diff draws both sides as text.
vi.mock("../../../features/actions/lazyCodeMirror", () => ({
  loadCodeMirror: () => Promise.resolve({
    mergeView: (parent: HTMLElement, before: string, after: string) => {
      const a = document.createElement("pre");
      a.dataset.testid = "diff-before";
      a.textContent = before;
      const b = document.createElement("pre");
      b.dataset.testid = "diff-after";
      b.textContent = after;
      parent.append(a, b);
      return { destroy: () => parent.replaceChildren() };
    },
    editor: () => ({ destroy: () => {}, focus: () => {} }),
  }),
}));

// Edit sessions outlive the page (switching app and back resumes them); each test starts clean.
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

const puts = (api: FakeMonitoringApi) => api.requests.filter((r) => r.method === "PUT" && r.url.startsWith("/api/monitoring/dashboards/"));
const batches = (api: FakeMonitoringApi) => api.requests.filter((r) => r.url === "/api/monitoring/query/batch");
const panels = () => screen.getByRole("group", { name: "Panels" });
const tile = (title: string) => {
  const found = within(panels()).getAllByRole("region").find((t) => t.getAttribute("aria-label")?.startsWith(`${title},`));
  if (!found) throw new Error(`no tile ${title}`);
  return found;
};
const notBody = () => expect(document.activeElement).not.toBe(document.body);

async function editing(api = shop()) {
  const user = userEvent.setup();
  const app = renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
  const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
  await waitFor(() => expect(document.activeElement).toBe(title));
  await screen.findAllByText("chart 1");
  await user.keyboard("e");
  await screen.findByRole("button", { name: "Save dashboard" });
  return { user, api, app };
}

describe("Edit mode", () => {
  it("Edit by key shows the edit bar with Save dashboard", async () => {
    const { api } = await editing();
    expect(screen.getByText("Editing")).toBeTruthy();
    const save = screen.getByRole("button", { name: "Save dashboard" });
    expect(save.getAttribute("aria-keyshortcuts")).toBe("Control+S");
    expect(screen.getByRole("button", { name: "Discard" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Edit" })).toBeNull();
    // Time and refresh stay.
    expect(screen.getByRole("button", { name: "Last 6 hours" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Refresh now" })).toBeTruthy();
    // The keyboard lands on the first tile; one tile is in the Tab order.
    expect(document.activeElement).toBe(tile("Requests"));
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 1, row 1");
    expect(tile("Requests").tabIndex).toBe(0);
    expect(tile("Errors").tabIndex).toBe(-1);
    expect(within(tile("Requests")).getByRole("button", { name: "Move Requests" })).toBeTruthy();
    expect(within(tile("Requests")).getByRole("button", { name: "Resize Requests" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Add panel" })).toBeTruthy();
    // Entering edit mode re-runs nothing (one batch per panel, from opening).
    await new Promise((r) => setTimeout(r, 30));
    expect(batches(api)).toHaveLength(2);
  });

  it("arrow keys move between tiles; Shift+Right moves the panel and is announced", async () => {
    const { user } = await editing();
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(tile("Errors"));
    expect(tile("Errors").tabIndex).toBe(0);
    await user.keyboard("{ArrowLeft}");
    expect(document.activeElement).toBe(tile("Requests"));
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 2, row 1");
    expect(await screen.findByText('Moved "Requests" to column 2, row 1.')).toBeTruthy();
    expect(document.activeElement).toBe(tile("Requests"));
  });

  it("a title another dashboard has in another case is refused, and the refusal goes once it changes (R11)", async () => {
    const api = shop();
    api.state.dashboards.d2 = seedDashboard("d2", SHOP, spec("Cluster health", []));
    const { user } = await editing(api);
    const field = screen.getByRole("textbox", { name: "Dashboard title" });
    await user.clear(field);
    await user.type(field, "cluster HEALTH");
    const taken = 'A dashboard named "Cluster health" already exists. Pick another name.';
    expect(field.getAttribute("aria-invalid")).toBe("true");
    expect(screen.getAllByText(taken)).toHaveLength(1);
    await user.keyboard("{Control>}s{/Control}");
    await waitFor(() => expect(puts(api)).toHaveLength(1));
    await waitFor(() => expect(screen.getAllByText(taken)).toHaveLength(2));
    // Changed: the field and the save's refusal both stop saying it.
    await user.type(field, " 2");
    expect(screen.queryByText(taken)).toBeNull();
    expect(field.getAttribute("aria-invalid")).toBeNull();
  });

  it("a move that can't happen says why (R45)", async () => {
    const { user } = await editing();
    // Free space below, but panels sit as high as they can.
    await user.keyboard("{Shift>}{ArrowDown}{/Shift}");
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 1, row 1");
    expect(await screen.findByText(/^"Requests" can't move down into empty space: panels sit as high as they can\./)).toBeTruthy();
    await user.keyboard("{Shift>}{ArrowLeft}{/Shift}");
    expect(await screen.findByText('"Requests" is already at the left edge.')).toBeTruthy();
    expect(document.activeElement).toBe(tile("Requests"));
  });

  it("Ctrl+Shift+Right widens the panel", async () => {
    const { user } = await editing();
    await user.keyboard("{Control>}{Shift>}{ArrowRight}{/Shift}{/Control}");
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 9 by 8, column 1, row 1");
    expect(await screen.findByText('Resized "Requests" to 9 by 8.')).toBeTruthy();
    expect(document.activeElement).toBe(tile("Requests"));
  });

  it("a opens Add panel; Empty panel adds one and focuses Query A", async () => {
    const { user } = await editing();
    await user.keyboard("a");
    const search = await screen.findByRole("combobox", { name: "What do you want to see" });
    await waitFor(() => expect(document.activeElement).toBe(search));
    await user.keyboard("{Control>}{End}{/Control}{Enter}");
    expect(screen.queryByRole("dialog", { name: "Add panel" })).toBeNull();
    // The free spot for 12 by 8: a new row under the two panels.
    expect(tile("New panel").getAttribute("aria-label")).toBe("New panel, 12 by 8, column 1, row 9");
    const field = await screen.findByRole("textbox", { name: "Query A" });
    await waitFor(() => expect(document.activeElement).toBe(field));
    expect(screen.getByRole("complementary", { name: "Panel settings" })).toBeTruthy();
    // Esc in the settings goes back to the tile.
    await user.keyboard("{Escape}");
    expect(document.activeElement).toBe(tile("New panel"));
  });

  it("clicking the Add panel tile opens Add panel; Empty panel adds one there", async () => {
    const { user } = await editing();
    await user.click(screen.getByRole("button", { name: "Add panel" }));
    const dialog = await screen.findByRole("dialog", { name: "Add panel" });
    await user.click(within(dialog).getByRole("option", { name: "Empty panel" }));
    expect(tile("New panel")).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("textbox", { name: "Query A" })));
  });

  it("Ctrl+Delete removes the tile and says Ctrl+Z brings it back", async () => {
    const { user } = await editing();
    await user.keyboard("{Control>}{Delete}{/Control}");
    expect(within(panels()).getAllByRole("region")).toHaveLength(1);
    expect(await screen.findByText('Removed "Requests". Ctrl+Z brings it back.')).toBeTruthy();
    expect(document.activeElement).toBe(tile("Errors"));
  });

  it("Esc on a tile goes to Save dashboard", async () => {
    const { user } = await editing();
    await user.keyboard("{Escape}");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Save dashboard" }));
    expect(screen.getByText("Editing")).toBeTruthy();
  });

  it("Ctrl+S saves and returns focus to Edit", async () => {
    const { user, api } = await editing();
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    const runs = batches(api).length;
    await user.keyboard("{Control>}s{/Control}");
    const edit = await screen.findByRole("button", { name: "Edit" });
    await waitFor(() => expect(document.activeElement).toBe(edit));
    expect(puts(api)).toHaveLength(1);
    const body = puts(api)[0].body as { base_version: number; spec: DashboardSpec };
    expect(body.base_version).toBe(1);
    expect(body.spec.panels.find((p) => p.id === "p-1")?.layout).toEqual({ x: 1, y: 0, w: 8, h: 8 });
    expect(api.state.dashboards.d1.out.version).toBe(2);
    expect(screen.queryByText("Editing")).toBeNull();
    // The save re-reads the dashboard, not its panels.
    await new Promise((r) => setTimeout(r, 30));
    expect(batches(api).length).toBe(runs);
    // Outside edit mode Ctrl+S is the browser's.
    const event = new KeyboardEvent("keydown", { key: "s", ctrlKey: true, bubbles: true, cancelable: true });
    edit.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(false);
  });

  it("the auto-refresh chosen while editing is saved with the dashboard", async () => {
    const { user, api } = await editing();
    await user.selectOptions(screen.getByRole("combobox", { name: "Auto-refresh" }), "30s");
    await user.keyboard("{Control>}s{/Control}");
    await screen.findByRole("button", { name: "Edit" });
    expect((puts(api)[0].body as { spec: DashboardSpec }).spec.refresh).toBe("30s");
  });

  it("Discard asks first when there are changes", async () => {
    const { user } = await editing();
    // Without changes it just leaves edit mode.
    await user.click(screen.getByRole("button", { name: "Discard" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Edit" })));
    await user.keyboard("e");
    await screen.findByRole("button", { name: "Save dashboard" });
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    const discard = screen.getByRole("button", { name: "Discard" });
    await user.click(discard);
    const dialog = screen.getByRole("alertdialog", { name: 'Discard your changes to "API latency"?' });
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Cancel" }));
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("alertdialog")).toBeNull();
    expect(document.activeElement).toBe(discard);
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 2, row 1");
    await user.click(discard);
    await user.keyboard("{Control>}{Enter}{/Control}");
    const edit = await screen.findByRole("button", { name: "Edit" });
    await waitFor(() => expect(document.activeElement).toBe(edit));
    expect(screen.queryByText("Editing")).toBeNull();
  });

  it("a refused save keeps the draft and offers the review", async () => {
    const { user, api } = await editing();
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    // Someone saved version 2 somewhere else meanwhile.
    const theirs = doc();
    theirs.panels[1].title = "Errors (theirs)";
    const d = api.state.dashboards.d1;
    d.out = { ...d.out, version: 2, spec: theirs };
    await user.keyboard("{Control>}s{/Control}");
    expect(await screen.findByText(/Someone saved this dashboard .*after you started\. Review what changed before saving yours\./)).toBeTruthy();
    // The draft survives the refusal.
    expect(screen.getByText("Editing")).toBeTruthy();
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 2, row 1");
    notBody();

    await user.click(screen.getByRole("button", { name: "Review differences" }));
    const dialog = screen.getByRole("dialog", { name: "Saved version 2 and your draft" });
    // The keyboard starts on Keep editing: Enter there never overwrites the other save (R14).
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Keep editing" }));
    // In words first: what the other save changed, and what mine changes back; the JSON is folded.
    expect(within(dialog).getByText("The other save changed:")).toBeTruthy();
    expect(within(dialog).getByText(/Panel Errors: renamed to Errors \(theirs\)/)).toBeTruthy();
    await user.click(within(dialog).getByText("Show as JSON"));
    expect(within(dialog).getByText("Saved version 2")).toBeTruthy();
    expect(within(dialog).getByText("Your draft")).toBeTruthy();
    expect((await within(dialog).findByTestId("diff-before")).textContent).toContain("Errors (theirs)");
    expect(within(dialog).getByTestId("diff-after").textContent).toContain('"x": 1');

    await user.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(puts(api)).toHaveLength(2));
    expect((puts(api)[1].body as { base_version: number }).base_version).toBe(2);
    const edit = await screen.findByRole("button", { name: "Edit" });
    await waitFor(() => expect(document.activeElement).toBe(edit));
    expect(api.state.dashboards.d1.out.version).toBe(3);
  });

  it("a save refused by Ctrl+S on a tile puts the keyboard on Review differences", async () => {
    const { user, api } = await editing();
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    expect(document.activeElement).toBe(tile("Requests"));
    const d = api.state.dashboards.d1;
    d.out = { ...d.out, version: 2 };
    await user.keyboard("{Control>}s{/Control}");
    const review = await screen.findByRole("button", { name: "Review differences" });
    await waitFor(() => expect(document.activeElement).toBe(review));
    // And stays there once the newer version has been read.
    await new Promise((r) => setTimeout(r, 50));
    expect(document.activeElement).toBe(review);
    expect(screen.getByText("Editing")).toBeTruthy();
  });

  it("a save refused from the Save button puts the keyboard on Review differences", async () => {
    const { user, api } = await editing();
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    const d = api.state.dashboards.d1;
    d.out = { ...d.out, version: 2 };
    await user.click(screen.getByRole("button", { name: "Save dashboard" }));
    const review = await screen.findByRole("button", { name: "Review differences" });
    await waitFor(() => expect(document.activeElement).toBe(review));
    await new Promise((r) => setTimeout(r, 50));
    expect(document.activeElement).toBe(review);
  });

  it("after a refused save, a re-read that fails keeps edit mode and the review", async () => {
    const { user, api } = await editing();
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    const d = api.state.dashboards.d1;
    d.out = { ...d.out, version: 2 };
    let broken = true;
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => (broken && (init?.method ?? "GET") === "GET" && String(input) === "/api/monitoring/dashboards/d1"
      ? Promise.reject(new TypeError("Failed to fetch"))
      : inner(input, init))));
    await user.keyboard("{Control>}s{/Control}");
    const notice = (await screen.findByText(/^Couldn't read this dashboard again/)).closest('[role="alert"]') as HTMLElement;
    expect(notice.textContent).toContain("Check that it's running, then try again.");
    expect(screen.getByText("Editing")).toBeTruthy();
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 2, row 1");
    const review = screen.getByRole("button", { name: "Review differences" });
    await waitFor(() => expect(document.activeElement).toBe(review));
    broken = false;
    await user.click(within(notice).getByRole("button", { name: "Try again" }));
    await waitFor(() => expect(screen.queryByText(/^Couldn't read this dashboard again/)).toBeNull());
    notBody();
    await user.click(review);
    const dialog = screen.getByRole("dialog", { name: "Saved version 2 and your draft" });
    expect(await within(dialog).findByText("The other save changed:")).toBeTruthy();
  });

  it("a save the server refuses as invalid shows its problems with Show in JSON", async () => {
    const { user, api } = await editing();
    await user.keyboard("a");
    await screen.findByRole("combobox", { name: "What do you want to see" });
    await user.keyboard("{Control>}{End}{/Control}{Enter}");
    await screen.findByRole("textbox", { name: "Query A" });
    await user.click(screen.getByRole("button", { name: "Save dashboard" }));
    const problems = await screen.findByRole("alert");
    expect(problems.textContent).toContain("panels[2].queries[0].expr");
    expect(screen.getByText("Editing")).toBeTruthy();
    await user.click(within(problems).getByRole("button", { name: "Show in JSON" }));
    expect(screen.getByRole("tab", { name: "JSON" }).getAttribute("aria-selected")).toBe("true");
    expect(puts(api)).toHaveLength(1);
  });

  it("dragging a tile by its handle moves it", async () => {
    await editing();
    // jsdom has no layout: the grid is 950 px wide, so each column is 30 px plus a 10 px gap.
    vi.spyOn(panels(), "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 950, 400));
    const handle = within(tile("Requests")).getByRole("button", { name: "Move Requests" });
    const point = (type: string, clientX: number, clientY: number) => {
      const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX, clientY });
      Object.defineProperty(event, "pointerId", { value: 1 });
      fireEvent(handle, event);
    };
    point("pointerdown", 100, 100);
    point("pointermove", 182, 104);
    // The target is outlined while dragging.
    expect(screen.getByTestId("drop-target")).toBeTruthy();
    point("pointerup", 182, 104);
    expect(screen.queryByTestId("drop-target")).toBeNull();
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 3, row 1");
    expect(document.activeElement).toBe(tile("Requests"));

    // Esc during a drag puts it back where it started.
    const resize = within(tile("Requests")).getByRole("button", { name: "Resize Requests" });
    const at = (type: string, clientX: number, clientY: number) => {
      const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX, clientY });
      Object.defineProperty(event, "pointerId", { value: 2 });
      fireEvent(resize, event);
    };
    at("pointerdown", 300, 300);
    at("pointermove", 380, 380);
    fireEvent.keyDown(document.activeElement ?? document.body, { key: "Escape" });
    at("pointerup", 380, 380);
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 3, row 1");
    expect(screen.getByText("Editing")).toBeTruthy();
    expect(document.activeElement).not.toBe(screen.getByRole("button", { name: "Save dashboard" }));
  });

  it("moving the pointer inside one grid cell places the panels once", async () => {
    await editing();
    vi.spyOn(panels(), "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 950, 400));
    const handle = within(tile("Requests")).getByRole("button", { name: "Move Requests" });
    const point = (type: string, clientX: number, clientY: number) => {
      const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX, clientY });
      Object.defineProperty(event, "pointerId", { value: 1 });
      fireEvent(handle, event);
    };
    point("pointerdown", 100, 100);
    vi.mocked(placePanel).mockClear();
    point("pointermove", 182, 104);
    point("pointermove", 183, 105);
    point("pointermove", 184, 104);
    expect(vi.mocked(placePanel)).toHaveBeenCalledTimes(1);
    point("pointermove", 230, 104);
    expect(vi.mocked(placePanel)).toHaveBeenCalledTimes(2);
    point("pointerup", 230, 104);
  });

  it("entering edit mode from the JSON tab puts the keyboard on Save dashboard", async () => {
    const user = userEvent.setup();
    shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    await user.keyboard("2");
    expect(screen.getByRole("tab", { name: "JSON" }).getAttribute("aria-selected")).toBe("true");
    await user.keyboard("e");
    const save = await screen.findByRole("button", { name: "Save dashboard" });
    notBody();
    expect(document.activeElement).toBe(save);
  });

  it("saving with no changes writes nothing and leaves edit mode", async () => {
    const { user, api } = await editing();
    await user.keyboard("{Control>}s{/Control}");
    const edit = await screen.findByRole("button", { name: "Edit" });
    await waitFor(() => expect(document.activeElement).toBe(edit));
    expect(screen.queryByText("Editing")).toBeNull();
    await new Promise((r) => setTimeout(r, 30));
    expect(puts(api)).toHaveLength(0);
    expect(api.state.dashboards.d1.out.version).toBe(1);
  });

  it("Ctrl+S with a dialog open saves nothing and keeps the browser's Save away", async () => {
    const { user, api } = await editing();
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    await user.click(screen.getByRole("button", { name: "Discard" }));
    const dialog = screen.getByRole("alertdialog");
    const event = new KeyboardEvent("keydown", { key: "s", ctrlKey: true, bubbles: true, cancelable: true });
    document.activeElement!.dispatchEvent(event);
    expect(event.defaultPrevented).toBe(true);
    expect(dialog.isConnected).toBe(true);
    await new Promise((r) => setTimeout(r, 30));
    expect(puts(api)).toHaveLength(0);
  });

  it("Save mine over it refused as invalid shows the problems with Show in JSON", async () => {
    const { user, api } = await editing();
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    const d = api.state.dashboards.d1;
    d.out = { ...d.out, version: 2 };
    await user.keyboard("{Control>}s{/Control}");
    await screen.findByText(/Someone saved this dashboard/);
    // The next save is refused as invalid.
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn((input: RequestInfo | URL, init?: RequestInit) => (init?.method === "PUT"
      ? Promise.resolve(new Response(JSON.stringify({ detail: {
        code: "invalid_dashboard", message: "The dashboard has problems.", problems: [{ path: "panels[0].title", message: "Use at most 120 characters." }],
      } }), { status: 422, headers: { "content-type": "application/json" } }))
      : inner(input, init))));
    await user.click(screen.getByRole("button", { name: "Review differences" }));
    await within(screen.getByRole("dialog")).findByText("The other save changed:");
    await user.keyboard("{Control>}{Enter}{/Control}");
    const problems = await screen.findByRole("alert");
    expect(problems.textContent).toContain("panels[0].title");
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.queryByText(/Someone saved this dashboard/)).toBeNull();
    const show = within(problems).getByRole("button", { name: "Show in JSON" });
    await waitFor(() => expect(document.activeElement).toBe(show));
    expect(screen.getByText("Editing")).toBeTruthy();
  });

  it("a drag that ends where it started changes nothing", async () => {
    const { user } = await editing();
    vi.spyOn(panels(), "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 950, 400));
    const handle = within(tile("Requests")).getByRole("button", { name: "Move Requests" });
    const point = (type: string, clientX: number, clientY: number) => {
      const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX, clientY });
      Object.defineProperty(event, "pointerId", { value: 3 });
      fireEvent(handle, event);
    };
    point("pointerdown", 100, 100);
    point("pointermove", 182, 104);
    point("pointermove", 103, 101);
    point("pointerup", 103, 101);
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 1, row 1");
    expect(screen.queryByText(/^Moved "Requests"/)).toBeNull();
    // Nothing changed, so Discard doesn't ask.
    await user.click(screen.getByRole("button", { name: "Discard" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Edit" })));
  });

  it("a drag clamped at the left edge changes nothing", async () => {
    const { user } = await editing();
    vi.spyOn(panels(), "getBoundingClientRect").mockReturnValue(new DOMRect(0, 0, 950, 400));
    const handle = within(tile("Requests")).getByRole("button", { name: "Move Requests" });
    const point = (type: string, clientX: number, clientY: number) => {
      const event = new MouseEvent(type, { bubbles: true, cancelable: true, clientX, clientY });
      Object.defineProperty(event, "pointerId", { value: 4 });
      fireEvent(handle, event);
    };
    // Three columns to the left of column 1: it can't go further than where it is.
    point("pointerdown", 200, 100);
    point("pointermove", 80, 100);
    point("pointerup", 80, 100);
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 1, row 1");
    expect(screen.queryByText(/^Moved "Requests"/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Discard" }));
    expect(screen.queryByRole("alertdialog")).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Edit" })));
  });

  it("Enter on a tile opens its settings on the Query tab with the keyboard in its first field", async () => {
    const { user } = await editing();
    await user.keyboard("{Enter}");
    const aside = screen.getByRole("complementary", { name: "Panel settings" });
    const query = within(aside).getByRole("tab", { name: "Query" });
    expect(document.activeElement).toBe(within(aside).getByRole("textbox", { name: "Query A" }));
    expect(query.getAttribute("aria-selected")).toBe("true");
  });

  it("entering edit mode by e keeps the heading, with the title field inside it, and landings on it still work", async () => {
    const user = userEvent.setup();
    shop();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    const title = await screen.findByRole("heading", { level: 1, name: "API latency" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    await user.keyboard("e");
    await screen.findByRole("button", { name: "Save dashboard" });
    notBody();
    // The heading stays (the title field is inside it), so every landing on it still works.
    expect(screen.getByRole("heading", { level: 1 })).toBe(title);
    expect(within(title).getByRole("textbox", { name: "Dashboard title" })).toBeTruthy();
    title.focus();
    await user.keyboard("t");
    expect(await screen.findByRole("menu", { name: "Time range" })).toBeTruthy();
    notBody();
  });

  it("the panel menu is drawn on the page, outside the tile, and Esc goes back to the tile", async () => {
    const { user } = await editing();
    await user.click(within(tile("Requests")).getByRole("button", { name: "Panel actions for Requests" }));
    const menu = screen.getByRole("menu", { name: "Panel actions for Requests" });
    expect(menu.parentElement).toBe(document.body);
    expect(tile("Requests").contains(menu)).toBe(false);
    await user.keyboard("{ArrowDown}{Escape}");
    expect(screen.queryByRole("menu", { name: "Panel actions for Requests" })).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(tile("Requests")));
  });

  it("the panel menu duplicates and removes by mouse", async () => {
    const { user } = await editing();
    const more = within(tile("Requests")).getByRole("button", { name: "Panel actions for Requests" });
    expect(more.getAttribute("aria-haspopup")).toBe("menu");
    await user.click(more);
    const menu = screen.getByRole("menu", { name: "Panel actions for Requests" });
    expect(within(menu).getAllByRole("menuitem").map((m) => m.textContent)).toEqual(["Settings", "Duplicate", "Remove"]);
    await user.click(within(menu).getByRole("menuitem", { name: "Duplicate" }));
    // Below the original, a new id, and the keyboard on the copy.
    expect(tile("Requests (copy)").getAttribute("aria-label")).toBe("Requests (copy), 8 by 8, column 1, row 9");
    await waitFor(() => expect(document.activeElement).toBe(tile("Requests (copy)")));
    expect(await screen.findByText('Duplicated "Requests".')).toBeTruthy();
    // d on a tile does the same.
    await user.keyboard("d");
    await waitFor(() => expect(document.activeElement).toBe(tile("Requests (copy) (copy)")));
    // Remove from the menu: the tile goes, the keyboard goes where Ctrl+Delete sends it.
    await user.click(within(tile("Errors")).getByRole("button", { name: "Panel actions for Errors" }));
    await user.click(within(screen.getByRole("menu", { name: "Panel actions for Errors" })).getByRole("menuitem", { name: "Remove" }));
    expect(within(panels()).getAllByRole("region").map((t) => t.getAttribute("aria-label")?.split(",")[0]))
      .toEqual(["Requests", "Requests (copy)", "Requests (copy) (copy)"]);
    await waitFor(() => expect(document.activeElement).toBe(tile("Requests")));
    // Settings opens the panel's settings.
    await user.click(within(tile("Requests")).getByRole("button", { name: "Panel actions for Requests" }));
    await user.click(screen.getByRole("menuitem", { name: "Settings" }));
    const side = screen.getByRole("complementary", { name: "Panel settings" });
    expect(within(side).getByRole("heading", { name: "Requests" })).toBeTruthy();
    notBody();
  });

  it("Esc in a tile's menu puts the keyboard back on the tile", async () => {
    const { user } = await editing();
    await user.click(within(tile("Requests")).getByRole("button", { name: "Panel actions for Requests" }));
    const menu = screen.getByRole("menu", { name: "Panel actions for Requests" });
    expect(menu.contains(document.activeElement)).toBe(true);
    await user.keyboard("{Escape}");
    expect(screen.queryByRole("menu")).toBeNull();
    expect(document.activeElement).toBe(tile("Requests"));
    // The tile's keys work at once.
    await user.keyboard("{ArrowRight}");
    expect(document.activeElement).toBe(tile("Errors"));
    notBody();
  });

  it("Remove panel in the settings keeps the keyboard on a tile", async () => {
    const { user } = await editing();
    await user.keyboard("{Enter}");
    let side = screen.getByRole("complementary", { name: "Panel settings" });
    // The settings end with Duplicate panel and Remove panel.
    const buttons = within(side).getAllByRole("button");
    expect(buttons.slice(-2).map((b) => b.textContent)).toEqual(["Duplicate panel", "Remove panel"]);
    await user.click(within(side).getByRole("button", { name: "Duplicate panel" }));
    await waitFor(() => expect(document.activeElement).toBe(tile("Requests (copy)")));
    side = screen.getByRole("complementary", { name: "Panel settings" });
    await user.click(within(side).getByRole("button", { name: "Remove panel" }));
    expect(screen.queryByRole("complementary", { name: "Panel settings" })).toBeNull();
    expect(within(panels()).getAllByRole("region").map((t) => t.getAttribute("aria-label")?.split(",")[0])).toEqual(["Requests (copy)", "Errors"]);
    await waitFor(() => expect(document.activeElement?.getAttribute("data-tile-id")).toBeTruthy());
    notBody();
    expect(await screen.findByText('Removed "Requests". Ctrl+Z brings it back.')).toBeTruthy();
  });

  it("Ctrl+Z undoes a move", async () => {
    const { user } = await editing();
    const undo = screen.getByRole("button", { name: "Undo" });
    expect(undo.getAttribute("aria-keyshortcuts")).toBe("Control+Z");
    expect(undo.getAttribute("aria-disabled")).toBe("true");
    // Before Discard.
    expect(undo.compareDocumentPosition(screen.getByRole("button", { name: "Discard" })) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy();
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 2, row 1");
    expect(undo.getAttribute("aria-disabled")).toBeNull();
    await user.keyboard("{Control>}z{/Control}");
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 1, row 1");
    expect(document.activeElement).toBe(tile("Requests"));
    expect(undo.getAttribute("aria-disabled")).toBe("true");
    // A held Ctrl+Z undoes once: its repeats do nothing.
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    fireEvent.keyDown(tile("Requests"), { key: "z", ctrlKey: true, repeat: true });
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 2, row 1");
    await user.keyboard("{Control>}z{/Control}");
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 1, row 1");
    // Nothing left to undo: nothing changes, and the keyboard stays.
    await user.keyboard("{Control>}z{/Control}");
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 1, row 1");
    expect(document.activeElement).toBe(tile("Requests"));
    // Undoing a duplicate takes away the tile that had the keyboard: it goes to another tile.
    await user.keyboard("d");
    await waitFor(() => expect(document.activeElement).toBe(tile("Requests (copy)")));
    await user.keyboard("{Control>}z{/Control}");
    expect(within(panels()).getAllByRole("region")).toHaveLength(2);
    await waitFor(() => expect(document.activeElement?.getAttribute("data-tile-id")).toBeTruthy());
    notBody();
    // The Undo button does the same, and keeps the keyboard.
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 2, row 1");
    await user.click(undo);
    expect(tile("Requests").getAttribute("aria-label")).toBe("Requests, 8 by 8, column 1, row 1");
    expect(document.activeElement).toBe(undo);
  });

  it("Undo after a query edit and a chart switch restores the chart only", async () => {
    const logs = spec("API latency", [
      panel("p-1", "Requests", '{namespace="shop"}', { x: 0, y: 0, w: 8, h: 8 }, "logs"),
      panel("p-2", "Errors", "errors", { x: 12, y: 0, w: 12, h: 8 }),
    ]);
    const api = installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { d1: seedDashboard("d1", SHOP, logs) },
      queryAnswers: { up: ok, errors: ok },
    }, async () => json([]));
    const { user } = await editing(api);
    await user.keyboard("{Enter}");
    const side = () => screen.getByRole("complementary", { name: "Panel settings" });
    const text = () => (screen.getByRole("textbox", { name: "Query A" }) as HTMLTextAreaElement).value;
    await user.click(within(side()).getByRole("tab", { name: "Query" }));
    const query = await screen.findByRole("textbox", { name: "Query A" });
    await user.click(query);
    await user.type(query, ' |= "warn"');
    await user.keyboard("{Control>}{Enter}{/Control}");
    expect(text()).toBe('{namespace="shop"} |= "warn"');
    await user.click(within(side()).getByRole("tab", { name: "Chart" }));
    await user.click(within(side()).getByRole("radio", { name: "Time series" }));
    expect(within(side()).getByRole("radio", { name: "Time series" }).getAttribute("aria-checked")).toBe("true");
    notBody();
    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(within(side()).getByRole("radio", { name: "Logs" }).getAttribute("aria-checked")).toBe("true");
    await user.click(within(side()).getByRole("tab", { name: "Query" }));
    expect(text()).toBe('{namespace="shop"} |= "warn"');
    notBody();
    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(text()).toBe('{namespace="shop"}');
    notBody();
  });

  it("one Undo undoes one user step: add and remove a query, a chart option, an alert", async () => {
    const { user } = await editing();
    await user.keyboard("{Enter}");
    const side = () => screen.getByRole("complementary", { name: "Panel settings" });
    const tab = (name: string) => user.click(within(side()).getByRole("tab", { name }));
    const text = () => (screen.getByRole("textbox", { name: "Query A" }) as HTMLTextAreaElement).value;
    const undo = () => user.click(screen.getByRole("button", { name: "Undo" }));
    await tab("Query");
    const query = await screen.findByRole("textbox", { name: "Query A" });
    await user.click(query);
    await user.type(query, " > 0");
    // Add query is a step of its own, never joined to the typing before it.
    await user.click(within(side()).getByRole("button", { name: "+ Add query" }));
    expect(screen.getByRole("textbox", { name: "Query B" })).toBeTruthy();
    // Remove query too, and not joined to the add.
    await user.click(within(side()).getByRole("button", { name: "Remove query B" }));
    expect(screen.queryByRole("textbox", { name: "Query B" })).toBeNull();
    await undo();
    expect(screen.getByRole("textbox", { name: "Query B" })).toBeTruthy();
    await undo();
    expect(screen.queryByRole("textbox", { name: "Query B" })).toBeNull();
    expect(text()).toBe("up > 0");
    notBody();
    // A chart option: one Undo puts back the option only.
    await tab("Chart");
    await user.selectOptions(within(side()).getByRole("combobox", { name: "Style" }), "area");
    await user.selectOptions(within(side()).getByRole("combobox", { name: "Style" }), "bars");
    await undo();
    expect((within(side()).getByRole("combobox", { name: "Style" }) as HTMLSelectElement).value).toBe("area");
    await undo();
    expect((within(side()).getByRole("combobox", { name: "Style" }) as HTMLSelectElement).value).toBe("lines");
    await tab("Query");
    expect(text()).toBe("up > 0");
    notBody();
    // An alert: add and remove are one step each.
    await tab("Alert");
    await user.click(within(side()).getByRole("button", { name: "Add an alert" }));
    await user.click(within(side()).getByRole("button", { name: "Remove alert" }));
    await undo();
    expect(within(side()).getByRole("button", { name: "Remove alert" })).toBeTruthy();
    await undo();
    expect(within(side()).getByRole("button", { name: "Add an alert" })).toBeTruthy();
    await tab("Query");
    expect(text()).toBe("up > 0");
    notBody();
  });

  it("a pick is its own Undo step, in the Alert tab and the Query tab", async () => {
    const { user } = await editing();
    await user.keyboard("{Enter}");
    const side = () => screen.getByRole("complementary", { name: "Panel settings" });
    const tab = (name: string) => user.click(within(side()).getByRole("tab", { name }));
    const undo = () => user.click(screen.getByRole("button", { name: "Undo" }));
    const text = () => (screen.getByRole("textbox", { name: "Query A" }) as HTMLTextAreaElement).value;
    const other = (el: HTMLSelectElement) => [...el.options].map((o) => o.value).find((v) => v !== el.value)!;
    // Hide after typing a query is a step of its own.
    await tab("Query");
    const query = await screen.findByRole("textbox", { name: "Query A" });
    await user.click(query);
    await user.type(query, " > 0");
    await user.click(within(side()).getByRole("checkbox", { name: "Hide query A" }));
    expect((within(side()).getByRole("checkbox", { name: "Hide query A" }) as HTMLInputElement).checked).toBe(true);
    await undo();
    expect((within(side()).getByRole("checkbox", { name: "Hide query A" }) as HTMLInputElement).checked).toBe(false);
    expect(text()).toBe("up > 0");
    // Alert: pick, type, Undo undoes only the typing; two picks are two Undos.
    await tab("Alert");
    await user.click(within(side()).getByRole("button", { name: "Add an alert" }));
    const forSel = () => within(side()).getByRole("combobox", { name: "For how long" }) as HTMLSelectElement;
    const series = () => within(side()).getByRole("combobox", { name: "Which series" }) as HTMLSelectElement;
    const thr = () => within(side()).getByRole("textbox", { name: "Threshold" }) as HTMLInputElement;
    const forBefore = forSel().value;
    const seriesBefore = series().value;
    await user.selectOptions(forSel(), other(forSel()));
    const forAfter = forSel().value;
    await user.clear(thr());
    await user.type(thr(), "7");
    expect(thr().value).toBe("7");
    await undo();
    expect(forSel().value).toBe(forAfter);
    expect(thr().value).not.toBe("7");
    await user.selectOptions(series(), other(series()));
    await undo();
    expect(series().value).toBe(seriesBefore);
    expect(forSel().value).toBe(forAfter);
    await undo();
    expect(forSel().value).toBe(forBefore);
    notBody();
  });

  it("typing in two fields of one tab is one Undo step per field", async () => {
    const { user } = await editing();
    await user.keyboard("{Enter}");
    const side = () => screen.getByRole("complementary", { name: "Panel settings" });
    const tab = (name: string) => user.click(within(side()).getByRole("tab", { name }));
    const undo = () => user.click(screen.getByRole("button", { name: "Undo" }));
    const box = (name: string) => within(side()).getByRole("textbox", { name }) as HTMLInputElement;
    // Options: a title, then a Max; one Undo takes back only the Max.
    await tab("Options");
    await user.type(box("Title"), " now");
    await user.type(box("Max"), "90");
    await undo();
    expect(box("Max").value).toBe("");
    expect(box("Title").value).toBe("Requests now");
    await undo();
    expect(box("Title").value).toBe("Requests");
    notBody();
    // Query: a query, then its legend; one Undo takes back only the legend.
    await tab("Query");
    await user.click(box("Query A"));
    await user.type(box("Query A"), " > 0");
    await user.type(box("Query A legend"), "{{job}}");
    await undo();
    expect(box("Query A legend").value).toBe("");
    expect(box("Query A").value).toBe("up > 0");
    await undo();
    expect(box("Query A").value).toBe("up");
    notBody();
  });

  it("a removed panel says so on screen with Undo", async () => {
    const { user } = await editing();
    await user.keyboard("{Control>}{Delete}{/Control}");
    const note = () => screen.queryByText('Removed "Requests".')?.closest('[role="status"]') ?? null;
    expect(note()).not.toBeNull();
    // Seen, not spoken twice: the grid's live region says it once.
    expect(note()?.getAttribute("aria-live")).toBe("off");
    expect(screen.getAllByText(/^Removed "Requests"/).map((x) => x.textContent)).toEqual(['Removed "Requests".', 'Removed "Requests". Ctrl+Z brings it back.']);
    await user.click(within(note() as HTMLElement).getByRole("button", { name: "Undo" }));
    expect(tile("Requests")).toBeTruthy();
    expect(note()).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(tile("Requests")));
    // The next edit takes the note away.
    await user.keyboard("{Control>}{Delete}{/Control}");
    expect(note()).not.toBeNull();
    expect(document.activeElement).toBe(tile("Errors"));
    await user.keyboard("{Shift>}{ArrowLeft}{/Shift}");
    expect(note()).toBeNull();
    notBody();
    // So do ten seconds.
    await user.keyboard("{Control>}z{/Control}{Control>}z{/Control}");
    expect(tile("Requests")).toBeTruthy();
    notBody();
    tile("Requests").focus();
    vi.useFakeTimers();
    try {
      fireEvent.keyDown(document.activeElement!, { key: "Delete", ctrlKey: true });
      expect(note()).not.toBeNull();
      act(() => { vi.advanceTimersByTime(9_900); });
      expect(note()).not.toBeNull();
      act(() => { vi.advanceTimersByTime(200); });
      expect(note()).toBeNull();
    } finally {
      vi.useRealTimers();
    }
    notBody();
  });

  it("Ctrl+Z in a text field is the field's own undo", async () => {
    const { user } = await editing();
    await user.keyboard("{Control>}{Delete}{/Control}");
    expect(within(panels()).getAllByRole("region")).toHaveLength(1);
    const field = screen.getByRole("textbox", { name: "Dashboard title" });
    await user.click(field);
    // Not taken by the page: the field (the browser) undoes its own typing.
    expect(fireEvent.keyDown(field, { key: "z", ctrlKey: true })).toBe(true);
    expect(within(panels()).getAllByRole("region")).toHaveLength(1);
    // A query field too.
    await user.keyboard("{Escape}");
    within(panels()).getAllByRole("region")[0].focus();
    await user.keyboard("{Enter}");
    await user.click(within(screen.getByRole("complementary", { name: "Panel settings" })).getByRole("tab", { name: "Query" }));
    const query = await screen.findByRole("textbox", { name: "Query A" });
    expect(fireEvent.keyDown(query, { key: "z", ctrlKey: true })).toBe(true);
    expect(within(panels()).getAllByRole("region")).toHaveLength(1);
    notBody();
  });
});

describe("The ready-made update", () => {
  const OFFER = "This is a copy of the ready-made view API latency, which has changed since. Nothing here changes until you update.";
  const DONE = "Updated to the newer version of API latency. Check the panels, then save, or undo.";
  const DIGEST = "c".repeat(64);
  const newer = (): DashboardSpec => spec("API latency", [
    panel("p-1", "Requests now", "up", { x: 0, y: 0, w: 8, h: 8 }),
    panel("p-2", "Errors", "errors", { x: 12, y: 0, w: 12, h: 8 }),
    panel("p-3", "Latency", "up", { x: 0, y: 8, w: 12, h: 8 }),
  ]);
  const copied = () => {
    const api = shop();
    const d = api.state.dashboards.d1;
    d.out = { ...d.out, ready_copy_of: "API latency" };
    api.state.readyUpdates.d1 = { key: "cluster", title: "API latency", digest: DIGEST, document: newer(), panels: { "p-1": "p-1", "p-2": "p-2", "p-3": "p-3" } };
    return api;
  };
  const tiles = () => within(panels()).getAllByRole("region").map((t) => t.getAttribute("aria-label")?.split(",")[0]);

  it("the update is one undoable draft edit", async () => {
    const user = userEvent.setup();
    const api = copied();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await screen.findByText(OFFER);
    await user.click(screen.getByRole("button", { name: "Update to the newer version" }));
    // Edit mode, with the view's panels in the draft and nothing saved yet.
    expect(await screen.findByRole("button", { name: "Save dashboard" })).toBeTruthy();
    expect(tiles()).toEqual(["Requests now", "Errors", "Latency"]);
    expect(puts(api)).toHaveLength(0);
    const done = await screen.findByText(DONE);
    const note = done.closest('[role="status"]') as HTMLElement;
    await waitFor(() => expect(document.activeElement).toBe(note));
    notBody();
    // One step: Undo puts the copy back as it was, and the note offers the update again.
    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(tiles()).toEqual(["Requests", "Errors"]);
    expect(await screen.findByText(OFFER)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Undo" }).getAttribute("aria-disabled")).toBe("true");
    notBody();
    // Again, then Save: the save says which version of the view it took.
    await user.click(screen.getByRole("button", { name: "Update to the newer version" }));
    await screen.findByText(DONE);
    expect(tiles()).toEqual(["Requests now", "Errors", "Latency"]);
    await user.click(screen.getByRole("button", { name: "Save dashboard" }));
    await waitFor(() => expect(puts(api)).toHaveLength(1));
    expect(puts(api)[0].body).toMatchObject({
      base_version: 1, ready_digest: DIGEST, ready_panels: { "p-1": "p-1", "p-2": "p-2", "p-3": "p-3" },
    });
    expect((puts(api)[0].body as { spec: DashboardSpec }).spec.panels.map((p) => p.title)).toEqual(["Requests now", "Errors", "Latency"]);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Edit" })));
    // Saved: the view's version is the copy's now, so the note is gone.
    await waitFor(() => expect(screen.queryByText(OFFER)).toBeNull());
    expect(screen.queryByText(DONE)).toBeNull();
    notBody();
  });

  it("Discard leaves the copy as it was and offers the update again", async () => {
    const user = userEvent.setup();
    const api = copied();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await screen.findByText(OFFER);
    await user.click(screen.getByRole("button", { name: "Update to the newer version" }));
    await screen.findByText(DONE);
    await user.click(screen.getByRole("button", { name: "Discard" }));
    await screen.findByRole("alertdialog", { name: 'Discard your changes to "API latency"?' });
    await user.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(screen.queryByRole("button", { name: "Save dashboard" })).toBeNull());
    expect(Array.from(document.querySelectorAll("[data-panel-id]")).map((el) => el.getAttribute("data-panel-id"))).toEqual(["p-1", "p-2"]);
    expect(await screen.findByText(OFFER)).toBeTruthy();
    expect(puts(api)).toHaveLength(0);
    notBody();
  });

  it("the update's save keeps its digest after more edits than Undo keeps", async () => {
    const user = userEvent.setup();
    const api = copied();
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await screen.findByText(OFFER);
    await user.click(screen.getByRole("button", { name: "Update to the newer version" }));
    await screen.findByText(DONE);
    // Sixty moves, each its own step: the update's step is no longer among Undo's fifty.
    const moved = tile("Requests now");
    moved.focus();
    for (let i = 0; i < 60; i += 1) fireEvent.keyDown(moved, { key: i % 2 === 0 ? "ArrowRight" : "ArrowLeft", shiftKey: true });
    await user.click(screen.getByRole("button", { name: "Undo" }));
    expect(screen.getByText(DONE)).toBeTruthy();
    expect(screen.queryByText(OFFER)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Save dashboard" }));
    await waitFor(() => expect(puts(api)).toHaveLength(1));
    expect(puts(api)[0].body).toMatchObject({ ready_digest: DIGEST, ready_panels: { "p-1": "p-1", "p-2": "p-2", "p-3": "p-3" } });
    notBody();
  });

  it("a save without the update sends no digest", async () => {
    const { user, api } = await editing(copied());
    await screen.findByText(OFFER);
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    await user.keyboard("{Control>}s{/Control}");
    await waitFor(() => expect(puts(api)).toHaveLength(1));
    expect(puts(api)[0].body).not.toHaveProperty("ready_digest");
    notBody();
  });

  it("a new panel never takes an id the saved copy or its view's panel map holds", async () => {
    const { user, api } = await editing(copied());
    await screen.findByText(OFFER);
    // Errors (p-2) goes; the map also holds p-3 (the view's Latency, not in the copy yet).
    tile("Errors").focus();
    await user.keyboard("{Control>}{Delete}{/Control}");
    await user.keyboard("a");
    await screen.findByRole("combobox", { name: "What do you want to see" });
    await user.keyboard("{Control>}{End}{/Control}{Enter}");
    await screen.findByRole("textbox", { name: "Query A" });
    expect(tile("New panel").getAttribute("data-tile-id")).toBe("p-4");
    notBody();
    await user.keyboard("{Escape}");
    await user.keyboard("{Control>}s{/Control}");
    await waitFor(() => expect(puts(api)).toHaveLength(1));
    expect((puts(api)[0].body as { spec: DashboardSpec }).spec.panels.map((p) => p.id)).toEqual(["p-1", "p-4"]);
    notBody();
  });

  it("while the JSON doesn't apply the update is refused and says why", async () => {
    const user = userEvent.setup();
    const api = copied();
    writeDraft({ v: 1, dashboardId: "d1", baseVersion: 1, savedAt: Date.now(), draft: doc(), jsonText: "{ nope", writer: "" });
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await screen.findByText(OFFER);
    await user.click(await screen.findByRole("button", { name: "Restore draft" }));
    await screen.findByRole("button", { name: "Save dashboard" });
    await user.click(screen.getByRole("button", { name: "Update to the newer version" }));
    const note = screen.getByText(OFFER).closest('[role="status"]') as HTMLElement;
    expect(within(note).getByText("Fix the JSON first, or discard it.")).toBeTruthy();
    expect(screen.queryByText(DONE)).toBeNull();
    expect(tiles()).toEqual(["Requests", "Errors"]);
    expect(puts(api)).toHaveLength(0);
    notBody();
  });

  it("with unsaved changes the update waits for a save or a discard", async () => {
    const { user, api } = await editing(copied());
    await screen.findByText(OFFER);
    await user.keyboard("{Shift>}{ArrowRight}{/Shift}");
    await user.click(screen.getByRole("button", { name: "Update to the newer version" }));
    expect(await screen.findByText("Save or discard your changes first: the update starts from the saved dashboard.")).toBeTruthy();
    expect(tiles()).toEqual(["Requests", "Errors"]);
    expect(puts(api)).toHaveLength(0);
    notBody();
  });
});
