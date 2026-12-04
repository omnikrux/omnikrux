// M15: a stale saved default, hidden variables, the textbox and the custom list on the dashboard page.
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { QueryRequest } from "../../api/types";
import { installFakeMonitoringApi, type FakeMonitoringApi } from "../../test/fakeMonitoringApi";
import { linkedProject, panel, seedDashboard, spec, variable } from "../../test/dashboardSeeds";
import { renderMonitoringApp, tabsWith } from "../../test/renderMonitoringApp";
import type { VariableSpec } from "../schema";

vi.mock("../../charts", async () => {
  const { createElement } = await import("react");
  return { default: ({ data }: { data: { series: unknown[] } }) => createElement("p", null, `chart ${data.series.length}`) };
});

beforeEach(() => localStorage.clear());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const SHOP = { kind: "project" as const, id: "p1", name: "Shop" };
const ok = { result_type: "matrix" as const, series: [{ labels: { job: "api" }, points: [[1, 1]] as [number, number][] }] };

const queries = (api: FakeMonitoringApi) =>
  api.requests.filter((r) => r.url === "/api/monitoring/query/batch").flatMap((r) => (r.body as { queries: QueryRequest[] }).queries.map((q) => q.query));

function page(query: string, vars: VariableSpec[], answers: Record<string, typeof ok> = {}, picked?: Record<string, string[]>) {
  const api = installFakeMonitoringApi({
    projects: [linkedProject("p1", "Shop", "s1")],
    dashboards: { d1: seedDashboard("d1", SHOP, spec("D", [panel("p-1", "P", query)], vars)) },
    labelValues: { "p1|namespace": ["api", "web"], "p1|pod": ["a-1"] },
    queryAnswers: answers,
  }, async () => json([]));
  renderMonitoringApp({ tabs: tabsWith({ page: "dashboard", id: "d1", ...(picked ? { vars: picked } : {}) }) });
  return api;
}

describe("a saved default that is no longer a value", () => {
  it("falls back to the first value and says so", async () => {
    const api = page('up{namespace="$namespace"}', [variable("namespace", "Namespace", { default: ["kube-system"] })], { 'up{namespace="api"}': ok });
    expect(await screen.findByText(/kube-system isn't a current value of \$namespace; showing api/)).toBeTruthy();
    expect(await screen.findByText("chart 1")).toBeTruthy();
    expect(queries(api)).toContain('up{namespace="api"}');
  });

  it("falls back to All when the variable has All", async () => {
    page('up{namespace=~"$namespace"}', [variable("namespace", "Namespace", { multi: true, includeAll: true, default: ["gone"] })], { 'up{namespace=~".+"}': ok });
    expect(await screen.findByText(/gone isn't a current value of \$namespace; showing All/)).toBeTruthy();
    expect(await screen.findByText("chart 1")).toBeTruthy();
  });
});

describe("a picked value that is gone", () => {
  it("is kept, and an empty panel says so", async () => {
    page('up{namespace="$namespace"}', [variable("namespace", "Namespace")], { 'up{namespace="old"}': { result_type: "matrix", series: [] } }, { namespace: ["old"] });
    expect(await screen.findByText(/\$namespace is "old", which isn't a current value/)).toBeTruthy();
  });
});

describe("a hidden variable", () => {
  it("is not in the bar, and its allValue reaches the query", async () => {
    const api = page('up{cluster=~"$cluster"}', [variable("cluster", "Cluster", { multi: true, includeAll: true, default: "all", allValue: ".*", hidden: true })], { 'up{cluster=~".*"}': ok });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /^Cluster/ })).toBeNull();
    expect(queries(api)).toContain('up{cluster=~".*"}');
  });
});

describe("a custom list", () => {
  it("offers its own values, with no label read", async () => {
    const api = page('up{level="$level"}', [{ name: "level", label: "Level", type: "custom", query: "Info : info, Error : err", multi: false, includeAll: false, default: [] }], { 'up{level="info"}': ok });
    expect(await screen.findByRole("button", { name: "Level: Info" })).toBeTruthy();
    expect(await screen.findByText("chart 1")).toBeTruthy();
    expect(api.requests.some((r) => r.url.startsWith("/api/monitoring/label-values"))).toBe(false);
  });
});

describe("a text box", () => {
  it("starts empty, filters when typed in, and shows all again when cleared", async () => {
    const user = userEvent.setup();
    const api = page('{app="x"} |~ "(?i)$q"', [{ name: "q", label: "Search", type: "textbox", multi: false, includeAll: false, default: [] }], {
      '{app="x"} |~ "(?i)"': ok, '{app="x"} |~ "(?i)boom"': ok,
    });
    const input = await screen.findByRole("textbox", { name: "Search:" });
    await waitFor(() => expect(queries(api)).toContain('{app="x"} |~ "(?i)"'));
    await user.type(input, "boom");
    await waitFor(() => expect(queries(api)).toContain('{app="x"} |~ "(?i)boom"'));
    await user.clear(input);
    await waitFor(() => expect(queries(api).at(-1)).toBe('{app="x"} |~ "(?i)"'));
  });
});

describe("All on a custom list", () => {
  it("is exactly the listed values when there is no allValue", async () => {
    const api = page('up{level=~"$level"}', [{ name: "level", label: "Level", type: "custom", query: "info, warn", multi: true, includeAll: true, default: "all" }], { 'up{level=~"info|warn"}': ok });
    expect(await screen.findByText("chart 1")).toBeTruthy();
    expect(queries(api)).toContain('up{level=~"info|warn"}');
  });
});
