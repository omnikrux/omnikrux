import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { grantsFixture } from "../test/grants";
import SecopsApp from "./SecopsApp";

const conn = { id: "c1", kind: "github", name: "acme", base_url: null, mode: "all", chosen: [], excluded: [], scan: { id: "s1", connection_id: "c1", state: "done", finished_at: "2026-12-15T06:00:00Z", resume_at: null, repos_total: 1, repos_done: 1, error: null } };
const f = { id: "f1", severity: "high", title: "Container runs as root", repo: { full_name: "acme/api" }, path: "Dockerfile", line: 3, status: "open", first_seen: "2026-12-10T00:00:00Z", fixable: true };
const full = { ...f, why: "Root in the container.", evidence: "CMD node", steps: "", edits: [{ path: "Dockerfile", old: "CMD node", new: "USER app\nCMD node" }], fix: null };
let connections: object[] = [];
let plan: object = { id: "fx1", can_write: true };
let calls: string[] = [];
let scans: object | null = null; // null: something to scan exactly when a connection is there
let found: object = { findings: [f], truncated: false };
beforeEach(() => {
  connections = [conn]; plan = { id: "fx1", can_write: true }; calls = []; scans = null; found = { findings: [f], truncated: false };
  grantsFixture.current = [{ app: "secops", role: "operator", scope: {} }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url.split("?")[0]}`;
    calls.push(key);
    const body: Record<string, unknown> = {
      "GET /api/secops/connections": { connections },
      "GET /api/secops/scans": scans ?? { can_scan: connections.length > 0, live: null },
      "GET /api/secops/repos": { repos: [{ id: "r1", connection_id: "c1", full_name: "acme/api", state: "checked", note: null, score: 72, open: { critical: 0, high: 1, medium: 0, low: 0 } }] },
      "GET /api/secops/findings": found,
      "GET /api/secops/findings/f1": full,
      "POST /api/secops/findings/f1/fixes": plan,
      "POST /api/secops/fixes/fx1/apply": { status: "open" },
    };
    return { ok: true, status: 200, json: async () => body[key] ?? {} } as Response;
  }));
  location.hash = "#/secops/overview";
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const NOTHING = "Connect a Git platform, add a registry, join a cluster or add a cloud account first.";
const show = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><SecopsApp /></QueryClientProvider>);

describe("SecopsApp", () => {
  it("never says no repo is listed when a connection's repo list cannot be read", async () => {
    connections = [{ ...conn, mode: "chosen" }];
    const rest = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => url.includes("/connections/c1/repos")
      ? ({ ok: false, status: 500, json: async () => ({ detail: "boom" }), text: async () => "boom" }) as Response : rest(url, init)));
    location.hash = "#/secops/connections";
    show();
    expect(await screen.findByText(/The repo list could not be read/)).toBeTruthy();
    expect(screen.queryByText(/No repo listed yet/)).toBeNull();
  });
  it("asks to connect a platform when none is connected", async () => {
    connections = [];
    show();
    expect(await screen.findByText(/No code platform connected/)).toBeTruthy();
    expect((screen.getByText("Scan now") as HTMLButtonElement).disabled).toBe(true);
  });
  it("says to add a connection only when the list is there and empty", async () => {
    connections = [];
    show();
    expect(await screen.findByText(NOTHING)).toBeTruthy();
    cleanup();
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: false, status: 500, json: async () => ({}) }) as Response));
    show();
    await screen.findByText("Scan now");
    expect(screen.queryByText(NOTHING)).toBeNull();
  });
  it.each(["only a cluster", "only a registry"])("has Scan now on with %s and nothing to add first", async () => {
    connections = []; scans = { can_scan: true, live: null };
    show();
    await waitFor(() => expect((screen.getByText("Scan now") as HTMLButtonElement).disabled).toBe(false));
    expect(screen.queryByText(NOTHING)).toBeNull();
    fireEvent.click(screen.getByText("Scan now"));
    await waitFor(() => expect(calls).toContain("POST /api/secops/scans"));
  });
  it("says Scanning while clusters and images are read, then when that was", async () => {
    connections = []; scans = { can_scan: true, live: { ...conn.scan, connection_id: "images", state: "running", finished_at: null, repos_total: 0, repos_done: 0 } };
    show();
    expect(await screen.findByText("Scanning")).toBeTruthy();
    cleanup();
    scans = { can_scan: true, live: { ...conn.scan, connection_id: "images" } };
    show();
    expect(await screen.findByText(/^Last scan .*2026/)).toBeTruthy();
  });
  it("reads the lists again when a background scan ended between two polls", async () => {
    const live = { ...conn.scan, connection_id: "images" };
    connections = []; scans = { can_scan: true, live };
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><SecopsApp /></QueryClientProvider>);
    await screen.findByText(/^Last scan /);
    const read = () => calls.filter(c => c === "GET /api/secops/findings").length;
    const before = read();
    scans = { can_scan: true, live: { ...live, finished_at: "2026-12-15T06:02:00Z" } };
    await client.refetchQueries({ queryKey: ["secops", "scans"] });
    await waitFor(() => expect(read()).toBeGreaterThan(before));
  });
  it("says why Scan now is off beside it, readable, and offers no Connect button to a Viewer", async () => {
    connections = [];
    grantsFixture.current = [{ app: "secops", role: "viewer", scope: {} }];
    show();
    const note = await screen.findByText(/add a cloud account first/); // written out beside the button, which points to it
    expect(note.closest("[role=status]")?.id).toBe("scan-state");
    const scan = screen.getByText("Scan now") as HTMLButtonElement;
    expect(scan.disabled).toBe(true);
    expect(scan.getAttribute("aria-describedby")).toContain("scan-why");
    expect(screen.queryByText("Connect a platform")).toBeNull();
    expect(screen.getByText(/An admin connects the platforms/)).toBeTruthy();
  });
  it("opens Findings with the severity from the address, and lets you change it", async () => {
    location.hash = "#/secops/findings?severity=critical";
    show();
    expect(await screen.findByText("Nothing for these filters")).toBeTruthy();
    expect(screen.queryByText("Container runs as root")).toBeNull();
    expect((screen.getByLabelText("Severity") as HTMLSelectElement).value).toBe("critical");
    fireEvent.change(screen.getByLabelText("Severity"), { target: { value: "high" } });
    expect(location.hash).toBe("#/secops/findings?severity=high");
    expect(await screen.findByText("Container runs as root")).toBeTruthy();
    expect(screen.getByText("1 of 1")).toBeTruthy();
    fireEvent.click(screen.getByText("Clear filters"));
    expect(location.hash).toBe("#/secops/findings");
  });
  it("typing in the search never adds a step to the way back", async () => {
    location.hash = "#/secops/findings";
    show();
    await screen.findByText("Container runs as root");
    const steps = history.length;
    for (const t of ["r", "ro", "roo", "root"]) fireEvent.change(screen.getByLabelText("Search findings"), { target: { value: t } });
    expect(location.hash).toBe("#/secops/findings?q=root");
    expect(history.length).toBe(steps);
    fireEvent.change(screen.getByLabelText("Severity"), { target: { value: "high" } });
    expect(history.length).toBe(steps + 1);
  });
  it("tells the three empty lists apart, and says exists for one", async () => {
    location.hash = "#/secops/findings";
    found = { findings: [], truncated: false, partial: [{ name: "acme", why: "x" }] };
    show();
    expect(await screen.findByText("Not read yet")).toBeTruthy();
    expect(screen.getByText(/not a clean result/)).toBeTruthy();
    cleanup();
    found = { findings: [], truncated: false };
    show();
    expect(await screen.findByText("Nothing found")).toBeTruthy();
    cleanup();
    location.hash = "#/secops/findings?severity=critical";
    found = { findings: [f], truncated: true };
    show();
    expect(await screen.findByText(/1 open finding exists, but none match/)).toBeTruthy();
    expect(screen.getByText("Only the first 2000 are shown.")).toBeTruthy();
  });
  it("opens a finding and plans then applies the fix PR on one click", async () => {
    location.hash = "#/secops/findings";
    show();
    fireEvent.click(await screen.findByText("Container runs as root"));
    fireEvent.click(await screen.findByText("Open fix PR"));
    await vi.waitFor(() => expect(calls).toContain("POST /api/secops/fixes/fx1/apply"));
    expect(calls.indexOf("POST /api/secops/findings/f1/fixes")).toBeLessThan(calls.indexOf("POST /api/secops/fixes/fx1/apply"));
  });
  it("sends one fix call when the button is pressed twice in the same moment", async () => {
    location.hash = "#/secops/findings";
    show();
    fireEvent.click(await screen.findByText("Container runs as root"));
    const b = await screen.findByText("Open fix PR");
    fireEvent.click(b); fireEvent.click(b);
    await vi.waitFor(() => expect(calls).toContain("POST /api/secops/fixes/fx1/apply"));
    expect(calls.filter(c => c === "POST /api/secops/findings/f1/fixes")).toHaveLength(1);
  });
  it("stops with a plain reason when the token cannot write, and never applies", async () => {
    location.hash = "#/secops/findings";
    plan = { id: "fx1", can_write: false };
    show();
    fireEvent.click(await screen.findByText("Container runs as root"));
    fireEvent.click(await screen.findByText("Open fix PR"));
    expect((await screen.findByRole("alert")).textContent).toContain("cannot open pull requests");
    expect(calls).not.toContain("POST /api/secops/fixes/fx1/apply");
  });
  it("sends the connection's stamp with a list change and, when it was stale, says so and refreshes", async () => {
    connections = [{ ...conn, version: "v1" }];
    grantsFixture.current = [{ app: "secops", role: "admin", scope: {} }];
    const sent: unknown[] = [];
    const base = fetch as unknown as (u: string, i?: RequestInit) => Promise<Response>;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "PATCH") {
        sent.push(JSON.parse(String(init.body)));
        return { ok: false, status: 409, statusText: "Conflict", json: async () => ({ detail: { code: "changed", message: "This was changed by someone else since you opened it." } }) } as Response;
      }
      return base(url, init);
    }));
    location.hash = "#/secops/connections";
    show();
    fireEvent.change(await screen.findByLabelText("Exclude a repo, as owner/name", {}, { timeout: 1500 }), { target: { value: "acme/old" } });
    fireEvent.click(screen.getByText("+ Add exclude"));
    expect(await screen.findByText(/changed by someone else/, {}, { timeout: 1500 })).toBeTruthy();
    expect(sent).toEqual([{ excluded: ["acme/old"], version: "v1" }]);
    fireEvent.click(screen.getByText("Load the saved one"));
    fireEvent.click(await screen.findByText("Load it"));
    await waitFor(() => expect(screen.queryByText(/changed by someone else/)).toBeNull());
  });
});
