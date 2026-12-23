import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { installFakeMonitoringApi } from "../../test/fakeMonitoringApi";
import { linkedProject, panel, seedDashboard, spec } from "../../test/dashboardSeeds";
import { renderMonitoringApp, tabsWith } from "../../test/renderMonitoringApp";
import { editSessions } from "../editor/useDashboardEditor";
import { zoomedOut, zoomedTime } from "../zoom";

// The chart chunk is replaced by a graph that "drags" the zone 1000 to 4600 seconds when pressed.
const zone = vi.hoisted(() => ({ end: 4600 }));
vi.mock("../../charts", async () => {
  const { createElement } = await import("react");
  return {
    default: ({ onSelect }: { onSelect?: (r: { start: number; end: number }) => void }) =>
      createElement("button", { type: "button", "data-graph": "", onClick: () => onSelect?.({ start: 1000, end: zone.end }) }, onSelect ? "graph (drag)" : "graph (no drag)"),
  };
});

beforeEach(() => { localStorage.clear(); editSessions.clear(); zone.end = 4600; });
afterEach(() => { cleanup(); vi.restoreAllMocks(); });

const SHOP = { kind: "project" as const, id: "p1", name: "Shop" };
const ok = { result_type: "matrix" as const, series: [{ labels: { job: "api" }, points: [[1, 1]] as [number, number][] }] };

async function open() {
  installFakeMonitoringApi({
    projects: [linkedProject("p1", "Shop", "s1")],
    dashboards: { d1: seedDashboard("d1", SHOP, spec("CPU", [panel("p-1", "A", "up", { x: 0, y: 0, w: 12, h: 8 }), panel("p-2", "B", "up", { x: 12, y: 0, w: 12, h: 8 })])) },
    queryAnswers: { up: ok },
  }, async () => new Response("[]", { status: 200, headers: { "content-type": "application/json" } }));
  const app = renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
  await screen.findAllByText("graph (drag)");
  return app;
}
const time = (app: ReturnType<typeof renderMonitoringApp>) => {
  const v = app.current().tabs[0].view;
  return v.page === "dashboard" ? v.time : undefined;
};

describe("drag to zoom on a dashboard", () => {
  it("a drag sets an absolute range, Back undoes it and Zoom out widens it", async () => {
    const app = await open();
    expect(time(app)).toBeUndefined();
    fireEvent.click(screen.getAllByText("graph (drag)")[0]);
    await waitFor(() => expect(time(app)).toEqual({ from: "1970-01-01T00:16:40Z", to: "1970-01-01T01:16:40Z" }));
    app.back();
    await waitFor(() => expect(time(app)).toBeUndefined());
    fireEvent.click(screen.getAllByText("graph (drag)")[1]);
    fireEvent.click(screen.getByRole("button", { name: "Zoom out" }));
    await waitFor(() => expect(time(app)).toEqual({ from: "1969-12-31T23:46:40Z", to: "1970-01-01T01:46:40Z" }));
  });

  it("Zoom out from the default range widens it and Back undoes it", async () => {
    const app = await open();
    fireEvent.click(screen.getByRole("button", { name: "Zoom out" }));
    await waitFor(() => expect(time(app)).toEqual({ from: expect.stringMatching(/^now-\d+s$/), to: "now" }));
    app.back();
    await waitFor(() => expect(time(app)).toBeUndefined());
  });

  it("the note about the smallest range goes when another range is shown", async () => {
    zone.end = 1010;
    const app = await open();
    fireEvent.click(screen.getAllByText("graph (drag)")[0]);
    await screen.findByText("The smallest range shown is 60 seconds.");
    app.back();
    await waitFor(() => expect(screen.queryByText(/smallest range shown/)).toBeNull());
  });

  it("is off while the dashboard is being edited", async () => {
    await open();
    fireEvent.keyDown(document.body, { key: "e" });
    await screen.findByRole("button", { name: "Save dashboard" });
    expect(screen.getAllByText("graph (no drag)").length).toBe(2);
    expect(screen.queryByRole("button", { name: "Zoom out" })).toBeNull();
  });
});

describe("the zone's range", () => {
  it("a zone under a minute is widened to a minute and says so", () => {
    const { time: t, widened } = zoomedTime({ start: 1000, end: 1010 });
    expect(widened).toBe(true);
    expect(Date.parse(t.to) - Date.parse(t.from)).toBe(60_000);
    expect(zoomedTime({ start: 1000, end: 4600 }).widened).toBe(false);
  });

  it("zooming out doubles around the middle, or ends at now when it would pass now", () => {
    expect(zoomedOut({ start: 1000, end: 2000 }, 1_000_000)).toEqual({ from: "1970-01-01T00:08:20Z", to: "1970-01-01T00:41:40Z" });
    expect(zoomedOut({ start: 900, end: 1000 }, 1000)).toEqual({ from: "now-200s", to: "now" });
  });
});
