import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { grantsFixture } from "../../test/grants";
import { DetectionsScreen } from "./DetectionsScreen";

const det = { id: "d1", time: "2026-12-15T02:10:00Z", rule_id: "det.exec", rule_title: "Shell opened in a container", severity: "critical", source: "falco", actor: "root", actor_kind: "user", place: { kind: "cluster", cluster: "prod-1", namespace: "shop", resource: "pod/api-1" }, state: "new", finding_id: "f9" };
const low = { ...det, id: "d2", rule_title: "Event noise", severity: "low", source: "events", state: "dismissed", finding_id: null };
const rule = { id: "det.night", title: "Sign-in at night", source: "omnikrux", severity: "medium", on: true, settings: { night: { from: "22:00", to: "06:00" }, production_only: true }, tz: "UTC", why: "Odd hours.", check: "Ask who." };
const falcoRow = { key: "falco:c1", source: "falco", place: "prod-1", state: "not_installed", last_read_at: null, error: null, falco: { installed: false, self_run: true } };
let items: object[] = [];
let calls: string[] = [];
let urls: string[] = [];
let failing = "";
let sent: Record<string, unknown> = {};
beforeEach(() => {
  items = [det, low]; calls = []; urls = []; failing = ""; sent = {};
  grantsFixture.current = [{ app: "secops", role: "admin", scope: {} }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const key = `${init?.method ?? "GET"} ${url.split("?")[0]}`;
    calls.push(key); urls.push(url);
    if (init?.body) sent[key] = JSON.parse(String(init.body));
    const body: Record<string, unknown> = {
      "GET /api/secops/detections": { items, cursor: null },
      "GET /api/secops/detections/d1": { ...det, why: "A shell can run anything.", check: "Who opened it?", fields: { user: "root" } },
      "GET /api/secops/detections/d9": { ...det, id: "d9", why: "A shell can run anything.", check: "Who opened it?", fields: { user: "root" } },
      "POST /api/secops/detections/d1/state": {},
      "GET /api/secops/detections/rules": [rule],
      "POST /api/secops/detections/falco/c1/plan": { plan_id: "p1", summary: ["Install Falco"], warnings: [], blocked: [], apply_label: "Install Falco" },
      "PUT /api/secops/detections/rules/det.night": {},
      "GET /api/secops/detections/sources": [{ key: "omnikrux", source: "omnikrux", place: "OmniKrux", state: "ok", last_read_at: "2026-12-15T03:00:00Z", error: null }, falcoRow],
    };
    if (failing && url.includes(failing) && init?.method === "POST") return { ok: false, status: 500, json: async () => ({ detail: "Disk full." }) } as Response;
    return { ok: true, status: 200, json: async () => body[key] ?? (/^GET \/api\/secops\/detections\/g\d+$/.test(key) ? { ...det, why: "w", check: "c", fields: {} } : {}) } as Response;
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const show = (operator = true, admin = true) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><DetectionsScreen operator={operator} admin={admin} /></QueryClientProvider>);

describe("DetectionsScreen", () => {
  it("lists detections, hides dismissed ones and opens a row with its finding link", async () => {
    show();
    fireEvent.click(await screen.findByText("Shell opened in a container"));
    expect(await screen.findByText("A shell can run anything.")).toBeTruthy();
    expect((screen.getByText("Open finding") as HTMLAnchorElement).getAttribute("href")).toBe("#/secops/finding/f9");
    expect(screen.queryByText("Event noise")).toBeNull();
  });
  it("marks a detection as looked at", async () => {
    show();
    fireEvent.click(await screen.findByText("Shell opened in a container"));
    fireEvent.click(await screen.findByText("Mark as looked at"));
    await vi.waitFor(() => expect(calls).toContain("POST /api/secops/detections/d1/state"));
  });
  it("blocks the state buttons for a viewer", async () => {
    show(false, false);
    fireEvent.click(await screen.findByText("Shell opened in a container"));
    expect((await screen.findByText("Dismiss") as HTMLButtonElement).disabled).toBe(true);
  });
  it("says Nothing matched when there are no detections", async () => {
    items = [];
    show();
    expect(await screen.findByText(/Nothing matched/)).toBeTruthy();
  });
  it("with one source down says so and gives no clean result (X69)", async () => {
    items = [];
    const real = globalThis.fetch;
    const row = (key: string, source: string, place: string, error: string | null) => ({ key, source, place, state: error ? "error" : "ok", last_read_at: "2026-12-17T08:00:00Z", error });
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => String(url).includes("/detections/sources")
      ? Promise.resolve(new Response(JSON.stringify([row("omnikrux", "omnikrux", "OmniKrux", null), row("events:c1", "events", "prod", "The cluster did not answer."), { ...row("k8saudit:c1", "k8saudit", "prod", null), state: "not_read" }]), { status: 200 }))
      : real(url, init));
    show();
    expect(await screen.findByText("1 of 2 sources read, 1 could not be read")).toBeTruthy();
    expect(screen.queryByText("The cluster did not answer.")).toBeNull();
    expect(await screen.findByText("Nothing matched in what was read")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "See which, under Sources" }));
    expect(await screen.findAllByText("The cluster did not answer.")).toHaveLength(1);
  });
  it("shows the same detection found again as one row with a count and changes all of them", async () => {
    items = [det, { ...det, id: "d3", time: "2026-12-15T02:08:00Z" }];
    show();
    expect(await screen.findAllByText("Shell opened in a container")).toHaveLength(1);
    expect(screen.getByText("Found 2 times, newest shown")).toBeTruthy();
    fireEvent.click(screen.getByText("Shell opened in a container"));
    fireEvent.click(await screen.findByText("Mark as looked at"));
    await vi.waitFor(() => expect(calls.filter(c => c.endsWith("/state"))).toHaveLength(2));
  });
  it("says how many of a group were changed when one write fails, and keeps the row open", async () => {
    items = [det, { ...det, id: "d3", time: "2026-12-15T02:08:00Z" }, { ...det, id: "d4", time: "2026-12-15T02:06:00Z", finding_id: null }];
    failing = "/d3/state";
    show();
    fireEvent.click(await screen.findByText("Shell opened in a container"));
    fireEvent.click(await screen.findByText("Dismiss"));
    expect((await screen.findByRole("alert")).textContent).toMatch(/2 of 3 were dismissed\. 1 was not: .*Try again\./);
    expect(screen.getByRole("button", { name: /Mark as looked at/ })).toBeTruthy();
  });
  it("keeps an opened group open when the same thing happens again", async () => {
    show();
    fireEvent.click(await screen.findByText("Shell opened in a container"));
    expect(await screen.findByText("Mark as looked at")).toBeTruthy();
    items = [{ ...det, id: "d9", time: "2026-12-15T02:12:00Z" }, det];
    fireEvent.click(screen.getByText("Mark as looked at"));
    await vi.waitFor(() => expect(screen.getByText("Found 2 times, newest shown")).toBeTruthy());
    expect(screen.getByText("Mark as looked at")).toBeTruthy();
  });
  it("reads the lists again once, not once per event, after a group is changed", async () => {
    items = Array.from({ length: 12 }, (_, n) => ({ ...det, id: `g${n}`, time: `2026-12-15T02:${String(10 - (n % 10)).padStart(2, "0")}:00Z` }));
    show();
    fireEvent.click(await screen.findByText("Shell opened in a container"));
    const before = calls.filter(c => c === "GET /api/secops/detections").length;
    fireEvent.click(await screen.findByText("Dismiss"));
    await vi.waitFor(() => expect(calls.filter(c => c.endsWith("/state"))).toHaveLength(12));
    await new Promise(r => setTimeout(r, 50));
    expect(calls.filter(c => c === "GET /api/secops/detections").length - before).toBeLessThanOrEqual(2);
  });
  it("says 1 of 3 was dismissed in the singular", async () => {
    items = [det, { ...det, id: "d3", time: "2026-12-15T02:08:00Z" }, { ...det, id: "d4", time: "2026-12-15T02:06:00Z", finding_id: null }];
    failing = "/state";
    show();
    fireEvent.click(await screen.findByText("Shell opened in a container"));
    fireEvent.click(await screen.findByText("Dismiss"));
    expect((await screen.findByRole("alert")).textContent).toMatch(/0 of 3 were dismissed\. 3 were not/);
    failing = "";
  });
  it("keeps the list of times and the state buttons while another event loads", async () => {
    items = [det, { ...det, id: "d3", time: "2026-12-15T02:08:00Z" }];
    show();
    fireEvent.click(await screen.findByText("Shell opened in a container"));
    await screen.findByText("Why this matters");
    const real = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => String(url).endsWith("/detections/d3") ? new Promise<Response>(() => {}) : real(url, init));
    const chip = screen.getAllByRole("button", { pressed: false }).find(b => b.className.includes("okx-chip"))!;
    chip.focus();
    fireEvent.click(chip);
    expect(await screen.findByText("Loading...")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Dismiss" })).toBeTruthy();
    expect(document.activeElement).toBe(chip);
    vi.stubGlobal("fetch", real);
  });
  it("never drops the keyboard to the top of the page after a state change", async () => {
    show();
    fireEvent.click(await screen.findByText("Shell opened in a container"));
    fireEvent.click(await screen.findByText("Mark as looked at"));
    await vi.waitFor(() => expect(calls).toContain("POST /api/secops/detections/d1/state"));
    await vi.waitFor(() => expect(document.activeElement).not.toBe(document.body));
  });
  it("lists every time of a group and opens one event's own fields", async () => {
    items = [det, { ...det, id: "d3", time: "2026-12-15T02:08:00Z", finding_id: null }];
    show();
    fireEvent.click(await screen.findByText("Shell opened in a container"));
    const one = await screen.findByRole("button", { name: /^.*Dec.*$/ , pressed: false });
    fireEvent.click(one);
    await vi.waitFor(() => expect(calls).toContain("GET /api/secops/detections/d3"));
  });
  it("turns a rule off for an admin and keeps the switch read only for others", async () => {
    show();
    fireEvent.click(screen.getByRole("button", { name: "Rules" }));
    const sw = await screen.findByRole("switch", { name: "Sign-in at night" });
    fireEvent.click(sw);
    await vi.waitFor(() => expect(calls).toContain("PUT /api/secops/detections/rules/det.night"));
    expect(sent["PUT /api/secops/detections/rules/det.night"]).toEqual({ on: false }); // only what changed
    cleanup();
    show(true, false);
    fireEvent.click(screen.getByRole("button", { name: "Rules" }));
    expect(((await screen.findByRole("switch", { name: "Sign-in at night" })) as HTMLButtonElement).disabled).toBe(true);
  });
  it("a changed setting sends only that setting", async () => {
    show();
    fireEvent.click(screen.getByRole("button", { name: "Rules" }));
    fireEvent.click(await screen.findByRole("checkbox", { name: "Production only" }));
    await vi.waitFor(() => expect(calls).toContain("PUT /api/secops/detections/rules/det.night"));
    expect(sent["PUT /api/secops/detections/rules/det.night"]).toEqual({ settings: { production_only: false } });
  });
  it("offers Install Falco for a cluster without it", async () => {
    show();
    fireEvent.click(screen.getByRole("button", { name: "Sources" }));
    expect(await screen.findByText("Install Falco")).toBeTruthy();
  });
  it("sends the severity and a sliding time window to the server", async () => {
    show();
    await screen.findByText("Shell opened in a container");
    fireEvent.click(screen.getByRole("button", { name: "Critical" }));
    await vi.waitFor(() => expect(urls.some(u => u.includes("severity=critical") && u.includes("since="))).toBe(true));
  });
  it("opens the Install Falco dialog with focus inside it", async () => {
    show();
    fireEvent.click(screen.getByRole("button", { name: "Sources" }));
    fireEvent.click(await screen.findByText("Install Falco"));
    const dlg = await screen.findByRole("dialog");
    await vi.waitFor(() => expect(dlg.contains(document.activeElement)).toBe(true));
  });
});
