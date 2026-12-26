import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SignedIn } from "../../api/session";
import { grantsFixture } from "../../test/grants";
import ServersPage from "./ServersPage";
import { NO_SERVERS_YET, ownRow, stateWords } from "./words";
import type { PromServer, PromSource, Server } from "./api";
import type { MonitoringView } from "../shell/tabState";
import type { MonitoringPageProps } from "../MonitoringApp";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
const limits = { silent_minutes: null, disk: null, memory: null, cpu: null, temperature: null };
const own = (over: Partial<Server> = {}): Server => ({
  id: "s1", name: "shop-1", state: "ok", state_since: null, last_at: new Date().toISOString(), paused: false, limits, facts: {},
  latest: { cpu: 20, load: [0.5, 0.4, 0.3], memory: [50, 100], disks: [{ mount: "/", used: 70, total: 100 }] }, created_by: null, created_at: "2026-12-26T00:00:00Z", ...over,
});
const prom = (host: string, over: Partial<PromServer> = {}): PromServer => ({
  host, instance: `${host}:9100`, job: "node", up: true, cpu: 12, memory: 33, disk: 44, load1: 1.5, boot_at: null, failed_services: null, dashboard: null, logs: null, grafana: null, ...over,
});
const source = (name: string, servers: PromServer[], over: Partial<PromSource> = {}): PromSource => ({ source_id: name, name, error: null, total: servers.length, servers, ...over });

function setup(role: "viewer" | "operator", opts: { servers?: Server[]; sources?: PromSource[]; view?: MonitoringView; routes?: Record<string, () => Response> } = {}) {
  const calls: { method: string; url: string; body?: string }[] = [];
  grantsFixture.current = [{ app: "monitoring", role, scope: null }];
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: typeof init?.body === "string" ? init.body : undefined });
    const hit = opts.routes?.[`${method} ${url}`];
    if (hit) return Promise.resolve(hit());
    if (url === "/api/monitoring/servers") return Promise.resolve(json(opts.servers ?? []));
    if (url.startsWith("/api/monitoring/servers/from-sources")) return Promise.resolve(json({ sources: opts.sources ?? [] }));
    if (url.startsWith("/api/monitoring/servers/s1/history")) return Promise.resolve(json({ step: 60, points: [] }));
    if (url === "/api/monitoring/servers/s1") return Promise.resolve(json({ ...(opts.servers?.[0] ?? own()), incidents: {} }));
    return Promise.resolve(json({ detail: { code: "not_found", message: "no" } }, 404));
  });
  const navigate = vi.fn();
  const props = { view: opts.view ?? { page: "servers" }, tabId: "t", nav: { navigate }, openInNewTab: vi.fn() } as unknown as MonitoringPageProps;
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const user = { id: "u1", kind: "user" as const, name: "Gus Hale", email: null, method: "password" as const, actor: "u1" };
  render(<QueryClientProvider client={client}><SignedIn.Provider value={user}><ServersPage {...props} /></SignedIn.Provider></QueryClientProvider>);
  return { calls, navigate };
}

describe("server words", () => {
  it("says what a server is doing", () => {
    expect(stateWords(own())).toBe("Reporting");
    expect(stateWords(own({ state: "waiting" }))).toBe("Waiting for the first report");
    expect(stateWords(own({ paused: true }))).toBe("Paused");
    expect(stateWords(own({ state: "silent", state_since: "2026-12-26T14:02:00Z" }))).toMatch(/^Silent since /);
    expect(ownRow(own()).disk).toBe(70);
    const old = ownRow(own({ state: "silent", state_since: "2026-12-26T14:02:00Z" }));
    expect([old.cpu, old.memory, old.disk, old.load]).toEqual([null, null, null, null]);
  });
});

describe("Servers page", () => {
  it("lists the same machine from both ways as two rows, each with its source and no warning", async () => {
    setup("viewer", { servers: [own()], sources: [source("Prod", [prom("shop-1")]), source("Staging", [])] });
    expect(await screen.findAllByText("shop-1")).toHaveLength(2);
    const list = within(screen.getByRole("list", { name: "Servers" }));
    expect(list.getByText("Reports itself")).toBeTruthy();
    expect(list.getByText("Prod")).toBeTruthy();
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows the others at once when a source does not answer, and says so", async () => {
    setup("viewer", { servers: [own()], sources: [source("Slow", [], { error: "Slow did not answer in 6 seconds." }), source("Prod", [prom("db-1")])] });
    expect(await screen.findByText("Slow did not answer in 6 seconds.")).toBeTruthy();
    expect(screen.getByText("shop-1")).toBeTruthy();
    expect(screen.getByText("db-1")).toBeTruthy();
  });

  it("puts a problem first and says how many more there are than shown", async () => {
    const many = Array.from({ length: 200 }, (_, i) => prom(`h-${String(i).padStart(4, "0")}`));
    const { calls } = setup("viewer", { servers: [], sources: [source("Prod", [prom("zz-down", { up: false }), ...many.slice(0, 199)], { total: 2000 })] });
    expect(await screen.findByText(/showing the first 200 of 2000\. Search to find the rest/)).toBeTruthy();
    expect(screen.getAllByRole("listitem")[0]!.textContent).toContain("zz-down");
    await userEvent.type(screen.getByLabelText("Search servers"), "h-1999");
    await waitFor(() => expect(calls.some((c) => c.url.endsWith("find=h-1999"))).toBe(true));
  });

  it("a viewer on an empty page sees no way to add", async () => {
    setup("viewer");
    expect(await screen.findByText(NO_SERVERS_YET)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Install a small program|Add a server/ })).toBeNull();
  });

  it("an operator on an empty page gets the two ways", async () => {
    const { navigate } = setup("operator");
    await userEvent.click(await screen.findByRole("button", { name: "Install a small program" }));
    expect(navigate).toHaveBeenCalledWith({ page: "servers", add: true }, "push");
    await userEvent.click(screen.getByRole("button", { name: "I already use Prometheus" }));
    expect(navigate).toHaveBeenCalledWith({ page: "sources" }, "push");
  });
});

describe("Add a server and its key", () => {
  it("says before the form that no public address is saved, and does not send", async () => {
    const { calls } = setup("operator", { view: { page: "servers", add: true }, routes: { "GET /api/hub/address": () => json({ address: null, effective: "http://127.0.0.1:8091", needs_https: false }) } });
    await userEvent.click(screen.getByRole("button", { name: "Install a small program" }));
    expect((await screen.findByRole("link", { name: /Save the public address in Settings/ })).getAttribute("href")).toBe("#/settings/address");
    await userEvent.type(screen.getByLabelText("Name of the server"), "shop-1");
    await userEvent.click(screen.getByRole("button", { name: "Add and show the commands" }));
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("shows the key once and then goes to the server, which offers a new key", async () => {
    const created = { ...own({ state: "waiting", latest: {} }), key: "k-secret-1", commands: ["curl one", "run two"] };
    const { navigate, calls } = setup("operator", { view: { page: "servers", add: true }, routes: { "POST /api/monitoring/servers": () => json(created, 201) } });
    await userEvent.click(screen.getByRole("button", { name: "Install a small program" }));
    await userEvent.type(screen.getByLabelText("Name of the server"), "shop-1");
    await userEvent.click(screen.getByRole("button", { name: "Add and show the commands" }));
    expect(await screen.findByText("k-secret-1")).toBeTruthy();
    const posted = JSON.parse(calls.find((c) => c.method === "POST")!.body!);
    expect("limits" in posted).toBe(false); // the server's own defaults apply
    expect(screen.getByText("curl one")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "I have saved it" }));
    expect(navigate).toHaveBeenCalledWith({ page: "servers", server: "s1" }, "replace");
  });

  it("a server whose key was not saved is never a dead end: Make a new key", async () => {
    setup("operator", { servers: [own({ state: "waiting", latest: {} })], view: { page: "servers", server: "s1" }, routes: { "POST /api/monitoring/servers/s1/key": () => json({ ...own(), key: "k-new", commands: ["c1"] }) } });
    expect(await screen.findByText(/No report has arrived yet/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Make a new key" }));
    expect(await screen.findByText("k-new")).toBeTruthy();
  });

  it("a new key waits for a report made with it, not the old one", async () => {
    const old = "2026-12-26T10:00:00Z";
    setup("operator", { servers: [own({ last_at: old })], view: { page: "servers", server: "s1" }, routes: { "POST /api/monitoring/servers/s1/key": () => json({ ...own({ last_at: old }), key: "k-new", commands: ["c1"] }) } });
    await userEvent.click(await screen.findByRole("button", { name: "Make a new key" }));
    expect(await screen.findByText("k-new")).toBeTruthy();
    expect(screen.getByText("Waiting for the first report…")).toBeTruthy();
  });

  it("an empty limit is saved as off, and a word in a field says so and sends nothing", async () => {
    const full = { silent_minutes: 5, disk: 90, memory: 95, cpu: null, temperature: null };
    const { calls } = setup("operator", { servers: [own({ limits: full })], view: { page: "servers", server: "s1" }, routes: { "PUT /api/monitoring/servers/s1": () => json(own()) } });
    await userEvent.click(await screen.findByRole("button", { name: "Limits" }));
    expect(screen.getByText("Leave a field empty to turn that check off.")).toBeTruthy();
    const disk = screen.getByLabelText("Disk full, %");
    await userEvent.clear(disk);
    await userEvent.type(screen.getByLabelText("Memory used, %"), "x");
    await userEvent.click(screen.getByRole("button", { name: "Save limits" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Memory used, % must be a number/);
    expect(calls.some((c) => c.method === "PUT")).toBe(false);
    await userEvent.clear(screen.getByLabelText("Memory used, %"));
    await userEvent.click(screen.getByRole("button", { name: "Save limits" }));
    await waitFor(() => expect(calls.some((c) => c.method === "PUT")).toBe(true));
    const sent = JSON.parse(calls.find((c) => c.method === "PUT")!.body!);
    expect(sent.limits).toMatchObject({ silent_minutes: 5, disk: null, memory: null });
  });

  it("a viewer sees no key button and no delete on a server", async () => {
    setup("viewer", { servers: [own()], view: { page: "servers", server: "s1" } });
    expect(await screen.findByRole("heading", { name: "shop-1" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Make a new key|Delete|Pause/ })).toBeNull();
  });
});
