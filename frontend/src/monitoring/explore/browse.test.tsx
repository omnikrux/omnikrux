import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { QueryResponse } from "../api/types";
import type { CatalogOut } from "../catalog/api";
import { catalogOf, metric, source, stream } from "../catalog/fixtures";
import { fakeBox } from "../charts/panelFixtures";
import { intercept, linkedProject, linkTo, serverFailure } from "../test/dashboardSeeds";
import { installFakeMonitoringApi, type FakeMonitoringApi } from "../test/fakeMonitoringApi";
import { renderMonitoringApp, seedProject, tabsWith } from "../test/renderMonitoringApp";
import type { ExploreView } from "../shell/tabState";
import { windowWords } from "./BrowseList";
import { pushTrail, readTrail } from "./trailStore";

vi.mock("../charts", async () => {
  const { createElement } = await import("react");
  return { default: ({ data }: { data: { series: unknown[] } }) => createElement("span", { "data-chart": "" }, `chart ${data.series.length}`) };
});

beforeEach(() => localStorage.clear());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });

const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const answer: Partial<QueryResponse> = { result_type: "matrix", series: [{ labels: { job: "a" }, points: [[1, 1], [2, 2]] }], took_ms: 5 };

const BUILT = new Date(Date.now() - 5 * 60_000).toISOString();
const histogram = ["_bucket", "_sum", "_count"].map((suffix) =>
  metric(`http_request_duration_seconds${suffix}`, { type: "histogram", family: "http_request_duration_seconds", labels: suffix === "_bucket" ? ["le", "route"] : ["route"] }));
const promCatalog = (): CatalogOut => catalogOf("p1", source("s1", {
  built_at: BUILT,
  metrics: [
    metric("http_requests_total", { type: "counter", labels: ["pod", "route", "status"] }),
    ...histogram,
    metric("container_memory_working_set_bytes", { type: "gauge", labels: ["namespace"] }),
    metric("up", { type: "gauge", labels: ["job"] }),
  ],
}));
const lokiCatalog = (): CatalogOut => catalogOf("p1", source("l1", {
  source_type: "loki", built_at: BUILT,
  streams: [stream("app", ["api", "web"]), stream("level", ["error", "info"])],
}));

type Batch = { queries: { query: string; project_id: string }[] };
const batches = (api: FakeMonitoringApi) => api.requests.filter((r) => r.url === "/api/monitoring/query/batch").map((r) => r.body as Batch);

function prom(catalog: CatalogOut = promCatalog(), extra: Partial<Parameters<typeof installFakeMonitoringApi>[0]> = {}) {
  return installFakeMonitoringApi({
    projects: [linkedProject("p1", "prod-east", "s1")],
    catalogs: { p1: catalog },
    queryAnswers: new Proxy({} as never, { get: () => answer }),
    labelValues: { "p1|status": ["200", "404", "500"], "p1|pod": ["a", "b"], "p1|route": ["/x"] },
    ...extra,
  }, async () => json([]));
}
function loki() {
  return installFakeMonitoringApi({
    projects: [{ ...seedProject("p1", "prod-east"), links: [linkTo("l1", "loki")] }],
    catalogs: { p1: lokiCatalog() },
    queryAnswers: new Proxy({} as never, { get: () => answer }),
  }, async () => json([]));
}

async function openExplore(view: ExploreView = { page: "explore", project: "p1" }) {
  renderMonitoringApp({ tabs: tabsWith(view) });
  const heading = await screen.findByRole("heading", { level: 1, name: "Explore" });
  await waitFor(() => expect(document.activeElement).toBe(heading));
}
const query = () => screen.getByRole("textbox", { name: "Query" }) as HTMLTextAreaElement;
const list = () => screen.findByRole("listbox", { name: /^(Metrics|Log streams)$/ });
const pickMetric = async (user: ReturnType<typeof userEvent.setup>, name: string) => {
  const box = await list();
  await user.click(await within(box).findByRole("option", { name: new RegExp(`^${name}\\b`) }));
};

describe("Browse metrics and log streams", () => {
  beforeEach(() => fakeBox());

  it("the list shows counts, names and types", async () => {
    prom();
    await openExplore();
    expect(await screen.findByRole("heading", { name: "Metrics in s1 name · 4" })).toBeTruthy();
    const box = await list();
    expect(box.getAttribute("aria-keyshortcuts")).toBe("b");
    const option = within(box).getByRole("option", { name: /http_requests_total/ });
    expect(within(option).getByText("counter")).toBeTruthy();
    // The histogram family is one line.
    expect(within(box).getAllByRole("option")).toHaveLength(4);
    expect(within(box).getByText("http_request_duration_seconds")).toBeTruthy();
    expect(await screen.findByText("Known metrics from 5 min ago")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Refresh list" })).toBeTruthy();
  });

  it("picking a metric writes and runs its query", async () => {
    const api = prom();
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "http_requests_total");
    const text = "sum by (route) (rate(http_requests_total[$__rate_interval]))";
    expect(query().value).toBe(text);
    // The run reads the text with its variables filled in, on this project.
    await waitFor(() => expect(batches(api).at(-1)?.queries[0]).toMatchObject({ query: expect.stringMatching(/^sum by \(route\) \(rate\(http_requests_total\[\d+\w\]\)\)$/), project_id: "p1" }));
    // The keyboard stays in the list.
    expect(document.activeElement).toBe(await list());
    expect(screen.getByRole("option", { name: /http_requests_total/ }).getAttribute("aria-selected")).toBe("true");
  });

  it("a metric the catalog listed no labels for reads them on pick (M20 R6)", async () => {
    const api = prom(catalogOf("p1", source("s1", { built_at: BUILT, metrics: [metric("kube_pod_info", { type: "gauge", labels: [] })] })),
      { labelValues: { "p1|__names__": ["__name__", "namespace", "pod"], "p1|namespace": ["demo"], "p1|pod": ["a"] } });
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "kube_pod_info");
    expect(await screen.findByRole("button", { name: "namespace=demo" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /__name__/ })).toBeNull();
    const read = api.requests.find((r) => r.url.startsWith("/api/monitoring/label-names"));
    expect(decodeURIComponent(read?.url ?? "")).toContain("match=kube_pod_info");
  });

  it("an Only chip narrows the query", async () => {
    const api = prom();
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "http_requests_total");
    const chip = await screen.findByRole("button", { name: "status=500" });
    await user.click(chip);
    expect(query().value).toBe('sum by (route) (rate(http_requests_total{status="500"}[$__rate_interval]))');
    expect(screen.getByRole("button", { name: "status=500" }).getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "status=500" }));
    await waitFor(() => expect(batches(api).at(-1)?.queries[0].query).toContain('status="500"'));
    // The values were read for this project and the metric.
    const read = api.requests.find((r) => r.url.startsWith("/api/monitoring/label-values") && r.url.includes("label=status"));
    expect(read?.url).toContain("project_id=p1");
    expect(decodeURIComponent(read?.url ?? "")).toContain("match=http_requests_total");
    // Again: the chip toggles off.
    await user.click(screen.getByRole("button", { name: "status=500" }));
    expect(query().value).toBe("sum by (route) (rate(http_requests_total[$__rate_interval]))");
  });

  it("Only offers namespace, pod and container ahead of kube-state-metrics' chart labels", async () => {
    const ksm = [
      "app_kubernetes_io_component", "app_kubernetes_io_instance", "app_kubernetes_io_managed_by",
      "app_kubernetes_io_name", "app_kubernetes_io_part_of", "app_kubernetes_io_version",
      "container", "helm_sh_chart", "namespace", "pod", "uid",
    ];
    prom(catalogOf("p1", source("s1", {
      built_at: BUILT,
      metrics: [metric("kube_pod_container_status_restarts_total", { type: "counter", labels: ksm })],
    })), { labelValues: { "p1|namespace": ["demo", "kube-system"], "p1|pod": ["a"], "p1|container": ["c"] } });
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "kube_pod_container_status_restarts_total");
    const only = await screen.findByRole("group", { name: "Only" });
    const shown = [...only.querySelectorAll<HTMLElement>("[data-label]")].map((el) => el.dataset.label);
    // By how many values each has, then by name (uid gets no chips; labels without values get no row).
    expect(shown).toEqual(["namespace", "container", "pod"]);
    await user.click(await within(only).findByRole("button", { name: "namespace=demo" }));
    expect(query().value).toBe('sum(rate(kube_pod_container_status_restarts_total{namespace="demo"}[$__rate_interval]))');
  });

  it("choosing and un-choosing a value leaves its row where it is, with the keyboard on its chip", async () => {
    prom(catalogOf("p1", source("s1", {
      built_at: BUILT,
      metrics: [metric("kube_pod_info", { type: "gauge", labels: ["container", "namespace", "pod"] })],
    })), { labelValues: { "p1|namespace": ["demo"], "p1|pod": ["a", "b"], "p1|container": ["c"] } });
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "kube_pod_info");
    const only = await screen.findByRole("group", { name: "Only" });
    const order = () => [...only.querySelectorAll<HTMLElement>("[data-label]")].map((el) => el.dataset.label);
    const before = order();
    expect(before).toEqual(["pod", "container", "namespace"]);
    // The second label's chip, pressed and then un-pressed.
    const chip = await within(only).findByRole("button", { name: "pod=b" });
    await user.click(chip);
    expect(chip.getAttribute("aria-pressed")).toBe("true");
    expect(order()).toEqual(before);
    expect(document.activeElement).toBe(chip);
    await user.click(chip);
    expect(chip.getAttribute("aria-pressed")).toBe("false");
    expect(order()).toEqual(before);
    expect(document.activeElement).toBe(chip);
  });

  it("Split by another label rewrites the query", async () => {
    prom();
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "http_requests_total");
    expect(await screen.findByRole("button", { name: "route" })).toHaveProperty("ariaPressed", "true");
    await user.click(screen.getByRole("button", { name: "pod" }));
    expect(query().value).toBe("sum by (pod) (rate(http_requests_total[$__rate_interval]))");
    expect(screen.getByRole("button", { name: "pod" }).getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "pod" }));
    // The split label is no longer an Only chip.
    expect(screen.queryByRole("button", { name: "pod=a" })).toBeNull();
    expect(screen.getByRole("button", { name: "route=/x" })).toBeTruthy();
  });

  it("chips fold after eight values", async () => {
    const many = Array.from({ length: 12 }, (_, i) => `v${String(i).padStart(2, "0")}`);
    prom(promCatalog(), { labelValues: { "p1|status": many, "p1|pod": ["a", "b"] } });
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "http_requests_total");
    expect(await screen.findByRole("button", { name: "status=v07" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "status=v08" })).toBeNull();
    // The rest open in place, never in a popover; the keyboard goes to the first value it shows.
    const more = screen.getByRole("button", { name: "4 more" });
    expect(more.getAttribute("aria-expanded")).toBe("false");
    more.focus();
    await user.keyboard("{Enter}");
    expect(screen.queryByRole("combobox", { name: "Filter values" })).toBeNull();
    expect(screen.getByRole("button", { name: "status=v11" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "4 more" })).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "status=v08" }));
    await user.keyboard("{Enter}");
    expect(query().value).toContain('status="v08"');
    expect(screen.getByRole("button", { name: "status=v08" }).getAttribute("aria-pressed")).toBe("true");
    expect(document.activeElement).not.toBe(document.body);
  });

  it("high-cardinality labels get no chips", async () => {
    const sixty = Array.from({ length: 60 }, (_, i) => `pod-${i}`);
    prom(catalogOf("p1", source("s1", {
      built_at: BUILT,
      metrics: [metric("container_cpu_usage_seconds_total", { type: "counter", labels: ["container_id", "id", "image_id", "namespace", "pod", "uid"] })],
    })), { labelValues: { "p1|pod": sixty, "p1|namespace": ["demo", "web"], "p1|id": ["/a"], "p1|uid": ["u1"], "p1|container_id": ["c1"], "p1|image_id": ["i1"] } });
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "container_cpu_usage_seconds_total");
    const only = await screen.findByRole("group", { name: "Only" });
    expect([...only.querySelectorAll<HTMLElement>("[data-label]")].map((el) => el.dataset.label)).toEqual(["namespace"]);
    expect(screen.queryByRole("button", { name: /^pod=/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /^(id|uid|container_id|image_id)=/ })).toBeNull();
    const split = screen.getByRole("group", { name: "Split by" });
    expect(within(split).queryByRole("button", { name: /^(id|uid|container_id|image_id|pod)$/ })).toBeNull();
    expect(within(split).getByRole("button", { name: "namespace" })).toBeTruthy();
  });

  it("a stream label with many values gets no chips but stays in the list", async () => {
    const sixty = Array.from({ length: 60 }, (_, i) => `pod-${i}`);
    installFakeMonitoringApi({
      projects: [{ ...seedProject("p1", "prod-east"), links: [linkTo("l1", "loki")] }],
      catalogs: { p1: catalogOf("p1", source("l1", { source_type: "loki", built_at: BUILT, streams: [stream("app", ["api", "web"]), stream("pod", sixty)] })) },
      queryAnswers: new Proxy({} as never, { get: () => answer }),
    }, async () => json([]));
    const user = userEvent.setup();
    await openExplore();
    const box = await list();
    await user.click(await within(box).findByRole("option", { name: "app = api" }));
    const only = await screen.findByRole("group", { name: "Only" });
    expect([...only.querySelectorAll<HTMLElement>("[data-label]")].map((el) => el.dataset.label)).toEqual(["app"]);
    expect(screen.queryByRole("button", { name: /^pod=/ })).toBeNull();
    expect(within(box).getByRole("group", { name: "pod" })).toBeTruthy();
  });

  it("dropping a value of a label with many values hands the keyboard on", async () => {
    const sixty = Array.from({ length: 60 }, (_, i) => `pod-${i}`);
    installFakeMonitoringApi({
      projects: [{ ...seedProject("p1", "prod-east"), links: [linkTo("l1", "loki")] }],
      catalogs: { p1: catalogOf("p1", source("l1", { source_type: "loki", built_at: BUILT, streams: [stream("namespace", ["demo", "web"]), stream("pod", sixty)] })) },
      // What the source answers under the other chosen values.
      labelValues: { "p1|namespace": ["demo", "web"], "p1|pod": sixty },
      queryAnswers: new Proxy({} as never, { get: () => answer }),
    }, async () => json([]));
    const user = userEvent.setup();
    await openExplore();
    const box = await list();
    // Pick a pod from the list: its line shows only that chip.
    await user.click(await within(box).findByRole("option", { name: "pod = pod-1" }));
    const only = await screen.findByRole("group", { name: "Only" });
    const order = () => [...only.querySelectorAll<HTMLElement>("[data-label]")].map((el) => el.dataset.label);
    expect(order()).toEqual(["pod", "namespace"]);
    await user.click(within(only).getByRole("button", { name: "namespace=demo" }));
    expect(query().value).toBe('{namespace="demo",pod="pod-1"}');
    const pod = within(only).getByRole("button", { name: "pod=pod-1" });
    pod.focus();
    await user.keyboard("{Enter}");
    // The pod is dropped, its line goes, and the keyboard moves to the next line's chip.
    expect(query().value).toBe('{namespace="demo"}');
    expect(order()).toEqual(["namespace"]);
    expect(document.activeElement).not.toBe(document.body);
    expect(document.activeElement).toBe(within(only).getByRole("button", { name: "namespace=demo" }));
  });

  it("a chip picked with Enter is kept even when empty; a clicked one only when it settles with data", async () => {
    prom(promCatalog(), { queryAnswers: new Proxy({} as never, { get: () => ({ result_type: "matrix", series: [], took_ms: 3 }) }) });
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "http_requests_total");
    const keyed = 'sum by (route) (rate(http_requests_total{status="500"}[$__rate_interval]))';
    const chip = await screen.findByRole("button", { name: "status=500" });
    chip.focus();
    await user.keyboard("{Enter}");
    expect(query().value).toBe(keyed);
    // An explicit run: kept on its answer, empty as it is.
    await waitFor(() => expect(readTrail("p1").map((e) => e.expr)).toEqual([keyed]));
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "status=500" }));
    // A click is not explicit: an empty answer, left alone past the pause, isn't kept.
    await user.click(screen.getByRole("button", { name: "status=404" }));
    expect(query().value).toContain('status="404"');
    await new Promise((r) => setTimeout(r, 2300));
    expect(readTrail("p1").map((e) => e.expr)).toEqual([keyed]);
  }, 10000);

  it("chips keep their order after an Only", async () => {
    const api = prom(catalogOf("p1", source("s1", {
      built_at: BUILT,
      metrics: [metric("kube_pod_info", { type: "gauge", labels: ["container", "namespace", "node", "pod"] })],
    })), { labelValues: { "p1|namespace": ["demo", "kube-system"], "p1|pod": ["a", "b", "c"], "p1|container": ["c"], "p1|node": ["n1", "n2"] } });
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "kube_pod_info");
    const only = await screen.findByRole("group", { name: "Only" });
    const order = () => [...only.querySelectorAll<HTMLElement>("[data-label]")].map((el) => el.dataset.label);
    // Most values first, then by name.
    expect(order()).toEqual(["pod", "namespace", "node", "container"]);
    const chips = () => [...only.querySelectorAll("button")].map((b) => b.textContent);
    const before = chips();
    await user.click(within(only).getByRole("button", { name: "namespace=demo" }));
    // The other labels' values are read again under the chosen value; nothing moves meanwhile.
    expect(order()).toEqual(["pod", "namespace", "node", "container"]);
    expect(chips()).toEqual(before);
    await waitFor(() => {
      const read = api.requests.filter((r) => r.url.includes("label=pod")).at(-1);
      expect(decodeURIComponent(read?.url ?? "")).toContain('match=kube_pod_info{namespace="demo"}');
    });
    // A label's own values are read without its own choice, so the others stay offered.
    const own = api.requests.filter((r) => r.url.includes("label=namespace")).at(-1);
    expect(decodeURIComponent(own?.url ?? "")).not.toContain('namespace="demo"');
    await new Promise((r) => setTimeout(r, 50));
    expect(order()).toEqual(["pod", "namespace", "node", "container"]);
    expect(document.activeElement).toBe(within(only).getByRole("button", { name: "namespace=demo" }));
  });

  it("a hand-edited query unpresses the chips", async () => {
    prom();
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "http_requests_total");
    await user.click(await screen.findByRole("button", { name: "status=500" }));
    expect(screen.getByRole("button", { name: "status=500" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "route" }).getAttribute("aria-pressed")).toBe("true");
    fireEvent.change(query(), { target: { value: 'sum(rate(http_requests_total{status="404"}[5m]))' } });
    expect(screen.getByRole("button", { name: "status=500" }).getAttribute("aria-pressed")).toBe("false");
    expect(screen.getByRole("button", { name: "route" }).getAttribute("aria-pressed")).toBe("false");
    expect(screen.getByText("You edited the query by hand. A chip now starts a new query from that chip.")).toBeTruthy();
    // The list no longer says the text is that metric either.
    expect(screen.getByRole("option", { name: /http_requests_total/ }).getAttribute("aria-selected")).toBe("false");
  });

  it("a hand-edited log query leaves no stream chosen in the list", async () => {
    loki();
    const user = userEvent.setup();
    await openExplore();
    const box = await list();
    await user.click(await within(box).findByRole("option", { name: "app = api" }));
    expect(within(box).getByRole("option", { name: "app = api" }).getAttribute("aria-selected")).toBe("true");
    fireEvent.change(query(), { target: { value: '{app="nope"}' } });
    expect(within(box).getByRole("option", { name: "app = api" }).getAttribute("aria-selected")).toBe("false");
    expect(screen.getByRole("button", { name: "app=api" }).getAttribute("aria-pressed")).toBe("false");
  });

  it("a chip after a hand edit starts from that chip", async () => {
    prom();
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "http_requests_total");
    await user.click(await screen.findByRole("button", { name: "status=500" }));
    fireEvent.change(query(), { target: { value: "up" } });
    await user.click(screen.getByRole("button", { name: "pod=a" }));
    // The metric and split stay; the Only is that chip alone (status=500 is gone), not a toggle.
    expect(query().value).toBe('sum by (route) (rate(http_requests_total{pod="a"}[$__rate_interval]))');
    expect(screen.getByRole("button", { name: "pod=a" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("button", { name: "status=500" }).getAttribute("aria-pressed")).toBe("false");
    expect(screen.queryByText(/You edited the query by hand/)).toBeNull();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "pod=a" }));
  });

  it("typing the chips' query again re-attaches them", async () => {
    prom();
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "http_requests_total");
    await user.click(await screen.findByRole("button", { name: "status=500" }));
    const text = query().value;
    fireEvent.change(query(), { target: { value: `${text} x` } });
    expect(screen.getByRole("button", { name: "status=500" }).getAttribute("aria-pressed")).toBe("false");
    fireEvent.change(query(), { target: { value: text } });
    expect(screen.getByRole("button", { name: "status=500" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.queryByText(/You edited the query by hand/)).toBeNull();
    // A chip toggles again.
    await user.click(screen.getByRole("button", { name: "status=500" }));
    expect(query().value).toBe("sum by (route) (rate(http_requests_total[$__rate_interval]))");
  });

  it("the list shows the full name on hover", async () => {
    prom(catalogOf("p1", source("s1", {
      built_at: BUILT,
      metrics: [metric("aggregator_discovery_aggregation_count_total", { type: "counter", help: "[ALPHA] Counter of number of times discovery was aggregated", labels: ["job"] })],
    })));
    await openExplore();
    const box = await list();
    const option = await within(box).findByRole("option", { name: /aggregator_discovery/ });
    const name = within(option).getByText("aggregator_discovery_aggregation_count_total");
    expect(name.getAttribute("title")).toBe("aggregator_discovery_aggregation_count_total");
    expect(option.getAttribute("aria-description")).toBe("[ALPHA] Counter of number of times discovery was aggregated");
  });

  it("the list filter clears with a new source", async () => {
    installFakeMonitoringApi({
      projects: [linkedProject("p1", "prod-east", "s1", "s3")],
      catalogs: {
        p1: catalogOf("p1",
          source("s1", { built_at: BUILT, metrics: [metric("kube_pod_info", { labels: ["pod"] }), metric("up", { labels: ["job"] })] }),
          source("s3", { built_at: BUILT, metrics: [metric("node_load1", { labels: ["instance"] })] })),
      },
      queryAnswers: new Proxy({} as never, { get: () => answer }),
    }, async () => json([]));
    const user = userEvent.setup();
    await openExplore({ page: "explore", project: "p1", source: "s1" });
    expect(await screen.findByRole("heading", { name: "Metrics in s1 name · 2" })).toBeTruthy();
    const filter = screen.getByRole("textbox", { name: "Filter the list" }) as HTMLInputElement;
    await user.type(filter, "kube");
    await waitFor(() => expect(within(screen.getByRole("listbox", { name: "Metrics" })).getAllByRole("option")).toHaveLength(1));
    fireEvent.change(screen.getByRole("combobox", { name: "Source" }), { target: { value: "s3" } });
    expect(await screen.findByRole("heading", { name: "Metrics in s3 name · 1" })).toBeTruthy();
    expect(filter.value).toBe("");
    await waitFor(() => expect(within(screen.getByRole("listbox", { name: "Metrics" })).getAllByRole("option")).toHaveLength(1));
    expect(within(screen.getByRole("listbox", { name: "Metrics" })).getByText("node_load1")).toBeTruthy();
    expect(screen.queryByText("Nothing matches that.")).toBeNull();
  });

  it("editing by hand shows the detached line", async () => {
    prom();
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "http_requests_total");
    await screen.findByRole("button", { name: "route" });
    const line = "You edited the query by hand. A chip now starts a new query from that chip.";
    expect(screen.queryByText(line)).toBeNull();
    fireEvent.change(query(), { target: { value: "up" } });
    expect(screen.getByText(line)).toBeTruthy();
    expect(screen.getByRole("button", { name: "route" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "pod" }));
    expect(screen.queryByText(line)).toBeNull();
    expect(query().value).toBe("sum by (pod) (rate(http_requests_total[$__rate_interval]))");
  });

  it("the filter narrows the list and Esc clears it", async () => {
    prom();
    const user = userEvent.setup();
    await openExplore();
    const box = await list();
    const filter = screen.getByRole("textbox", { name: "Filter the list" });
    await user.type(filter, "mem");
    await waitFor(() => expect(within(box).getAllByRole("option")).toHaveLength(1));
    expect(within(box).getByText("container_memory_working_set_bytes")).toBeTruthy();
    await user.keyboard("{Escape}");
    expect((filter as HTMLInputElement).value).toBe("");
    expect(within(box).getAllByRole("option")).toHaveLength(4);
    expect(document.activeElement).toBe(filter);
    await user.keyboard("{Escape}");
    expect(document.activeElement).toBe(box);
  });

  it("moves with the arrows and picks with Enter", async () => {
    prom();
    const user = userEvent.setup();
    await openExplore();
    const box = await list();
    box.focus();
    // Sorted: container_memory_working_set_bytes, http_request_duration_seconds, http_requests_total, up.
    await user.keyboard("{ArrowDown}{ArrowDown}{Enter}");
    expect(query().value).toBe("sum by (route) (rate(http_requests_total[$__rate_interval]))");
    expect(document.activeElement).toBe(box);
  });

  it("Refresh list in logs mode gives the chips the new values", async () => {
    const api = loki();
    api.state.labelValues["p1|level"] = ["error", "info"];
    const user = userEvent.setup();
    await openExplore();
    const box = await list();
    await user.click(await within(box).findByRole("option", { name: "app = api" }));
    expect(await screen.findByRole("button", { name: "level=error" })).toBeTruthy();
    api.state.labelValues["p1|level"] = ["error", "info", "fatal"];
    await user.click(screen.getByRole("button", { name: "Refresh list" }));
    expect(await screen.findByRole("button", { name: "level=fatal" })).toBeTruthy();
  });

  it("log streams are grouped by label", async () => {
    const api = loki();
    api.state.labelValues["p1|level"] = ["error", "info"];
    const user = userEvent.setup();
    await openExplore();
    expect(await screen.findByRole("heading", { name: "Log streams in l1 name · 4" })).toBeTruthy();
    const box = await list();
    expect(box.getAttribute("aria-label")).toBe("Log streams");
    const app = within(box).getByRole("group", { name: "app" });
    expect(within(app).getAllByRole("option").map((o) => o.textContent)).toEqual(["app = api", "app = web"]);
    expect(within(box).getByRole("group", { name: "level" })).toBeTruthy();
    await user.click(within(app).getByRole("option", { name: "app = api" }));
    expect(query().value).toBe('{app="api"}');
    await waitFor(() => expect(batches(api).at(-1)?.queries[0]).toMatchObject({ query: '{app="api"}', project_id: "p1" }));
    // Only chips use the stream values; Split by offers the stream labels.
    expect(await screen.findByRole("button", { name: "level=error" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "level=error" }));
    expect(query().value).toBe('{app="api",level="error"}');
    // The label picked from the list is the stream: it isn't offered as a split.
    expect(screen.queryByRole("button", { name: "app" })).toBeNull();
  });

  it("an empty stream list names the window it checked", async () => {
    installFakeMonitoringApi({
      projects: [{ ...seedProject("p1", "prod-east"), links: [linkTo("l1", "loki")] }],
      catalogs: { p1: catalogOf("p1", source("l1", { source_type: "loki", built_at: BUILT, stream_window_seconds: 604800 })) },
    }, async () => json([]));
    await openExplore();
    expect(await screen.findByText("No log streams in the last 7 days.")).toBeTruthy();
    expect(windowWords(604800)).toBe("7 days");
    expect(windowWords(3600)).toBe("1 hour");
  });

  it("a Loki that failed doesn't claim there are no streams", async () => {
    installFakeMonitoringApi({
      projects: [{ ...seedProject("p1", "prod-east"), links: [linkTo("l1", "loki")] }],
      catalogs: { p1: catalogOf("p1", source("l1", { source_type: "loki", built_at: BUILT, state: "error", message: "The source answered HTTP 500.", stream_window_seconds: null })) },
    }, async () => json([]));
    await openExplore();
    expect(await screen.findByText(/The source answered HTTP 500\./)).toBeTruthy();
    expect(screen.queryByText(/No log streams in the last/)).toBeNull();
    expect(screen.queryByText("This source lists no log streams yet.")).toBeNull();
  });

  it("a logs list never shows Prometheus notes", async () => {
    const note = "Labels per metric come from the first 50000 series.";
    const loki = "Showing the first 50 log labels.";
    installFakeMonitoringApi({
      projects: [{ ...seedProject("p1", "prod-east"), links: [linkTo("s1"), linkTo("l1", "loki")] }],
      catalogs: {
        p1: catalogOf("p1",
          source("s1", { built_at: BUILT, notes: [note], metrics: [metric("up", { labels: ["job"] })] }),
          source("l1", { source_type: "loki", built_at: BUILT, notes: [loki], stream_window_seconds: 604800, streams: [stream("app", ["api"])] })),
      },
    }, async () => json([]));
    const user = userEvent.setup();
    await openExplore({ page: "explore", project: "p1", source: "l1" });
    await screen.findByRole("heading", { name: "Log streams in l1 name · 1" });
    expect(screen.queryByText(note)).toBeNull();
    await user.click(screen.getByRole("button", { name: "About this list" }));
    const tip = screen.getByRole("tooltip");
    expect(tip.textContent).toContain(loki);
    expect(tip.textContent).not.toContain("50000");
  });

  it("log stream chips keep the chosen stream and read nothing twice", async () => {
    const warned = [vi.spyOn(console, "warn").mockImplementation(() => {}), vi.spyOn(console, "error").mockImplementation(() => {})];
    const api = loki();
    const user = userEvent.setup();
    await openExplore();
    const box = await list();
    await user.click(await within(box).findByRole("option", { name: "app = api" }));
    // A log query lists its lines and has no chart (Task 8): one read of the lines, no volume.
    const lineReads = () => batches(api).filter((b) => b.queries[0].query === '{app="api"}');
    await waitFor(() => expect(lineReads()).toHaveLength(1));
    const before = batches(api).length;
    // With no chart there's nothing to split: only the Only chips are offered.
    await screen.findByRole("group", { name: "Only" });
    expect(screen.queryByRole("group", { name: "Split by" })).toBeNull();
    expect(screen.queryByRole("button", { name: "level" })).toBeNull();
    // The stream stays chosen and the text is the same: the lines aren't read again.
    expect(query().value).toBe('{app="api"}');
    expect(screen.getByRole("button", { name: "app=api" }).getAttribute("aria-pressed")).toBe("true");
    await new Promise((r) => setTimeout(r, 450));
    expect(lineReads()).toHaveLength(1);
    expect(batches(api)).toHaveLength(before);
    expect(batches(api).some((b) => /count_over_time/.test(b.queries[0].query))).toBe(false);
    // Other labels' values are read once, under the chosen stream; the chosen label's own never.
    const valueReads = api.requests.filter((r) => r.url.startsWith("/api/monitoring/label-values"));
    expect(valueReads.map((r) => new URL(r.url, "http://x").searchParams.get("label"))).toEqual(["level"]);
    expect(new URL(valueReads[0].url, "http://x").searchParams.get("match")).toBe('{app="api"}');
    expect(warned.flatMap((w) => w.mock.calls).filter((c) => String(c[0]).includes("Duplicate"))).toEqual([]);
  });

  it("going back in the trail brings back the chips that wrote the query, and never says it was edited", async () => {
    const api = loki();
    api.state.labelValues["p1|level"] = ["error", "info"];
    api.state.labelValues["p1|app"] = ["api", "web"];
    pushTrail("p1", { expr: '{app="api",level="error"}', sourceId: "l1", at: 1, chips: { metric: null, stream: true, split: null, only: { app: "api", level: "error" } } });
    pushTrail("p1", { expr: '{app="web"} |= "x"', sourceId: "l1", at: 2 });
    const user = userEvent.setup();
    await openExplore();
    const trail = await screen.findByRole("toolbar", { name: "Earlier queries" });
    // The chips' choice tells the entry apart, not the first characters of its text.
    const chosen = within(trail).getByRole("button", { name: '{app="api",level="error"}' });
    expect(chosen.textContent).toBe("app=api · level=error");
    await user.click(chosen);
    expect(query().value).toBe('{app="api",level="error"}');
    await waitFor(() => expect(screen.getByRole("button", { name: "level=error" }).getAttribute("aria-pressed")).toBe("true"));
    expect(screen.getByRole("button", { name: "app=api" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.queryByText(/You edited the query by hand/)).toBeNull();
    // A text no chips wrote clears them: nothing claims a hand edit.
    await user.click(within(trail).getByRole("button", { name: '{app="web"} |= "x"' }));
    expect(query().value).toBe('{app="web"} |= "x"');
    await waitFor(() => expect(screen.queryByRole("group", { name: "Only" })).toBeNull());
    expect(screen.queryByText(/You edited the query by hand/)).toBeNull();
  });

  it("log Only chips offer only values that go with the chosen stream", async () => {
    const api = loki();
    api.state.labelValues["p1|level"] = ["error"];
    const user = userEvent.setup();
    await openExplore();
    const box = await list();
    await user.click(await within(box).findByRole("option", { name: "app = api" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "level=error" })).toBeTruthy());
    // info is in the catalog, but not in the app=api streams.
    expect(screen.queryByRole("button", { name: "level=info" })).toBeNull();
    // The chosen label still offers its other values.
    expect(screen.getByRole("button", { name: "app=web" })).toBeTruthy();
  });

  it("chips leave out le and quantile for any metric", async () => {
    prom(catalogOf("p1", source("s1", { built_at: BUILT, metrics: [metric("wait_total", { type: "counter", labels: ["le", "quantile", "route"] })] })));
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "wait_total");
    await screen.findByRole("button", { name: "route" });
    expect(screen.queryByRole("button", { name: "le" })).toBeNull();
    expect(screen.queryByRole("button", { name: "quantile" })).toBeNull();
  });

  it("values that can't be read say why and can be tried again", async () => {
    prom();
    intercept((url) => (url.includes("/label-values") ? serverFailure(502, "unreachable", "Prometheus didn't answer in time.") : null));
    const user = userEvent.setup();
    await openExplore();
    await pickMetric(user, "http_requests_total");
    expect(await screen.findByText(/status: couldn't read its values: Prometheus didn't answer in time\./)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Try again" }).length).toBeGreaterThan(0);
  });

  it("b focuses the list", async () => {
    prom();
    const user = userEvent.setup();
    await openExplore();
    const box = await list();
    await user.keyboard("b");
    expect(document.activeElement).toBe(box);
  });

  it("letters typed on the list go into its filter", async () => {
    prom();
    const user = userEvent.setup();
    await openExplore();
    const box = await list();
    await user.keyboard("b");
    expect(document.activeElement).toBe(box);
    await user.keyboard("up");
    const filter = screen.getByRole("textbox", { name: "Filter the list" }) as HTMLInputElement;
    expect(document.activeElement).toBe(filter);
    expect(filter.value).toBe("up");
    await waitFor(() => expect(within(box).getAllByRole("option").map((o) => o.textContent)).toEqual(["up gauge"]));
    // The query and the page's letters are left alone.
    expect(query().value).toBe("");
  });

  it("a catalog that can't be read says so and tries again", async () => {
    prom(promCatalog(), { catalogs: {} });
    const user = userEvent.setup();
    await openExplore();
    expect(await screen.findByText(/^Couldn't read the list: /)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Try again" }));
  });

  it("a list of 5000 metrics renders only the visible rows", async () => {
    const many = catalogOf("p1", source("s1", {
      built_at: BUILT,
      metrics: Array.from({ length: 5000 }, (_, i) => metric(`metric_${String(i).padStart(4, "0")}_total`, { type: "counter", labels: ["route"] })),
    }));
    prom(many);
    await openExplore();
    expect(await screen.findByRole("heading", { name: "Metrics in s1 name · 5000" })).toBeTruthy();
    const box = await list();
    await waitFor(() => expect(within(box).getAllByRole("option").length).toBeGreaterThan(0));
    expect(within(box).getAllByRole("option").length).toBeLessThan(60);
  });
});

describe("A list that couldn't be read says nothing about its contents", () => {
  beforeEach(() => fakeBox());
  const GONE = "Can't reach kind-gone, so s1 name can't be read. Check that the cluster is running. If it's gone for good, an Administrator can remove it in Settings.";

  it("an unreachable source's list says nothing about its contents", async () => {
    prom(catalogOf("p1", source("s1", { built_at: BUILT, state: "error", message: GONE })));
    await openExplore();
    expect(await screen.findByText(GONE, { exact: false })).toBeTruthy();
    expect(screen.queryByText("This source lists no metrics yet.")).toBeNull();
    expect(screen.queryByText("Nothing matches that.")).toBeNull();
  });

  it("a group with one failed Loki doesn't say no streams beside the failure", async () => {
    // Two Lokis: the one shown failed, the other answered with nothing.
    installFakeMonitoringApi({
      projects: [{ ...seedProject("p1", "prod-east"), links: [linkTo("l1", "loki"), linkTo("l2", "loki")] }],
      catalogs: {
        p1: catalogOf("p1",
          source("l1", { source_type: "loki", built_at: BUILT, state: "error", message: "The source answered HTTP 500.", stream_window_seconds: null }),
          source("l2", { source_type: "loki", built_at: BUILT, stream_window_seconds: 604800 })),
      },
    }, async () => json([]));
    await openExplore({ page: "explore", project: "p1", source: "l1" });
    expect(await screen.findByText(/The source answered HTTP 500\./)).toBeTruthy();
    expect(screen.queryByText(/No log streams in the last/)).toBeNull();
    expect(screen.queryByText("This source lists no log streams yet.")).toBeNull();
  });
});

describe("Log stream order", () => {
  beforeEach(() => fakeBox());

  it("lists namespace and pod ahead of a label full of ids (M20 R7)", async () => {
    installFakeMonitoringApi({
      projects: [{ ...seedProject("p1", "prod-east"), links: [linkTo("l1", "loki")] }],
      catalogs: { p1: catalogOf("p1", source("l1", { source_type: "loki", built_at: BUILT, streams: [
        stream("k8s_container_name", ["1b4e28ba-2fa1-11d2-883f-0016d3cca427"]),
        stream("cluster", ["c"]), stream("k8s_namespace_name", ["demo"]),
      ] })) },
      queryAnswers: new Proxy({} as never, { get: () => answer }),
    }, async () => json([]));
    await openExplore();
    const box = await list();
    await within(box).findByRole("option", { name: /demo/ });
    const names = within(box).getAllByRole("option").map((o) => o.textContent ?? "");
    expect(names.map((n) => n.replace(/\s*=.*$/, ""))).toEqual(["k8s_namespace_name", "cluster", "k8s_container_name"]);
  });
});
