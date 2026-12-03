import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { act, cleanup, screen } from "@testing-library/react";
import { installFakeMonitoringApi } from "../../test/fakeMonitoringApi";
import { linkedProject, panel, seedDashboard, spec } from "../../test/dashboardSeeds";
import { renderMonitoringApp, tabsWith } from "../../test/renderMonitoringApp";
import { editSessions } from "../editor/useDashboardEditor";

vi.mock("../../charts", async () => {
  const { createElement } = await import("react");
  return { default: ({ data }: { data: { series: unknown[] } }) => createElement("span", null, `chart ${data.series.length}`) };
});

// The observer stays silent until the test says a panel came near.
const seen: { cb: IntersectionObserverCallback; els: Element[] }[] = [];
class FakeObserver {
  els: Element[] = [];
  constructor(public cb: IntersectionObserverCallback) { seen.push(this); }
  observe(el: Element) { this.els.push(el); }
  unobserve(el: Element) { this.els = this.els.filter((x) => x !== el); }
  disconnect() {}
}

beforeEach(() => { localStorage.clear(); editSessions.clear(); seen.length = 0; vi.stubGlobal("IntersectionObserver", FakeObserver); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });

describe("Offscreen panels", () => {
  it("send no query until they come near the viewport", async () => {
    const api = installFakeMonitoringApi({
      projects: [linkedProject("p1", "Shop", "s1")],
      dashboards: { d1: seedDashboard("d1", { kind: "project", id: "p1", name: "Shop" }, spec("D", [panel("p-1", "Requests", "up", { x: 0, y: 0, w: 12, h: 8 })])) },
      queryAnswers: { up: { result_type: "matrix", series: [{ labels: { job: "api" }, points: [[1, 1]] }] } },
    }, async () => json([]));
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    await screen.findByText("Requests");
    await act(async () => { await new Promise((r) => setTimeout(r, 50)); });
    const batches = () => api.requests.filter((r) => r.url.endsWith("/query/batch")).length;
    expect(batches()).toBe(0);
    const obs = seen.find((o) => o.els.length > 0)!;
    await act(async () => obs.cb([{ isIntersecting: true, target: obs.els[0] } as IntersectionObserverEntry], obs as unknown as IntersectionObserver));
    expect(await screen.findByText("chart 1")).toBeTruthy();
    expect(batches()).toBe(1);
  });
});
