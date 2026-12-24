import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { GroupOut, LinkOut, ProjectOut, SourceOut } from "../api/types";
import type { Plan } from "../../api/types";
import type { AlertChangeOut, RuleOut, TargetOut } from "../alerts/api";
import { installFakeMonitoringApi } from "../test/fakeMonitoringApi";
import { renderMonitoringApp, seedProject, tabsWith } from "../test/renderMonitoringApp";
import { panel, seedDashboard, spec } from "../test/dashboardSeeds";
import { editSessions } from "../dashboards/editor/useDashboardEditor";
import { record, release, status, TOOLS } from "../install/tools.testdata";

beforeEach(() => { localStorage.clear(); editSessions.clear(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const T = "2026-01-01T00:00:00Z";
const json = (body: unknown) => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } });
const fallback = async () => json([]);

function source(id: string, name: string, over: Partial<SourceOut> = {}): SourceOut {
  return {
    id, name, type: "prometheus", reach: "url", url: "http://prom.example:9090", cluster_id: null, cluster_name: null, namespace: null,
    service: null, port: null, scheme: "http", path_prefix: "",
    auth: { type: "none", username: null, header_name: null, has_password: false, has_token: false, has_api_key: false, has_client_key: false, has_client_cert: false },
    headers: [], has_ca: false, created_by_project_id: null, used_by: [], health: { state: "unknown", message: null, version: null, checked_at: null },
    created_at: T, updated_at: T, ...over,
  };
}
const link = (s: SourceOut, filter = "", over: Partial<LinkOut> = {}): LinkOut => ({
  source_id: s.id, source_name: s.name, source_type: s.type, filter, filter_origin: filter ? "auto" : "none", created_by_project: false, ...over,
});
function project(id: string, name: string, links: LinkOut[] = [], over: Partial<ProjectOut> = {}): ProjectOut {
  return { ...seedProject(id, name), links, ...over };
}
const group = (id: string, name: string, project_ids: string[]): GroupOut => ({ id, name, project_ids, created_at: T, updated_at: T });

const open = (id: string) => renderMonitoringApp({ tabs: tabsWith({ page: "project", id }) });

describe("Project page", () => {
  it("editing a link filter saves it as the user's", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const api = installFakeMonitoringApi({ sources: [prom], projects: [project("p1", "Dev", [link(prom, 'cluster="a"')])] }, fallback);
    open("p1");
    const field = await screen.findByRole("textbox", { name: "Filter for Prom" });
    expect((field as HTMLInputElement).value).toBe('cluster="a"');
    await user.clear(field);
    await user.type(field, 'cluster="b"');
    await user.click(screen.getByRole("button", { name: /^Save filter/ }));
    await waitFor(() => expect(api.requests.some((r) => r.method === "PUT")).toBe(true));
    const put = api.requests.find((r) => r.method === "PUT")!;
    expect(put.url).toBe("/api/monitoring/projects/p1/sources/s1");
    expect(put.body).toEqual({ filter: 'cluster="b"', origin: "user" });
    expect(await screen.findByText("Filter saved.")).toBeTruthy();
    // The saved button stays reachable: the keyboard never falls to the page body.
    expect(document.activeElement).not.toBe(document.body);
  });

  it("will not save a filter the server could not read", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const api = installFakeMonitoringApi({ sources: [prom], projects: [project("p1", "Dev", [link(prom)])] }, fallback);
    open("p1");
    await user.type(await screen.findByRole("textbox", { name: "Filter for Prom" }), "nonsense");
    await user.click(screen.getByRole("button", { name: /^Save filter/ }));
    expect(api.requests.some((r) => r.method === "PUT")).toBe(false);
  });

  it("does not say 'Not in a group' when the groups could not be read", async () => {
    const prom = source("s1", "Prom");
    installFakeMonitoringApi({ sources: [prom], projects: [project("p1", "Dev", [link(prom)])] }, fallback);
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      if (String(url).startsWith("/api/monitoring/groups")) return Promise.resolve(new Response(JSON.stringify({ detail: "down" }), { status: 500, headers: { "content-type": "application/json" } }));
      return real(url, init);
    });
    open("p1");
    expect(await screen.findByRole("heading", { name: "Groups" })).toBeTruthy();
    await waitFor(() => expect(screen.queryByText("Loading the groups…")).toBeNull());
    expect(screen.queryByText("Not in a group.")).toBeNull();
  }, 30000);

  it("check data shows what the project sees", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const loki = source("s2", "Logs", { type: "loki" });
    const api = installFakeMonitoringApi({
      sources: [prom, loki], projects: [project("p1", "Dev", [link(prom), link(loki)])],
      fields: {
        s1: { metrics: [{ name: "up", type: null, help: null, unit: null }, { name: "x", type: null, help: null, unit: null }], labels: ["a", "b", "c"], truncated: false },
        s2: { metrics: [], labels: ["app"], truncated: false },
      },
    }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Check data for Prom" }));
    expect(await screen.findByText("2 metrics and 3 labels visible to this project")).toBeTruthy();
    expect(api.requests.some((r) => r.url === "/api/monitoring/sources/s1/fields?project=p1")).toBe(true);
    await user.click(screen.getByRole("button", { name: "Check data for Logs" }));
    expect(await screen.findByText("1 label visible to this project")).toBeTruthy();
  });

  it("says in words when a check fails", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    installFakeMonitoringApi({ sources: [prom], projects: [project("p1", "Dev", [link(prom)])] }, fallback);
    open("p1");
    const button = await screen.findByRole("button", { name: "Check data for Prom" });
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("down")));
    await user.click(button);
    expect(await screen.findByText(/Can't reach the console's server\. Check that it's running, then check again\./)).toBeTruthy();
    expect(document.activeElement).toBe(button);
  });

  it("unlinks a source and keeps the keyboard on the page", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const api = installFakeMonitoringApi({ sources: [prom], projects: [project("p1", "Dev", [link(prom)])] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Unlink Prom" }));
    await waitFor(() => expect(api.state.projects[0].links).toHaveLength(0));
    await screen.findByText("No sources yet. Use an existing one or add one by hand.");
    expect(document.activeElement).not.toBe(document.body);
    expect(api.state.sources).toHaveLength(1);
  });

  it("keeps the keyboard on Cancel when every source is already linked", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    installFakeMonitoringApi({ sources: [prom], projects: [project("p1", "Dev", [link(prom)])] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Use an existing source" }));
    expect(await screen.findByText(/Every source is already linked/)).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Cancel" })));
    await user.keyboard("{Enter}");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Use an existing source" })));
  });

  it("links an existing source with a suggested filter", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const api = installFakeMonitoringApi({
      sources: [prom], projects: [project("p1", "Dev")],
      suggestion: { filter: 'cluster="dev"', origin: "auto", reason: "Matches the cluster's label." },
    }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Use an existing source" }));
    await user.selectOptions(screen.getByLabelText("Source"), "s1");
    await waitFor(() => expect((screen.getByRole("textbox", { name: "Filter for the new link" }) as HTMLInputElement).value).toBe('cluster="dev"'));
    await user.click(screen.getByRole("button", { name: "Link source" }));
    await waitFor(() => expect(api.state.projects[0].links).toHaveLength(1));
    expect(api.requests.find((r) => r.method === "PUT")!.body).toEqual({ filter: 'cluster="dev"', origin: "auto" });
    expect(await screen.findByRole("button", { name: "Unlink Prom" })).toBeTruthy();
  });

  it("adds a source by hand and links it", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({ projects: [project("p1", "Dev")] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Add a source by hand" }));
    await user.type(screen.getByLabelText("Address"), "http://prom.example:9090");
    await user.click(screen.getByRole("button", { name: "Save source" }));
    await waitFor(() => expect(api.state.projects[0].links).toHaveLength(1));
    expect(api.state.sources).toHaveLength(1);
    expect(await screen.findByRole("button", { name: /^Unlink/ })).toBeTruthy();
  });

  it("renames, and shows the server's words when the name is taken", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({ projects: [project("p1", "Dev"), project("p2", "Stage")] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Rename" }));
    const input = screen.getByLabelText("Name");
    expect(document.activeElement).toBe(input);
    await user.clear(input);
    await user.type(input, "Stage");
    await user.click(screen.getByRole("button", { name: "Save name" }));
    expect((await screen.findByRole("alert")).textContent).toContain('A project named "Stage" already exists.');
    await user.clear(input);
    await user.type(input, "Dev 2{Enter}");
    await waitFor(() => expect(api.state.projects[0].name).toBe("Dev 2"));
    expect(await screen.findByRole("heading", { name: "Dev 2" })).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Rename" }));
  });

  it("shows the groups it is in, and that the cluster is gone", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({
      projects: [project("p1", "Dev", [], { kind: "kubernetes", cluster_id: "c-gone", cluster_name: "old", group_ids: ["g1"] })],
      groups: [group("g1", "Prod", ["p1"])],
    }, fallback);
    open("p1");
    expect(await screen.findByText("Cluster no longer connected")).toBeTruthy();
    const page = within(document.querySelector("[data-monitoring-page]") as HTMLElement);
    expect(page.getByText("No dashboards yet. Start one with New dashboard, or copy a ready-made view.")).toBeTruthy();
    expect(page.getByText("Link a Prometheus-compatible or Loki source to get ready-made views.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Prod" }));
    expect(await screen.findByRole("heading", { name: "Prod" })).toBeTruthy();
  });
  it("project page lists dashboards and ready-made views with notes", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const DEV = { kind: "project" as const, id: "p1", name: "Dev" };
    const api = installFakeMonitoringApi({
      sources: [prom],
      projects: [project("p1", "Dev", [link(prom)])],
      dashboards: {
        a1: seedDashboard("a1", DEV, spec("API latency", [panel("a", "A", "up"), panel("b", "B", "up", { x: 12 })])),
        a2: seedDashboard("a2", DEV, spec("Errors", [panel("a", "A", "up")])),
        "ready:p1:nodes": seedDashboard("ready:p1:nodes", DEV, spec("Node health", []), true),
      },
      readyMade: { p1: [{
        key: "nodes", id: "ready:p1:nodes", title: "Node health", description: "CPU, memory and disk of each node.",
        missing: ["node_exporter"], notes: ["Node exporter isn't reporting, so node panels stay empty."], checked: true, check_message: null,
      }] },
    }, fallback);
    open("p1");
    const list = await screen.findByRole("list", { name: "Dashboards of Dev" });
    const rows = within(list).getAllByRole("listitem");
    expect(rows.map((r) => within(r).getByRole("button").textContent)).toEqual([
      expect.stringContaining("API latency"), expect.stringContaining("Errors"),
    ]);
    expect(within(rows[0]).getByText("2 panels")).toBeTruthy();
    expect(within(rows[1]).getByText("1 panel")).toBeTruthy();
    expect(within(rows[0]).getByText(/^saved /)).toBeTruthy();
    const ready = screen.getByRole("list", { name: "Ready-made views" });
    expect(within(ready).getByText("Node health")).toBeTruthy();
    expect(within(ready).getByText("CPU, memory and disk of each node.")).toBeTruthy();
    expect(within(ready).getByText("Node exporter isn't reporting, so node panels stay empty.")).toBeTruthy();
    expect(screen.queryByText(/Link a Prometheus-compatible source/)).toBeNull();
    // Ctrl+Enter opens a dashboard in a new tab; a click opens it here.
    fireEvent.keyDown(within(rows[1]).getByRole("button"), { key: "Enter", ctrlKey: true });
    await waitFor(() => expect(within(screen.getByRole("tablist", { name: "Monitoring tabs" })).getAllByRole("tab")).toHaveLength(2));
    expect(await screen.findByRole("heading", { level: 1, name: "Errors" })).toBeTruthy();
    await user.click(within(screen.getByRole("tablist", { name: "Monitoring tabs" })).getAllByRole("tab")[0]);
    await user.click(within(await screen.findByRole("list", { name: "Ready-made views" })).getByRole("button", { name: "Copy to edit Node health" }));
    expect(await screen.findByText('Copied "Node health". Changes go to your copy.')).toBeTruthy();
    expect(screen.getByRole("button", { name: "Save dashboard" })).toBeTruthy();
    expect(api.requests.find((r) => r.url === "/api/monitoring/dashboards/copy")?.body).toEqual({ from_id: "ready:p1:nodes", owner_kind: "project", owner_id: "p1" });
  });

  it("a Loki-only project lists the Logs overview with Copy to edit", async () => {
    const loki = source("s2", "Logs", { type: "loki" });
    const DEV = { kind: "project" as const, id: "p1", name: "Dev" };
    installFakeMonitoringApi({
      sources: [loki],
      projects: [project("p1", "Dev", [link(loki)])],
      dashboards: { "ready:p1:logs": seedDashboard("ready:p1:logs", DEV, spec("Logs overview", []), true) },
      readyMade: { p1: [{
        key: "logs", id: "ready:p1:logs", title: "Logs overview", description: "Log volume and the noisiest streams.",
        missing: [], notes: [], checked: true, check_message: null,
      }] },
    }, fallback);
    open("p1");
    const ready = await screen.findByRole("list", { name: "Ready-made views" });
    expect(within(ready).getByText("Logs overview")).toBeTruthy();
    expect(within(ready).getByRole("button", { name: "Copy to edit Logs overview" })).toBeTruthy();
    expect(screen.queryByText(/Link a Prometheus-compatible or Loki source/)).toBeNull();
  });

  it("a project with two Prometheus sources says which one a view reads", async () => {
    const operator = source("s1", "Operator Prometheus");
    const server = source("s2", "Prometheus server");
    const loki = source("s3", "Logs", { type: "loki" });
    const view = (key: "cluster" | "logs", title: string, sourceName: string | null) => ({
      key, id: `ready:p1:${key}`, title, description: `${title} things.`,
      missing: [], notes: [], checked: true, check_message: null, source_name: sourceName,
    });
    const views = [view("cluster", "Cluster health", "Prometheus server"), view("logs", "Logs overview", null)];
    installFakeMonitoringApi({
      sources: [operator, server, loki],
      projects: [project("p1", "Dev", [link(operator), link(server), link(loki)]), project("p2", "Solo", [link(server)])],
      readyMade: { p1: views, p2: [view("cluster", "Cluster health", "Prometheus server")] },
    }, fallback);
    open("p1");
    const ready = await screen.findByRole("list", { name: "Ready-made views" });
    const [cluster, logs] = within(ready).getAllByRole("listitem");
    expect(within(cluster).getByText("Reads Prometheus server.")).toBeTruthy();
    // The line sits right under the description.
    expect(within(cluster).getByText("Cluster health things.").nextElementSibling?.textContent).toBe("Reads Prometheus server.");
    expect(within(logs).queryByText(/^Reads /)).toBeNull();
    cleanup();

    // One Prometheus: nothing to tell apart, so nothing is said.
    open("p2");
    const solo = await screen.findByRole("list", { name: "Ready-made views" });
    expect(within(solo).getByText("Cluster health")).toBeTruthy();
    expect(within(solo).queryByText(/^Reads /)).toBeNull();
  });

  it("the Logs overview card names its Loki", async () => {
    const server = source("s2", "Prometheus server");
    const loki = source("s3", "Cluster logs", { type: "loki" });
    const view = (key: "cluster" | "logs", title: string, sourceName: string | null) => ({
      key, id: `ready:p1:${key}`, title, description: `${title} things.`,
      missing: [], notes: [], checked: true, check_message: null, source_name: sourceName,
    });
    installFakeMonitoringApi({
      sources: [server, loki],
      projects: [project("p1", "Dev", [link(server), link(loki)]), project("p2", "Logs only", [link(loki)])],
      readyMade: {
        p1: [view("cluster", "Cluster health", "Prometheus server"), view("logs", "Logs overview", "Cluster logs")],
        p2: [{ ...view("logs", "Logs overview", "Cluster logs"), id: "ready:p2:logs" }],
      },
    }, fallback);
    open("p1");
    const ready = await screen.findByRole("list", { name: "Ready-made views" });
    const [cluster, logs] = within(ready).getAllByRole("listitem");
    // A Prometheus and a Loki: two sources, so every card says which one it reads.
    expect(within(cluster).getByText("Reads Prometheus server.")).toBeTruthy();
    expect(within(logs).getByText("Logs overview things.").nextElementSibling?.textContent).toBe("Reads Cluster logs.");
    cleanup();

    // One source: nothing to tell apart.
    open("p2");
    const solo = await screen.findByRole("list", { name: "Ready-made views" });
    expect(within(solo).getByText("Logs overview")).toBeTruthy();
    expect(within(solo).queryByText(/^Reads /)).toBeNull();
  });

  it("a view that can't be checked because of another Prometheus names that source", async () => {
    const locked = source("s1", "Locked");
    const prom = source("s2", "Prom");
    const reason = "Can't read Locked now, so this view can't tell whether its metrics are there. "
      + "OmniKrux can't read this source's saved credentials: its encryption key changed. Enter the credentials and header values again.";
    installFakeMonitoringApi({
      sources: [locked, prom],
      projects: [project("p1", "Dev", [link(locked), link(prom)])],
      readyMade: { p1: [{
        key: "cluster", id: "ready:p1:cluster", title: "Cluster health", description: "Nodes and pods.",
        missing: [], notes: [], checked: false, check_message: reason, source_name: "Prom",
      }] },
    }, fallback);
    open("p1");
    const ready = await screen.findByRole("list", { name: "Ready-made views" });
    const [cluster] = within(ready).getAllByRole("listitem");
    // The view reads Prom; the reason it can't be checked is Locked's, and says so.
    expect(within(cluster).getByText("Reads Prom.")).toBeTruthy();
    expect(within(cluster).getByText(reason)).toBeTruthy();
    expect(within(cluster).getByText(/^Can't read Locked now/).textContent).toContain("Locked");
  });

  it("linking a Loki source says it adds Logs overview", async () => {
    const user = userEvent.setup();
    const loki = source("s2", "Logs", { type: "loki" });
    installFakeMonitoringApi({ sources: [loki], projects: [project("p1", "Dev")] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Use an existing source" }));
    expect(screen.queryByText(/^Linking it/)).toBeNull();
    await user.selectOptions(screen.getByLabelText("Source"), "s2");
    expect(screen.getByText("Linking it adds the ready-made view Logs overview.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Link source" }));
    expect(await screen.findByRole("button", { name: "Unlink Logs" })).toBeTruthy();
  });

  it("a source added by hand says which ready-made view it adds, none when it has them already", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({ projects: [project("p1", "Dev")] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Add a source by hand" }));
    await user.type(screen.getByLabelText("Address"), "http://loki.example:3100");
    await user.selectOptions(screen.getByLabelText("Type"), "loki");
    await user.click(screen.getByRole("button", { name: "Save source" }));
    const status = await screen.findByText(/^Linked .+\. It adds the ready-made view Logs overview\.$/);
    expect(status.getAttribute("role")).toBe("status");
    // A second Loki adds nothing: the note has no second sentence.
    await user.click(await screen.findByRole("button", { name: "Add a source by hand" }));
    await user.type(screen.getByLabelText("Address"), "http://loki2.example:3100");
    await user.type(screen.getByLabelText("Name"), "Second logs");
    await user.selectOptions(screen.getByLabelText("Type"), "loki");
    await user.click(screen.getByRole("button", { name: "Save source" }));
    await waitFor(() => expect(status.textContent).toBe("Linked Second logs."));
  });

  it("the linked note belongs to its project and its source", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({ projects: [project("p1", "Dev"), project("p2", "Stage")] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Add a source by hand" }));
    await user.type(screen.getByLabelText("Address"), "http://loki.example:3100");
    await user.selectOptions(screen.getByLabelText("Type"), "loki");
    await user.click(screen.getByRole("button", { name: "Save source" }));
    const status = await screen.findByText(/^Linked .+\. It adds/);
    await user.click(await screen.findByRole("button", { name: /^Unlink/ }));
    await waitFor(() => expect(status.textContent).toBe(""));
  });

  it("the linked note does not follow the tab to another project", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({ projects: [project("p1", "Dev"), project("p2", "Stage")] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Add a source by hand" }));
    await user.type(screen.getByLabelText("Address"), "http://loki.example:3100");
    await user.selectOptions(screen.getByLabelText("Type"), "loki");
    await user.click(screen.getByRole("button", { name: "Save source" }));
    await screen.findByText(/^Linked .+\. It adds/);
    await user.click(await screen.findByRole("treeitem", { name: "Stage" }));
    await screen.findByRole("heading", { name: "Stage" });
    expect(screen.queryByText(/^Linked /)).toBeNull();
  });

  it("New dashboard on the project page goes to the project", async () => {
    const api = installFakeMonitoringApi({ projects: [project("p1", "Dev"), project("p2", "Stage")] }, fallback);
    open("p1");
    fireEvent.click(await screen.findByRole("button", { name: "New dashboard for Dev" }));
    const dialog = await screen.findByRole("dialog", { name: "New dashboard" });
    expect((within(dialog).getByLabelText("Goes to") as HTMLSelectElement).value).toBe("project:p1");
    fireEvent.click(within(dialog).getByRole("button", { name: "Create dashboard" }));
    expect(await screen.findByRole("heading", { level: 1, name: "New dashboard" })).toBeTruthy();
    expect(Object.values(api.state.dashboards).map((d) => d.out.owner_id)).toEqual(["p1"]);
  });
});

describe("Project delete review", () => {
  const withEverything = (fb: (url: string) => Promise<Response> = fallback) => {
    const own = source("s1", "Own", { created_by_project_id: "p1" });
    const shared = source("s2", "Shared", { created_by_project_id: "p1" });
    const plain = source("s3", "Plain");
    return installFakeMonitoringApi({
      sources: [own, shared, plain],
      projects: [
        project("p1", "Dev", [link(own), link(shared), link(plain)], { group_ids: ["g1"] }),
        project("p2", "Stage", [link(shared)]),
      ],
      groups: [group("g1", "Prod", ["p1", "p2"])],
    }, fb);
  };

  it("project delete review lists only what applies and opens on Cancel", async () => {
    const user = userEvent.setup();
    withEverything();
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByRole("heading", { name: "Delete project Dev?" })).toBeTruthy();
    expect(within(dialog).getByText("Sources it created that go with it: Own.")).toBeTruthy();
    expect(within(dialog).getByText("Sources it created that other projects still use stay: Shared (used by Stage).")).toBeTruthy();
    expect(within(dialog).getByText("Other sources stay as they are and are only unlinked: Plain.")).toBeTruthy();
    expect(within(dialog).getByText("It leaves these groups; the groups stay: Prod.")).toBeTruthy();
    expect(within(dialog).queryByText("Only the project itself is removed.")).toBeNull();
    expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Cancel" }));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Delete project…" }));
  });

  it("a project that made no source says its sources stay, not other sources", async () => {
    const user = userEvent.setup();
    const plain = source("s3", "Plain");
    installFakeMonitoringApi({ sources: [plain], projects: [project("p1", "Dev", [link(plain)])] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("These sources stay as they are and are only unlinked: Plain.")).toBeTruthy();
    expect(within(dialog).queryByText(/Other sources/)).toBeNull();
  });

  const clusterRule = (): RuleOut => {
    const target: TargetOut = {
      id: "t1", project_id: "p1", project_name: "Dev", engine: "tool", tool: "prometheus_rule", where: "kind-dev", engine_note: null,
      state: "waiting", state_since: T, last_eval_at: null, message: null, eval_expr: "", rule_text: "", tool_state: "in_sync",
      tool_message: null, leaving: false, instances: [],
    };
    return {
      id: "r1", name: "Slow checkout", scope: { kind: "project", id: "p1", name: "Dev" }, source_type: "prometheus", source_id: null, expr: "up",
      condition: { of: "each", op: "above", threshold: 5, for: "5m", every: "1m" }, severity: "warning", message: "", contact_points: [],
      engine: "tool", channel: null, paused: false, origin: "page", panel: null, state: "waiting", firing_since: null, targets: [target],
      removing: false, version: 1, created_at: T, updated_at: T,
    };
  };

  it("project delete lists its alert rules", async () => {
    const user = userEvent.setup();
    const api = withEverything();
    api.state.ownerRules.p1 = { alert_rules: [{ id: "r1", name: "Slow checkout" }, { id: "r2", name: "Disk full" }] };
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Alert rules that go with it: Slow checkout, Disk full.")).toBeTruthy();
    expect(within(dialog).queryByText(/Remove its rules/)).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Delete project" }).getAttribute("aria-disabled")).toBeNull();
  });

  it("project delete tells two rules of the same name apart", async () => {
    const user = userEvent.setup();
    const api = withEverything();
    // The server adds these to rules whose names repeat (the fake's own type only knows id and name).
    const twins = [
      { id: "r1", name: "Targets down", dashboard: "Live check", created_at: "2026-12-02T10:00:00Z" },
      { id: "r2", name: "Targets down", dashboard: null, created_at: "2026-12-02T11:00:00Z" },
    ];
    api.state.ownerRules.p1 = { alert_rules: twins };
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    const line = within(dialog).getByText(/^Alert rules that go with it:/).textContent ?? "";
    expect(line).toMatch(/Targets down \(on Live check, added [^)]+\), Targets down \(added [^)]+\)\.$/);
  });

  it("project delete lists its silences", async () => {
    const user = userEvent.setup();
    const api = withEverything();
    const silence = (id: string, matchers: string) => ({
      id, where: { kind: "omnikrux" as const, source_id: null, source_name: null }, matchers, starts_at: T, ends_at: "2999-01-01T00:00:00Z",
      comment: "Deploy", created_by: "ali", state: "active" as const, affects: 0,
    });
    api.state.silences = [silence("x1", 'alertname="Slow",project="Dev"'), silence("x2", 'project="Stage"')];
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText('Its silences go too: alertname="Slow",project="Dev".')).toBeTruthy();
    expect(document.activeElement).not.toBe(document.body);
  });

  it("project delete waits for cluster rules", async () => {
    const user = userEvent.setup();
    const api = withEverything(async (url: string) => json(url === "/api/clusters" ? [{ id: "c1", name: "kind-dev", provider: "kind", state: "ready" }] : []));
    api.state.projects[0] = { ...api.state.projects[0], kind: "kubernetes", cluster_id: "c1", cluster_name: "kind-dev" };
    api.state.rules = [clusterRule()];
    api.state.ownerRules.p1 = { alert_rules: [{ id: "r1", name: "Slow checkout" }], cluster_rules: [{ id: "r1", name: "Slow checkout" }] };
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(await within(dialog).findByText("Remove its rules that run in kind-dev first: Slow checkout. Each opens its own review.")).toBeTruthy();
    const del = within(dialog).getByRole("button", { name: "Delete project" });
    expect(del.getAttribute("aria-disabled")).toBe("true");
    await user.click(del);
    await user.keyboard("{Control>}{Enter}{/Control}");
    expect(api.requests.some((r) => r.method === "DELETE" && r.url.startsWith("/api/monitoring/projects/"))).toBe(false);
    expect(within(dialog).getByRole("button", { name: "Review Slow checkout" })).toBeTruthy();
  });

  const PLAN: Plan = {
    plan_id: "plan-1", action: "delete", target: { cluster_id: "c1", kind_key: "prometheusrules.monitoring.coreos.com", namespace: "monitoring", name: "omnikrux-slow" },
    kind: "PrometheusRule", cluster: { id: "c1", name: "kind-dev", provider: "kind", environment: "development" },
    title: "Remove PrometheusRule omnikrux-slow", summary: ["Remove PrometheusRule monitoring/omnikrux-slow."], warnings: [], blocked: [],
    diff: null, confirm_text: null, apply_label: "Remove", expires_at: "2026-11-23T10:05:00Z",
  };
  const removal = (id: string, rule: string): AlertChangeOut => ({ target_id: `t-${id}`, rule_id: id, rule_name: rule, project_id: "p1", project_name: "Dev", kind: "review", message: null });

  /** A Kubernetes project with the given cluster rules; applying a removal takes that rule out of the review. */
  function withClusterRules(rules: { id: string; name: string }[]) {
    let api: ReturnType<typeof installFakeMonitoringApi>;
    let applied = 0;
    const fb = async (url: string, init?: RequestInit) => {
      const method = (init?.method ?? "GET").toUpperCase();
      if (url === "/api/clusters") return json([{ id: "c1", name: "kind-dev", provider: "kind", state: "ready" }]);
      if (method === "POST" && url.endsWith("/apply")) {
        applied += 1;
        api.state.ownerRules.p1 = { cluster_rules: rules.slice(applied) };
        return json({ outcome: "succeeded", message: "Removed.", job_id: null, audit_id: 1 });
      }
      if (method === "DELETE" && url.startsWith("/api/actions/")) return new Response(null, { status: 204 });
      return json([]);
    };
    api = withEverything(fb);
    api.state.projects[0] = { ...api.state.projects[0], kind: "kubernetes", cluster_id: "c1", cluster_name: "kind-dev" };
    api.state.rules = rules.map((r) => ({ ...clusterRule(), id: r.id, name: r.name, targets: [{ ...clusterRule().targets[0], id: `t-${r.id}` }] }));
    api.state.ownerRules.p1 = { cluster_rules: rules };
    api.state.ruleDeleteChanges = rules.map((r) => removal(r.id, r.name));
    api.state.syncAnswers = Object.fromEntries(rules.map((r) => [`t-${r.id}`, { kind: "review", plan: { ...PLAN, plan_id: `plan-${r.id}` } }]));
    return api;
  }

  it("Review removes the project's own rule, opens its removal, and unblocks the delete", async () => {
    const user = userEvent.setup();
    const api = withClusterRules([{ id: "r1", name: "Slow checkout" }]);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(await within(dialog).findByRole("button", { name: "Review Slow checkout" }));
    const review = await screen.findByRole("dialog", { name: /Remove PrometheusRule omnikrux-slow/ });
    await user.click(within(review).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete project" }).getAttribute("aria-disabled")).toBeNull());
    expect(api.requests.some((r) => r.method === "DELETE" && r.url.startsWith("/api/monitoring/alerts/rules/r1"))).toBe(true);
    expect(within(screen.getByRole("alertdialog")).queryByText(/Remove its rules/)).toBeNull();
    // The keyboard is on Cancel once unblocked, never on the body.
    await waitFor(() => expect(document.activeElement).toBe(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Cancel" })));
  });

  it("when a rule's Review goes, the keyboard moves to the next rule's button", async () => {
    const user = userEvent.setup();
    withClusterRules([{ id: "r1", name: "Slow checkout" }, { id: "r2", name: "Disk full" }]);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(await within(dialog).findByRole("button", { name: "Review Slow checkout" }));
    const review = await screen.findByRole("dialog", { name: /Remove PrometheusRule/ });
    await user.click(within(review).getByRole("button", { name: "Remove" }));
    await waitFor(() => expect(within(dialog).queryByRole("button", { name: "Review Slow checkout" })).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(within(dialog).getByRole("button", { name: "Review Disk full" })));
    expect(document.activeElement).not.toBe(document.body);
  });

  it("a review that can't be read again says so in the dialog", async () => {
    const user = userEvent.setup();
    withClusterRules([{ id: "r1", name: "Slow checkout" }]);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    await user.click(await within(dialog).findByRole("button", { name: "Review Slow checkout" }));
    const review = await screen.findByRole("dialog", { name: /Remove PrometheusRule/ });
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) =>
      String(url).includes("/delete-review") && String(url).includes("/projects/") ? Promise.resolve(new Response("{}", { status: 500 })) : real(url, init));
    await user.click(within(review).getByRole("button", { name: "Remove" }));
    const alert = await within(screen.getByRole("alertdialog")).findByText(/Something changed since the review\. Review it again\./);
    expect(alert.getAttribute("role")).toBe("alert");
  });

  it("a group's rule is opened on the Alerts page, not removed from the project", async () => {
    const user = userEvent.setup();
    const api = withClusterRules([{ id: "r1", name: "Slow checkout" }]);
    api.state.rules[0] = { ...api.state.rules[0], scope: { kind: "group", id: "g1", name: "Prod" } };
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(await within(dialog).findByText("A group's rule can't be removed from a project. Open it to remove it there, or take this project out of the group.")).toBeTruthy();
    await user.click(within(dialog).getByRole("button", { name: "Open rule Slow checkout" }));
    expect(await screen.findByRole("button", { name: "New alert rule" })).toBeTruthy();
    expect(api.requests.some((r) => r.method === "DELETE" && r.url.includes("/rules/"))).toBe(false);
  });

  it("an answer without rule lists reads as none", async () => {
    const user = userEvent.setup();
    withEverything();
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).queryByText(/Alert rules that go with it/)).toBeNull();
    expect(within(dialog).getByRole("button", { name: "Delete project" }).getAttribute("aria-disabled")).toBeNull();
  });

  it("a link with no filter because the cluster label is unknown warns on the project page", async () => {
    const prom = source("s1", "Prometheus main");
    installFakeMonitoringApi({
      sources: [prom], projects: [project("p1", "Dev", [link(prom)], { kind: "kubernetes", cluster_id: "c1" })],
    }, fallback);
    open("p1");
    expect(await screen.findByText(
      "Prometheus main may include data from other clusters: OmniKrux couldn't tell which label separates them. Add a filter so alerts and charts stay on this project.",
    )).toBeTruthy();
  });

  it("an Alertmanager link carries no cluster warning", async () => {
    const am = source("s1", "Alertmanager main", { type: "alertmanager" });
    installFakeMonitoringApi({
      sources: [am], projects: [project("p1", "Dev", [link(am)], { kind: "kubernetes", cluster_id: "c1" })],
    }, fallback);
    open("p1");
    await screen.findByText("Alertmanager main");
    expect(screen.queryByText(/may include data from other clusters/)).toBeNull();
  });

  it("a link with a filter, or on a project that isn't Kubernetes, carries no such warning", async () => {
    const prom = source("s1", "Prometheus main");
    installFakeMonitoringApi({
      sources: [prom],
      projects: [project("p1", "Dev", [link(prom, 'cluster="a"')], { kind: "kubernetes", cluster_id: "c1" }), project("p2", "Mine", [link(prom)])],
    }, fallback);
    open("p1");
    await screen.findByText("Prometheus main");
    expect(screen.queryByText(/may include data from other clusters/)).toBeNull();
  });

  it("project delete review lists dashboards", async () => {
    const user = userEvent.setup();
    const DEV = { kind: "project" as const, id: "p1", name: "Dev" };
    const api = installFakeMonitoringApi({
      projects: [project("p1", "Dev"), project("p2", "Stage")],
      dashboards: { a1: seedDashboard("a1", DEV, spec("API latency", [])), a2: seedDashboard("a2", DEV, spec("Errors", [])) },
    }, fallback);
    const d2 = api.state.dashboards.a2;
    d2.versions.push({ ...d2.versions[0], out: { ...d2.versions[0].out, version: 2 } });
    d2.out.version = 2;
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    const lines = [...dialog.querySelectorAll("p")].map((p) => p.textContent);
    // First, before what happens to its sources.
    expect(lines[0]).toBe("Dashboards that go with it: API latency (1 version), Errors (2 versions).");
    expect(lines).not.toContain("Only the project itself is removed.");
  });

  it("says plainly when only the project goes", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({ projects: [project("p1", "Dev"), project("p2", "Stage")] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Only the project itself is removed.")).toBeTruthy();
    expect(within(dialog).queryByText(/go with it/)).toBeNull();
  });

  it("deleting a project returns the tab to Home", async () => {
    const user = userEvent.setup();
    const api = withEverything();
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Delete project" }));
    expect(await screen.findByRole("heading", { name: "Monitoring" })).toBeTruthy();
    expect(api.state.projects.map((p) => p.id)).toEqual(["p2"]);
    expect(api.state.groups).toHaveLength(1);
    expect(api.state.sources.map((x) => x.id).sort()).toEqual(["s2", "s3"]);
    expect(document.activeElement).not.toBe(document.body);
  });

  it("deleting a project from its own tab leaves one Home tab", async () => {
    const user = userEvent.setup();
    const api = withEverything();
    const { current } = renderMonitoringApp({ tabs: tabsWith({ page: "project", id: "p1" }, { page: "project", id: "p2" }, { page: "home" }) });
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Delete project" }));
    // The project's tab closes; the Home tab open already becomes the active one.
    await waitFor(() => expect(current().tabs.map((t) => t.view.page)).toEqual(["project", "home"]));
    expect(current().active).toBe("start2");
    expect(api.state.projects.map((p) => p.id)).toEqual(["p2"]);
    expect(await screen.findByRole("heading", { name: "Monitoring" })).toBeTruthy();
    await waitFor(() => expect(document.activeElement).not.toBe(document.body));
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("Ctrl+Enter confirms", async () => {
    const user = userEvent.setup();
    const api = withEverything();
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    await screen.findByRole("alertdialog");
    await user.keyboard("{Control>}{Enter}{/Control}");
    await waitFor(() => expect(api.state.projects).toHaveLength(1));
  });

  it("keeps the stale words when the review cannot be reloaded", async () => {
    const user = userEvent.setup();
    withEverything();
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : String(input);
      if (init?.method === "DELETE" && url.includes("/projects/p1")) {
        return new Response(JSON.stringify({ detail: "That changed since you looked. Review it again." }), { status: 409, headers: { "content-type": "application/json" } });
      }
      if (url.endsWith("/projects/p1/delete-review")) throw new TypeError("down");
      return real(input, init);
    }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete project" }));
    const alert = await within(screen.getByRole("alertdialog")).findByRole("alert");
    expect(alert.textContent).toContain("Something changed since the review. Review it again.");
    expect(alert.textContent).toContain("Can't reach the console's server.");
  });

  it("a stale review says so and reloads", async () => {
    const user = userEvent.setup();
    const api = withEverything();
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    // Something changes under the review: its token no longer matches.
    const real = globalThis.fetch;
    let stale = true;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = typeof input === "string" ? input : String(input);
      if (stale && init?.method === "DELETE" && url.includes("/projects/p1")) {
        stale = false;
        return new Response(JSON.stringify({ detail: "That changed since you looked. Review it again." }), { status: 409, headers: { "content-type": "application/json" } });
      }
      return real(input, init);
    }));
    fireEvent.click(within(dialog).getByRole("button", { name: "Delete project" }));
    expect(await screen.findByText("Something changed since the review. Review it again.")).toBeTruthy();
    await waitFor(() => expect(document.activeElement).toBe(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete project" })));
    expect(api.state.projects).toHaveLength(2);
    // Confirming the reloaded review works.
    await user.click(within(screen.getByRole("alertdialog")).getByRole("button", { name: "Delete project" }));
    await waitFor(() => expect(api.state.projects).toHaveLength(1));
  });
});

describe("Check data stays current", () => {
  it("an old count goes away when the filter is edited or saved", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    installFakeMonitoringApi({
      sources: [prom], projects: [project("p1", "Dev", [link(prom)])],
      fields: { s1: { metrics: [{ name: "up", type: null, help: null, unit: null }], labels: ["a"], truncated: false } },
    }, fallback);
    open("p1");
    const check = await screen.findByRole("button", { name: "Check data for Prom" });
    await user.click(check);
    expect(await screen.findByText("1 metric and 1 label visible to this project")).toBeTruthy();
    const field = screen.getByRole("textbox", { name: "Filter for Prom" });
    await user.type(field, 'job="a"');
    expect(screen.queryByText("1 metric and 1 label visible to this project")).toBeNull();

    // A count asked for before the save belongs to the old filter: it is never shown under the new one.
    await user.click(check);
    expect(await screen.findByText("1 metric and 1 label visible to this project")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: /^Save filter/ }));
    expect(await screen.findByText("Filter saved.")).toBeTruthy();
    expect(screen.queryByText("1 metric and 1 label visible to this project")).toBeNull();
  });
});

/** Records every Escape that gets past the page to the document, where the shell's keys live. */
function escapesToDocument() {
  const seen: string[] = [];
  const listen = (e: KeyboardEvent) => { if (e.key === "Escape") seen.push(e.key); };
  document.addEventListener("keydown", listen);
  return { seen, stop: () => document.removeEventListener("keydown", listen) };
}

describe("Esc closes the add panels", () => {
  it("Esc closes Use an existing source and returns the keyboard to its button", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    installFakeMonitoringApi({ sources: [prom], projects: [project("p1", "Dev")] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Use an existing source" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Source")));
    const doc = escapesToDocument();
    await user.keyboard("{Escape}");
    doc.stop();
    expect(screen.queryByLabelText("Source")).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Use an existing source" })));
    expect(doc.seen).toEqual([]);
  });

  it("Esc closes Add a source by hand and returns the keyboard to its button", async () => {
    const user = userEvent.setup();
    const api = installFakeMonitoringApi({ projects: [project("p1", "Dev")] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Add a source by hand" }));
    await user.type(screen.getByLabelText("Address"), "http://prom.example:9090");
    const doc = escapesToDocument();
    await user.keyboard("{Escape}");
    doc.stop();
    expect(screen.queryByLabelText("Address")).toBeNull();
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Add a source by hand" })));
    expect(doc.seen).toEqual([]);
    expect(api.state.sources).toHaveLength(0);
  });
});

describe("An empty filter", () => {
  it("says there is no filter rather than showing an example value", async () => {
    const prom = source("s1", "Prom");
    installFakeMonitoringApi({ sources: [prom], projects: [project("p1", "Dev", [link(prom)])] }, fallback);
    open("p1");
    const field = await screen.findByRole("textbox", { name: "Filter for Prom" });
    expect(field.getAttribute("placeholder")).toBe('No filter · label="value", …');
  });
});

describe("Project page and the cluster's monitoring tools", () => {
  const withCluster = async (url: string) => json(url === "/api/clusters" ? [{ id: "c1", name: "kind-dev", provider: "kind", state: "ready" }] : []);
  const kube = (id: string, name: string) => project(id, name, [], { kind: "kubernetes", cluster_id: "c1", cluster_name: "kind-dev", cluster_provider: "kind" });
  const tools = (section: HTMLElement) => within(section);
  const toolsSection = async () => (await screen.findByRole("heading", { name: "Monitoring tools" })).closest("section") as HTMLElement;

  it("the project page shows its cluster's tools", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({ projects: [kube("p1", "Dev")], install: { tools: TOOLS, status: { c1: status({ cluster_name: "kind-dev" }) } } }, withCluster);
    const { current } = open("p1");
    let section = await toolsSection();
    expect(await tools(section).findByText("OmniKrux hasn't installed anything in kind-dev.")).toBeTruthy();
    await user.click(tools(section).getByRole("button", { name: "Open Monitoring tools" }));
    await waitFor(() => expect(current().tabs[0].view).toEqual({ page: "tools", clusterId: "c1" }));
    cleanup();

    installFakeMonitoringApi({
      projects: [kube("p1", "Dev")],
      install: { tools: TOOLS, status: { c1: status({ cluster_name: "kind-dev", install: record(), releases: [release()] }) } },
    }, withCluster);
    const again = open("p1");
    section = await toolsSection();
    expect(await tools(section).findByText("Installed by OmniKrux in monitoring · Running")).toBeTruthy();
    await user.click(tools(section).getByRole("button", { name: "Open Monitoring tools" }));
    await waitFor(() => expect(again.current().tabs[0].view).toEqual({ page: "tools", clusterId: "c1" }));
    cleanup();

    // A release that isn't up says so; a read that fails says so and shows nothing old.
    installFakeMonitoringApi({
      projects: [kube("p1", "Dev")],
      install: { tools: TOOLS, status: { c1: status({ cluster_name: "kind-dev", install: record(), releases: [release({ status: "failed" })] }) } },
    }, withCluster);
    open("p1");
    expect(await tools(await toolsSection()).findByText("Installed by OmniKrux in monitoring · Not healthy")).toBeTruthy();
    cleanup();
    installFakeMonitoringApi({ projects: [kube("p1", "Dev")] }, withCluster);
    open("p1");
    section = await toolsSection();
    expect(await tools(section).findByText(/^Couldn't read the monitoring tools: /)).toBeTruthy();
    expect(tools(section).queryByText(/Installed by OmniKrux/)).toBeNull();
    cleanup();

    // A Docker host's section holds the file generator, not the cluster's tools.
    installFakeMonitoringApi({ projects: [project("p2", "Box", [], { kind: "docker" })] }, withCluster);
    open("p2");
    await screen.findByRole("heading", { name: "Sources" });
    expect(screen.getByRole("heading", { name: "Install the tools on the Docker host" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Open Monitoring tools" })).toBeNull();
    cleanup();

    // Something of your own: no such section.
    installFakeMonitoringApi({ projects: [project("p3", "Own", [], { kind: "custom" })] }, withCluster);
    open("p3");
    await screen.findByRole("heading", { name: "Sources" });
    expect(screen.queryByRole("heading", { name: "Monitoring tools" })).toBeNull();
  });

  it("an install running in the cluster is read again until it ends", async () => {
    const api = installFakeMonitoringApi({
      projects: [kube("p1", "Dev")],
      install: { tools: TOOLS, status: { c1: status({ cluster_name: "kind-dev", install: record({ state: "installing", job_id: "j1" }) }) } },
    }, withCluster);
    open("p1");
    const section = await toolsSection();
    expect(await tools(section).findByText("Installed by OmniKrux in monitoring · Installing…")).toBeTruthy();
    api.state.install.status.c1 = status({ cluster_name: "kind-dev", install: record(), releases: [release()] });
    expect(await tools(section).findByText("Installed by OmniKrux in monitoring · Running", {}, { timeout: 5000 })).toBeTruthy();
  }, 10000);

  it("a failed or cancelled change reads in neutral words", async () => {
    installFakeMonitoringApi({
      projects: [kube("p1", "Dev")],
      install: { tools: TOOLS, status: { c1: status({ cluster_name: "kind-dev", install: record({
        state: "cancelled", message: "Uninstall cancelled while uninstall omnikrux-loki. What was already removed stays removed. Uninstall again to finish.",
      }) }) } },
    }, withCluster);
    open("p1");
    expect(await tools(await toolsSection()).findByText("Installed by OmniKrux in monitoring · The last change was cancelled")).toBeTruthy();
    cleanup();
    installFakeMonitoringApi({
      projects: [kube("p1", "Dev")],
      install: { tools: TOOLS, status: { c1: status({ cluster_name: "kind-dev", install: record({ state: "failed" }) }) } },
    }, withCluster);
    open("p1");
    expect(await tools(await toolsSection()).findByText("Installed by OmniKrux in monitoring · The last change failed")).toBeTruthy();
  });

  it("a cluster that can't be reached says what to do once", async () => {
    installFakeMonitoringApi({ projects: [kube("p1", "Dev")] }, withCluster);
    // The install routes don't answer at all (the server is down).
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) =>
      String(url).startsWith("/api/monitoring/install/") ? Promise.reject(new TypeError("Failed to fetch")) : inner(url, init));
    open("p1");
    const line = await tools(await toolsSection()).findByText(/^Couldn't read the monitoring tools: /);
    expect(line.textContent).toBe("Couldn't read the monitoring tools: Can't reach the console's server. Check that it's running, then press Try again.");
  });

  it("project delete says the tools stay", async () => {
    const user = userEvent.setup();
    installFakeMonitoringApi({
      projects: [kube("p1", "Dev")],
      install: { tools: TOOLS, status: { c1: status({ cluster_name: "kind-dev", install: record(), releases: [release()] }) } },
    }, withCluster);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Monitoring tools OmniKrux installed in kind-dev stay. Uninstall them from Monitoring tools.")).toBeTruthy();
    cleanup();

    installFakeMonitoringApi({ projects: [kube("p1", "Dev")], install: { tools: TOOLS, status: { c1: status({ cluster_name: "kind-dev" }) } } }, withCluster);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Delete project…" }));
    expect(within(await screen.findByRole("alertdialog")).queryByText(/stay\. Uninstall them/)).toBeNull();
  });
});

describe("Setup and project links", () => {
  const inCluster = (id: string, name: string, over: Partial<SourceOut> = {}) =>
    source(id, name, { reach: "cluster", url: null, cluster_id: "c1", cluster_name: "Dev", namespace: "monitoring", service: "prometheus-server", port: "80", ...over });

  it("an in-cluster source of the project's own cluster is never called mixed", async () => {
    const mine = inCluster("s1", "Prom");
    const elsewhere = source("s2", "Central");
    installFakeMonitoringApi({
      sources: [mine, elsewhere],
      projects: [project("p1", "Dev", [
        link(mine, "", { source_cluster_id: "c1", filter_origin: "none" }),
        link(elsewhere, "", { source_cluster_id: null, filter_origin: "none" }),
      ], { kind: "kubernetes", cluster_id: "c1" })],
    }, fallback);
    open("p1");
    await screen.findByRole("textbox", { name: "Filter for Prom" });
    expect(screen.getAllByText(/may include data from other clusters/)).toHaveLength(1);
    expect(screen.getByText(/^Central may include data from other clusters/)).toBeTruthy();
  });

  it("a filter that matches nothing is said at the filter", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const api = installFakeMonitoringApi({
      sources: [prom], projects: [project("p1", "Dev", [link(prom)])],
      filterChecks: { s1: { matches: false, message: null } },
    }, fallback);
    open("p1");
    await user.type(await screen.findByRole("textbox", { name: "Filter for Prom" }), 'namespace="nope-ns"');
    // Nothing is asked while the text is still changing, and nothing is said before the answer.
    expect(screen.queryByText(/matches this filter/)).toBeNull();
    const line = await screen.findByText("Nothing in Prom matches this filter. Check the label names and values.", {}, { timeout: 3000 });
    expect(line.getAttribute("role")).toBe("status");
    const asked = api.requests.filter((r) => r.url === "/api/monitoring/sources/s1/filter-check");
    expect(asked).toHaveLength(1);
    expect(asked[0].body).toEqual({ filter: 'namespace="nope-ns"' });
    // Changing the text takes the line away until the new text is answered.
    await user.type(screen.getByRole("textbox", { name: "Filter for Prom" }), "x");
    expect(screen.queryByText(/matches this filter/)).toBeNull();
  });

  it("while the filter matches nothing, Check data shows no green count beside it", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    installFakeMonitoringApi({
      sources: [prom], projects: [project("p1", "Dev", [link(prom)])],
      filterChecks: { s1: { matches: false, message: null } },
      fields: { s1: { metrics: [{ name: "up", type: null, help: null, unit: null }], labels: ["a"], truncated: false } },
    }, fallback);
    open("p1");
    await user.type(await screen.findByRole("textbox", { name: "Filter for Prom" }), 'namespace="nope-ns"');
    await screen.findByText("Nothing in Prom matches this filter. Check the label names and values.", {}, { timeout: 3000 });
    await user.click(screen.getByRole("button", { name: "Check data for Prom" }));
    await waitFor(() => expect(screen.getByRole("button", { name: "Check data for Prom" }).textContent).toBe("Check data"));
    await new Promise((r) => setTimeout(r, 50));
    // One honest answer: the amber line, not a green count of the saved filter beside it.
    expect(screen.getByText("Nothing in Prom matches this filter. Check the label names and values.")).toBeTruthy();
    expect(screen.queryByText("1 metric and 1 label visible to this project")).toBeNull();
    expect(document.activeElement).not.toBe(document.body);
  });

  it("a filter the source can't answer for says nothing new", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    installFakeMonitoringApi({
      sources: [prom], projects: [project("p1", "Dev", [link(prom)])],
      filterChecks: { s1: { matches: null, message: "Can't reach Prom." } },
    }, fallback);
    open("p1");
    await user.type(await screen.findByRole("textbox", { name: "Filter for Prom" }), 'a="b"');
    await new Promise((r) => setTimeout(r, 900));
    expect(screen.queryByText(/matches this filter/)).toBeNull();
  });

  it("Check data with nothing visible is a warning", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const loki = source("s2", "Logs", { type: "loki" });
    installFakeMonitoringApi({
      sources: [prom, loki], projects: [project("p1", "Dev", [link(prom), link(loki)])],
      fields: { s1: { metrics: [], labels: [], truncated: false }, s2: { metrics: [], labels: [], truncated: false } },
    }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Check data for Prom" }));
    expect(await screen.findByText("Nothing in Prom is visible to this project. Check the filter.")).toBeTruthy();
    expect(screen.queryByText(/0 metrics/)).toBeNull();
    await user.click(screen.getByRole("button", { name: "Check data for Logs" }));
    expect(await screen.findByText("Nothing in Logs is visible to this project. Check the filter.")).toBeTruthy();
  });

  it("the source picker doesn't repeat names", async () => {
    const user = userEvent.setup();
    const a = source("s1", "Prom", { url: "http://prom.example:9090" });
    const b = source("s2", "http://other.example:9090", { url: "http://other.example:9090" });
    const mine = inCluster("s3", "Local");
    const far = inCluster("s4", "Far", { cluster_id: "c9", cluster_name: "Other" });
    // Named after its cluster (as setup names it): the cluster isn't said twice.
    const named = inCluster("s5", "Prometheus · Dev");
    installFakeMonitoringApi({
      sources: [a, b, mine, far, named], projects: [project("p1", "Dev", [], { kind: "kubernetes", cluster_id: "c1" })],
    }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Use an existing source" }));
    const picker = await screen.findByRole("combobox", { name: "Source" });
    const options = within(picker).getAllByRole("option").map((o) => o.textContent);
    expect(options).toEqual([
      "Choose a source…", "Prom · http://prom.example:9090", "http://other.example:9090", "Local · Dev · monitoring/prometheus-server",
      "Prometheus · Dev · monitoring/prometheus-server", "Far · Other · monitoring/prometheus-server",
    ]);
    const group = within(picker).getByRole("group", { name: "Other clusters" });
    expect(within(group).getAllByRole("option").map((o) => o.textContent)).toEqual(["Far · Other · monitoring/prometheus-server"]);
  });

  it("Unlink can be undone with the same filter", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const api = installFakeMonitoringApi({
      sources: [prom], projects: [project("p1", "Dev", [link(prom, 'cluster="a"', { filter_origin: "auto" })])],
    }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Unlink Prom" }));
    const note = await screen.findByText(/^Unlinked Prom\./);
    expect(note.getAttribute("role")).toBe("status");
    expect(document.activeElement).not.toBe(document.body);
    await user.click(within(note).getByRole("button", { name: "Undo" }));
    await waitFor(() => expect(api.state.projects[0].links).toHaveLength(1));
    expect(api.state.projects[0].links[0]).toMatchObject({ source_id: "s1", filter: 'cluster="a"', filter_origin: "auto" });
    await screen.findByRole("textbox", { name: "Filter for Prom" });
    expect(screen.queryByText(/^Unlinked Prom/)).toBeNull();
    expect(document.activeElement).not.toBe(document.body);
  });

  it("moving to another project in the same tab starts its page afresh", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const spare = source("s2", "Spare");
    installFakeMonitoringApi({ sources: [prom, spare], projects: [project("p1", "Dev", [link(prom)]), project("p2", "Stage", [link(prom)])] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Use an existing source" }));
    await screen.findByRole("combobox", { name: "Source" });
    await user.type(screen.getByRole("textbox", { name: "Filter for Prom" }), 'job="dev-only"');
    // The sidebar opens the other project in this tab: nothing typed for Dev shows on Stage.
    await user.click(await screen.findByRole("treeitem", { name: "Stage" }));
    expect(await screen.findByRole("heading", { level: 1, name: "Stage" })).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: "Source" })).toBeNull();
    expect((screen.getByRole("textbox", { name: "Filter for Prom" }) as HTMLInputElement).value).toBe("");
    expect(document.activeElement).not.toBe(document.body);
  });

  it("the Unlink note goes with the next action", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const logs = source("s2", "Logs", { type: "loki" });
    installFakeMonitoringApi({ sources: [prom, logs], projects: [project("p1", "Dev", [link(prom), link(logs)])] }, fallback);
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Unlink Prom" }));
    await screen.findByText(/^Unlinked Prom\./);
    await user.click(screen.getByRole("button", { name: "Unlink Logs" }));
    expect(await screen.findByText(/^Unlinked Logs\./)).toBeTruthy();
    expect(screen.queryByText(/^Unlinked Prom\./)).toBeNull();
  });
});

describe("Project page, one cluster banner", () => {
  it("a project with an unreachable cluster says it once", async () => {
    const prom = source("s1", "Prom in dev", { reach: "cluster", url: null, cluster_id: "c1", cluster_name: "dev", namespace: "monitoring", service: "prom", port: "9090" });
    const loki = source("s2", "Loki in dev", { type: "loki", reach: "cluster", url: null, cluster_id: "c1", cluster_name: "dev", namespace: "monitoring", service: "loki", port: "3100" });
    const refused = "Can't reach dev, so it can't be read. Check that the cluster is running. If it's gone for good, an Administrator can remove it in Settings.";
    const bad = () => ({ state: "down" as const, message: refused, version: null, checked_at: new Date().toISOString() });
    const READY = { key: "cluster" as const, id: "ready:p1:cluster", title: "Cluster health", description: "Nodes and pods.", missing: [], notes: [], checked: false, check_message: refused };
    installFakeMonitoringApi({
      sources: [prom, loki],
      projects: [project("p1", "Dev", [link(prom, "", { source_cluster_id: "c1" }), link(loki, "", { source_cluster_id: "c1" })], { kind: "kubernetes", cluster_id: "c1", cluster_name: "dev", cluster_provider: "kind" })],
      health: { s1: bad(), s2: bad() },
      dashboards: { "ready:p1:cluster": seedDashboard("ready:p1:cluster", { kind: "project", id: "p1", name: "Dev" }, spec("Cluster health", []), true) },
      readyMade: { p1: [READY] },
    }, async (url: string) => json(url === "/api/clusters" ? [{ id: "c1", name: "dev", provider: "kind", state: "ready" }] : []));
    open("p1");
    expect(await screen.findByText("dev can't be reached, so this project's data can't be read now. Check that the cluster is running.")).toBeTruthy();
    expect(await screen.findByText("Can't be checked now.")).toBeTruthy();
    expect(screen.queryByText(refused)).toBeNull();
  });

  it("a view whose Loki labels couldn't be read says Can't be checked now under the banner, once", async () => {
    const loki = source("s2", "Loki in dev", { type: "loki", reach: "cluster", url: null, cluster_id: "c1", cluster_name: "dev", namespace: "monitoring", service: "loki", port: "3100" });
    const prom = source("s1", "Prom in dev", { reach: "cluster", url: null, cluster_id: "c1", cluster_name: "dev", namespace: "monitoring", service: "prom", port: "9090" });
    const down = "Can't reach dev, so Loki in dev can't be read. Check that the cluster is running. If it's gone for good, an Administrator can remove it in Settings.";
    const promDown = "Can't reach dev, so Prom in dev can't be read. Check that the cluster is running. If it's gone for good, an Administrator can remove it in Settings.";
    const unread = `OmniKrux couldn't read this Loki's labels (${down}), so its log panels assume namespace and pod labels and may stay empty.`;
    const bad = (message: string) => ({ state: "down" as const, message, version: null, checked_at: new Date().toISOString() });
    const PODS = { key: "pods" as const, id: "ready:p1:pods", title: "Pod health", description: "Pods.", missing: [], notes: [unread], checked: false, check_message: promDown, source_name: "Prom in dev" };
    const LOGS = { key: "logs" as const, id: "ready:p1:logs", title: "Logs overview", description: "Logs.", missing: [], notes: [unread], checked: false, check_message: null, source_name: null };
    installFakeMonitoringApi({
      sources: [prom, loki],
      projects: [project("p1", "Dev", [link(prom, "", { source_cluster_id: "c1" }), link(loki, "", { source_cluster_id: "c1" })], { kind: "kubernetes", cluster_id: "c1", cluster_name: "dev", cluster_provider: "kind" })],
      health: { s1: bad(promDown), s2: bad(down) },
      readyMade: { p1: [PODS, LOGS] },
    }, async (url: string) => json(url === "/api/clusters" ? [{ id: "c1", name: "dev", provider: "kind", state: "ready" }] : []));
    open("p1");
    expect(await screen.findByText("dev can't be reached, so this project's data can't be read now. Check that the cluster is running.")).toBeTruthy();
    await screen.findByRole("button", { name: "Pod health" });
    expect(screen.queryByText(unread)).toBeNull();
    expect(screen.queryByText(promDown)).toBeNull();
    // One line per view, not one per reason.
    expect(screen.getAllByText("Can't be checked now.")).toHaveLength(2);
  });

  it("a failing source of another cluster keeps its own reason", async () => {
    const a = source("s1", "Prom in dev", { reach: "cluster", url: null, cluster_id: "c1", cluster_name: "dev" });
    const b = source("s2", "By address");
    installFakeMonitoringApi({
      sources: [a, b],
      projects: [project("p1", "Dev", [link(a, "", { source_cluster_id: "c1" }), link(b)], { kind: "kubernetes", cluster_id: "c1", cluster_name: "dev", cluster_provider: "kind" })],
      health: {
        s1: { state: "down", message: "x", version: null, checked_at: new Date().toISOString() },
        s2: { state: "down", message: "y", version: null, checked_at: new Date().toISOString() },
      },
    }, fallback);
    open("p1");
    await screen.findByRole("textbox", { name: "Filter for Prom in dev" });
    expect(screen.queryByText(/can't be reached, so this project's data/)).toBeNull();
  });
});

describe("Project page, the cluster banner needs the cluster's own words", () => {
  const inDev = (id: string, name: string) => source(id, name, { reach: "cluster", url: null, cluster_id: "c1", cluster_name: "dev", namespace: "monitoring", service: id, port: "9090" });
  const clusters = async (url: string) => json(url === "/api/clusters" ? [{ id: "c1", name: "dev", provider: "kind", state: "ready" }] : []);
  const READY = { key: "cluster" as const, id: "ready:p1:cluster", title: "Cluster health", description: "Nodes and pods.", missing: [], notes: [], checked: false, check_message: "Prom in dev answered, but not as a Prometheus API (HTTP 404). Check the address and the type." };

  it("a wrong address in the cluster keeps its own reason", async () => {
    const prom = inDev("s1", "Prom in dev");
    const why = READY.check_message;
    installFakeMonitoringApi({
      sources: [prom],
      projects: [project("p1", "Dev", [link(prom, "", { source_cluster_id: "c1" })], { kind: "kubernetes", cluster_id: "c1", cluster_name: "dev", cluster_provider: "kind" })],
      health: { s1: { state: "down", message: why, version: null, checked_at: new Date().toISOString(), answered: true } },
      dashboards: { "ready:p1:cluster": seedDashboard("ready:p1:cluster", { kind: "project", id: "p1", name: "Dev" }, spec("Cluster health", []), true) },
      readyMade: { p1: [READY] },
    }, clusters);
    open("p1");
    expect(await screen.findByText(why)).toBeTruthy();
    expect(screen.queryByText(/can't be reached, so this project's data/)).toBeNull();
    expect(screen.queryByText("Can't be checked now.")).toBeNull();
  });

  it("a link that is up keeps every other link's own reason", async () => {
    const a = inDev("s1", "Prom in dev");
    const b = inDev("s2", "Loki in dev");
    installFakeMonitoringApi({
      sources: [a, b],
      projects: [project("p1", "Dev", [link(a, "", { source_cluster_id: "c1" }), link(b, "", { source_cluster_id: "c1" })], { kind: "kubernetes", cluster_id: "c1", cluster_name: "dev", cluster_provider: "kind" })],
      health: {
        s1: { state: "down", message: "Can't reach dev, so Prom in dev can't be read. Check that the cluster is running. If it's gone for good, an Administrator can remove it in Settings.", version: null, checked_at: new Date().toISOString() },
        s2: { state: "up", message: null, version: null, checked_at: new Date().toISOString() },
      },
    }, clusters);
    open("p1");
    await screen.findByRole("textbox", { name: "Filter for Prom in dev" });
    expect(screen.queryByText(/can't be reached, so this project's data/)).toBeNull();
  });
});

describe("Project page, audit fixes", () => {
  it("text typed while a filter is saved stays in the field", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const api = installFakeMonitoringApi({ sources: [prom], projects: [project("p1", "Dev", [link(prom, 'cluster="a"')])] }, fallback);
    const real = globalThis.fetch;
    let release!: () => void;
    const held = new Promise<void>((r) => { release = r; });
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) => {
      if (init?.method === "PUT") await held;
      return real(url, init);
    });
    open("p1");
    const field = await screen.findByRole("textbox", { name: "Filter for Prom" }) as HTMLInputElement;
    await user.clear(field);
    await user.type(field, 'cluster="b"');
    await user.click(screen.getByRole("button", { name: /^Save filter/ }));
    await user.type(field, ',job="x"');
    release();
    await waitFor(() => expect(api.state.projects[0].links[0].filter).toBe('cluster="b"'));
    await new Promise((r) => setTimeout(r, 30));
    expect(field.value).toBe('cluster="b",job="x"');
    expect(screen.getByRole("button", { name: /^Save filter/ }).getAttribute("aria-disabled")).toBeNull();
  });

  it("unlinking a source that dashboards or rules read asks first, listing them, and still unlinks", async () => {
    const user = userEvent.setup();
    const prom = source("s1", "Prom");
    const api = installFakeMonitoringApi({ sources: [prom], projects: [project("p1", "Dev", [link(prom)])] }, fallback);
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", async (url: string, init?: RequestInit) =>
      url === "/api/monitoring/projects/p1/sources/s1/unlink-review"
        ? json({ dashboards: [{ id: "d1", name: "Node overview", owner: "Dev" }], alert_rules: [{ id: "r1", name: "Disk full", owner: "Dev" }] })
        : real(url, init));
    open("p1");
    await user.click(await screen.findByRole("button", { name: "Unlink Prom" }));
    const dialog = await screen.findByRole("alertdialog");
    expect(within(dialog).getByText("Dashboards: Node overview.")).toBeTruthy();
    expect(within(dialog).getByText("Alert rules: Disk full.")).toBeTruthy();
    expect(api.requests.some((r) => r.method === "DELETE")).toBe(false);
    await user.click(within(dialog).getByRole("button", { name: "Unlink source" }));
    await waitFor(() => expect(api.state.projects[0].links).toHaveLength(0));
  });
});

describe("Project page refetch failures", () => {
  function breakProject(status: number) {
    const real = globalThis.fetch;
    let down = false;
    vi.stubGlobal("fetch", (input: RequestInfo | URL, init?: RequestInit) =>
      down && String(input).endsWith("/api/monitoring/projects/p1")
        ? Promise.resolve(new Response(JSON.stringify({ detail: "gone" }), { status, headers: { "content-type": "application/json" } }))
        : real(input, init));
    return () => { down = true; };
  }

  it("a failed refetch of a loaded project says how old the page is", async () => {
    installFakeMonitoringApi({ projects: [project("p1", "Dev")] }, fallback);
    const fail = breakProject(500);
    const view = open("p1");
    expect(await screen.findByRole("heading", { name: "Dev" })).toBeTruthy();
    fail();
    await view.client.invalidateQueries();
    expect((await screen.findByText(/Couldn't refresh: showing this project as of/)).getAttribute("role")).toBe("status");
    expect(screen.getByRole("button", { name: "Try again" })).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Dev" })).toBeTruthy();
  });

  it("a refetch that answers 404 leaves the page", async () => {
    installFakeMonitoringApi({ projects: [project("p1", "Dev")] }, fallback);
    const fail = breakProject(404);
    const view = open("p1");
    expect(await screen.findByRole("heading", { name: "Dev" })).toBeTruthy();
    fail();
    await view.client.invalidateQueries();
    await waitFor(() => expect(view.current().tabs[0].view.page).toBe("home"));
  });
});
