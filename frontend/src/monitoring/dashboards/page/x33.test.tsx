import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor } from "@testing-library/react";
import { installFakeMonitoringApi } from "../../test/fakeMonitoringApi";
import { linkedProject, panel, seedDashboard, spec, variable } from "../../test/dashboardSeeds";
import { renderMonitoringApp, tabsWith } from "../../test/renderMonitoringApp";

vi.mock("../../charts", async () => {
  const { createElement } = await import("react");
  return { default: ({ data }: { data: { series: unknown[] } }) => createElement("p", null, `chart ${data.series.length}`) };
});

beforeEach(() => localStorage.clear());

const SHOP = { kind: "project" as const, id: "p1", name: "Shop" };
const ok = { result_type: "matrix" as const, series: [{ labels: { job: "api" }, points: [[1, 1]] as [number, number][] }] };

function shop() {
  installFakeMonitoringApi({
    projects: [linkedProject("p1", "Shop", "s1")],
    dashboards: { d1: seedDashboard("d1", SHOP, spec("Pods", [panel("p-1", "Restarts", "up")], [variable("namespace", "Namespace")])) },
    labelValues: { "p1|namespace": ["api", "web"] },
    queryAnswers: { up: ok },
  }, async () => new Response("[]", { status: 200, headers: { "content-type": "application/json" } }));
}

describe("Dashboard address (X33)", () => {
  afterEach(cleanup);

  it("Copy link puts the current address on the clipboard and says Link copied", async () => {
    shop();
    const writeText = vi.fn().mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", { value: { writeText }, configurable: true });
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    fireEvent.click(await screen.findByRole("button", { name: "Copy link" }));
    expect(writeText).toHaveBeenCalledWith(location.href);
    expect(await screen.findByText("Link copied")).toBeTruthy();
  });

  it("Copy link says so when the browser refuses the clipboard", async () => {
    shop();
    Object.defineProperty(navigator, "clipboard", { value: { writeText: vi.fn().mockRejectedValue(new Error("no")) }, configurable: true });
    renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1" }) });
    fireEvent.click(await screen.findByRole("button", { name: "Copy link" }));
    expect(await screen.findByText("Couldn't copy")).toBeTruthy();
  });

  it("a variable the dashboard doesn't have is dropped from the view", async () => {
    shop();
    const { current } = renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", vars: { namespace: ["web"], nope: ["x"] } }) });
    await screen.findByRole("button", { name: "Namespace: web" });
    await waitFor(() => expect(current().tabs[0].view).toMatchObject({ vars: { namespace: ["web"] } }));
    expect((current().tabs[0].view as { vars: object }).vars).not.toHaveProperty("nope");
  });
});
