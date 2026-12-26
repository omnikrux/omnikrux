import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SignedIn } from "../../api/session";
import { grantsFixture } from "../../test/grants";
import { bothRunning, hubApp, hubFixture } from "../../test/hubApps";
import { IncidentsTab } from "./IncidentsTab";
import { StatusPageSettings } from "./StatusPageSettings";
import { stateWords, takeAction, timeWords } from "./words";
import type { IncidentDetail } from "./api";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const NOW = Date.now();
const mins = (n: number) => new Date(NOW - n * 60_000).toISOString();
const inc = (over: Partial<IncidentDetail> = {}): IncidentDetail => ({
  id: "i1", title: "Pods crash looping", state: "nobody", severity: "critical", opened_at: mins(28), taken_by: null, taken_at: null,
  ok_since: null, closed_at: null, closed_by: null, what: null, rule_id: "r1", target_id: null, project_name: "kind-dev", by_hand: false, firing: true,
  events: [{ id: 1, at: mins(28), kind: "told", who: null, text: "Posted in <b>X</b> for Y: Calendar gave no mail address" }], ...over,
});
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

const auditAnswer = { current: { records: [] as unknown[], next_before: null as number | null } };
const auditor = { current: false };
// null: a hub from before the change timeline, which answers 404.
const changesAnswer = { current: null as object | null };
function setup(role: "viewer" | "operator" | "admin", routes: Record<string, (init?: RequestInit) => Response> = {}, one = inc()) {
  const calls: { method: string; url: string; body: unknown }[] = [];
  grantsFixture.current = [{ app: "monitoring", role, scope: null }, ...(auditor.current ? [{ app: "omnikrux", role: "auditor" as const, scope: null }] : [])];
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const hit = routes[`${method} ${url}`];
    if (hit) return Promise.resolve(hit(init));
    if (url === "/api/hub/me") return Promise.resolve(json({ setup: "done", user: null, grants: [{ app: "monitoring", role, scope: null }], sso: { configured: false, provider: null, label: null } }));
    if (url.startsWith("/api/monitoring/incidents?state=open")) return Promise.resolve(json({ items: [one], next: null, told: "on" }));
    if (url.startsWith("/api/monitoring/incidents?state=closed")) return Promise.resolve(json({ items: [], next: null, told: "on" }));
    if (url.startsWith("/api/changes?")) return Promise.resolve(changesAnswer.current ? json(changesAnswer.current) : json({ detail: "Not Found" }, 404));
    if (url.startsWith("/api/audit?")) return Promise.resolve(json(auditAnswer.current));
    if (url === "/api/monitoring/incidents/i1") return Promise.resolve(json(one));
    if (url === "/api/hub/across/agenda" || url.startsWith("/api/hub/across/agenda")) return Promise.resolve(json({ read_at: mins(0), apps: [] }));
    return Promise.resolve(json({ detail: { code: "not_found", message: "no" } }, 404));
  });
  const write = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const user = { id: "u1", kind: "user" as const, name: "Gus Hale", email: null, method: "password" as const, actor: "u1" };
  render(<QueryClientProvider client={client}><SignedIn.Provider value={user}><IncidentsTab view={{ page: "alerts", tab: "incidents", incident: "i1" }} write={write} /></SignedIn.Provider></QueryClientProvider>);
  return { calls, write };
}

describe("incident words", () => {
  it("says who has it, how long it lasted and who may press what", () => {
    expect(stateWords({ state: "nobody", taken_by: null })).toBe("Nobody has it yet");
    expect(stateWords({ state: "taken", taken_by: "Gus Hale" })).toBe("Gus Hale is on it");
    expect(stateWords({ state: "fixed", taken_by: "Gus Hale" })).toBe("Closed");
    expect(timeWords({ opened_at: mins(30), closed_at: mins(0) }, NOW)).toBe("Lasted 30 min");
    expect(timeWords({ opened_at: mins(28), closed_at: null }, NOW)).toBe("Open for 28 min");
    expect(takeAction({ state: "nobody", taken_by: null }, "Gus Hale", true)).toBe("take");
    expect(takeAction({ state: "taken", taken_by: "Ann" }, "Gus Hale", true)).toBe("over");
    expect(takeAction({ state: "taken", taken_by: "Gus Hale" }, "Gus Hale", true)).toBeNull();
    expect(takeAction({ state: "nobody", taken_by: null }, "Gus Hale", false)).toBeNull();
    expect(takeAction({ state: "fixed", taken_by: null }, "Gus Hale", true)).toBeNull();
  });
});

describe("the incident page", () => {
  it("shows the timeline as text, never as HTML", async () => {
    setup("viewer");
    expect(await screen.findByText(/Posted in <b>X<\/b> for Y/)).toBeTruthy();
    expect(document.querySelector("b")).toBeNull();
  });

  it("shows the proof as text: what failed, when it last worked, how long it was down", async () => {
    const proof = { error: "The site answered <i>502</i>", status: 502, last_ok_at: mins(40), failing_since: mins(30), tries: 2, ended_at: null };
    setup("viewer", {}, inc({ proof, down_seconds: 1800 }));
    expect(await screen.findByText(/The site answered <i>502<\/i>/)).toBeTruthy();
    expect(screen.getByText("Last worked")).toBeTruthy();
    expect(screen.getByText("30 min")).toBeTruthy();
    expect(document.querySelector("i")).toBeNull();
  });

  it("says nothing of the down time when nobody watched it end", async () => {
    const proof = { error: "x", status: null, last_ok_at: null, failing_since: mins(30), tries: null, ended_at: null };
    setup("viewer", {}, inc({ proof, down_seconds: null, closed_at: mins(1) }));
    await screen.findByText("Last worked");
    expect(screen.queryByText("From the first failure to the end")).toBeNull();
    expect(screen.queryByText("Since the first failure")).toBeNull();
  });

  it("shows no proof for an old incident", async () => {
    setup("viewer");
    await screen.findByText(/Posted in/);
    expect(screen.queryByText("Last worked")).toBeNull();
  });

  it("shows the instructions link, opening in a new tab", async () => {
    setup("viewer", {}, inc({ instructions_url: "https://wiki.test/runbook" }));
    const link = await screen.findByRole("link", { name: "https://wiki.test/runbook" });
    expect(link.getAttribute("target")).toBe("_blank");
    expect(link.getAttribute("rel")).toContain("noreferrer");
  });

  it("shows the hub's timeline for the hour before, to everyone who sees the incident", async () => {
    const one = inc();
    changesAnswer.current = {
      changes: [{ id: "s1", source: "seen", at: mins(40), after: null, action: "changed", place: { kind: "cluster", id: "c1", name: "dev" }, kind: "Deployment", namespace: "demo", name: "web", by: null, what: [{ field: "image of web", before: "web:1", after: "web:2" }], record: null }],
      next_before: "n1", places: [{ kind: "cluster", id: "c1", name: "dev", state: "watching", why: null, blind: [], first: mins(9000), gaps: [] }], audit: "not_allowed", keep_days: 90,
    };
    const { calls } = setup("viewer", {}, one);
    expect(await screen.findByText("Deployment web in demo: image of web went from web:1 to web:2")).toBeTruthy();
    const url = new URL(calls.find((c) => c.url.startsWith("/api/changes?"))!.url, "http://x");
    expect(url.searchParams.get("until")).toBe(one.opened_at);
    expect(url.searchParams.get("since")).toBe(new Date(Date.parse(one.opened_at) - 3_600_000).toISOString());
    expect(url.searchParams.get("limit")).toBe("20");
    expect(screen.getByRole("link", { name: "See more" }).getAttribute("href")).toContain("#/changes?since=");
    expect(calls.some((c) => c.url.startsWith("/api/audit"))).toBe(false);
    changesAnswer.current = null;
  });

  it("says when nothing changed, or for which places it cannot tell", async () => {
    changesAnswer.current = { changes: [], next_before: null, places: [{ kind: "cluster", id: "c1", name: "dev", state: "watching", why: null, blind: [], first: mins(9000), gaps: [] }], audit: "included", keep_days: 90 };
    setup("viewer");
    expect(await screen.findByText("No change seen in this time.")).toBeTruthy();
    changesAnswer.current = null;
  });

  it("lists the changes made just before, asking for the hour before it opened", async () => {
    auditor.current = true;
    auditAnswer.current = { records: [{ id: 5, started_at: mins(10), finished_at: mins(10), app: "kubernetes", actor: "Ann (password)", action: "scale", cluster_id: "c1", cluster_name: "dev", provider: "k", namespace: "demo", kind: "deployments.apps", name: "web", outcome: "succeeded" }], next_before: null };
    const { calls } = setup("viewer");
    expect(await screen.findByText(/Scaled .*web/)).toBeTruthy();
    expect(screen.getByText(/lists only changes made through OmniKrux/)).toBeTruthy();
    const url = calls.find((c) => c.url.startsWith("/api/audit?"))!.url;
    expect(url).toContain("changes=true");
    expect(url).toContain("limit=20");
    auditor.current = false;
    auditAnswer.current = { records: [], next_before: null };
  });

  it("says when the list of changes was cut at 20", async () => {
    auditor.current = true;
    const rec = (id: number) => ({ id, started_at: mins(10), finished_at: mins(10), app: "kubernetes", actor: "Ann (password)", action: "scale", cluster_id: "c1", cluster_name: "dev", provider: "k", namespace: "demo", kind: "deployments.apps", name: `web${id}`, outcome: "succeeded" });
    auditAnswer.current = { records: Array.from({ length: 20 }, (_, i) => rec(i + 1)), next_before: 7 };
    setup("viewer");
    expect(await screen.findByRole("link", { name: "More in the audit log" })).toBeTruthy();
    auditor.current = false;
    auditAnswer.current = { records: [], next_before: null };
  });

  it("says who may see the changes when the person is no Auditor, and does not ask", async () => {
    const { calls } = setup("viewer");
    expect(await screen.findByText(/Only people with the Auditor role/)).toBeTruthy();
    expect(calls.some((c) => c.url.startsWith("/api/audit"))).toBe(false);
  });

  it("a Viewer sees no buttons and one line why", async () => {
    setup("viewer");
    await screen.findByText("Pods crash looping");
    expect(screen.queryByRole("button", { name: "I am on it" })).toBeNull();
    expect(screen.queryByRole("button", { name: /Close incident/ })).toBeNull();
    expect(screen.getByText(/needs the Operator role/)).toBeTruthy();
  });

  it("an Operator takes it, and a 409 names who has it and does not retry", async () => {
    const user = userEvent.setup();
    const { calls } = setup("operator", {
      "POST /api/monitoring/incidents/i1/take": () => json({ detail: { code: "taken", message: "Ann Lee has it now.", by: "Ann Lee" } }, 409),
    });
    await user.click(await screen.findByRole("button", { name: "I am on it" }));
    expect((await screen.findByRole("alert")).textContent).toContain("Ann Lee has it now.");
    expect(calls.filter((c) => c.url.endsWith("/take"))).toHaveLength(1);
    expect(calls.find((c) => c.url.endsWith("/take"))?.body).toEqual({ over: null });
  });

  it("taking it over from someone sends who had it", async () => {
    const user = userEvent.setup();
    const { calls } = setup("operator", {}, inc({ state: "taken", taken_by: "Ann Lee" }));
    await user.click(await screen.findByRole("button", { name: "Take it over" }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith("/take"))?.body).toEqual({ over: "Ann Lee" }));
  });

  it("closing while it still fires says so, and the line is optional", async () => {
    const user = userEvent.setup();
    const { calls } = setup("operator");
    await user.click(await screen.findByRole("button", { name: "Close incident…" }));
    expect(screen.getByText(/still firing/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Close incident" }));
    await waitFor(() => expect(calls.find((c) => c.url.endsWith("/close"))?.body).toEqual({ what: null }));
  });
});

describe("the incident settings", () => {
  it("only an Admin sees them, and the wait must be 1 to 60", async () => {
    const user = userEvent.setup();
    // The list view (no incident open) carries the settings.
    grantsFixture.current = [{ app: "monitoring", role: "admin", scope: null }];
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      if (url === "/api/hub/me") return Promise.resolve(json({ setup: "done", user: null, grants: [{ app: "monitoring", role: "admin", scope: null }], sso: { configured: false, provider: null, label: null } }));
      if (url.startsWith("/api/monitoring/incidents?")) return Promise.resolve(json({ items: [], next: null, told: "off" }));
      if (url === "/api/monitoring/incidents/settings" && (init?.method ?? "GET") === "GET") return Promise.resolve(json({ open_for: "critical", channel_id: null, wait_minutes: 5, everybody: true }));
      if (url === "/api/monitoring/incidents/channels") return Promise.resolve(json({ channels: [{ id: "c1", kind: "email", name: "Ops mail" }] }));
      return Promise.resolve(json({}, 404));
    });
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><IncidentsTab view={{ page: "alerts", tab: "incidents" }} write={vi.fn()} /></QueryClientProvider>);
    expect(await screen.findByText("No incidents. One opens when a critical alert fires, or open one yourself.")).toBeTruthy();
    await user.click(screen.getByText("Settings"));
    expect(await screen.findByText("Nobody is told yet. Choose how.")).toBeTruthy();
    const wait = screen.getByLabelText("Minutes before the next person is told");
    await user.clear(wait);
    await user.type(wait, "90");
    expect(screen.getByText("Use a whole number from 1 to 60.")).toBeTruthy();
  });
});

function listSetup(role: "viewer" | "operator" | "admin", told: "on" | "off") {
  grantsFixture.current = [{ app: "monitoring", role, scope: null }];
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url.startsWith("/api/monitoring/incidents?state=open")) return Promise.resolve(json({ items: [inc()], next: null, told }));
    if (url.startsWith("/api/monitoring/incidents?state=closed")) return Promise.resolve(json({ items: [], next: null, told }));
    if (url === "/api/monitoring/incidents/i1") return Promise.resolve(json(inc()));
    if (url === "/api/monitoring/incidents/settings" && method === "GET") return Promise.resolve(json({ open_for: "critical", channel_id: null, wait_minutes: 5, everybody: true }));
    if (url === "/api/monitoring/incidents/channels") return Promise.resolve(json({ channels: [] }));
    return Promise.resolve(json({ detail: { code: "not_found", message: "no" } }, 404));
  });
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const tree = (incident?: string) => <QueryClientProvider client={client}><IncidentsTab view={{ page: "alerts", tab: "incidents", incident }} write={vi.fn()} /></QueryClientProvider>;
  return { ...render(tree()), tree };
}

describe("nobody is told yet", () => {
  it("shows at the top of the tab, and Choose how opens the settings for an Admin", async () => {
    const user = userEvent.setup();
    listSetup("admin", "off");
    await user.click(await screen.findByRole("button", { name: "Choose how" }));
    expect((document.querySelector("details") as HTMLDetailsElement).open).toBe(true);
  });

  it("tells everybody else that an admin can choose how", async () => {
    listSetup("viewer", "off");
    expect(await screen.findByText("Nobody is told yet. An admin can choose how.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Choose how" })).toBeNull();
  });

  it("says nothing when somebody is told", async () => {
    listSetup("admin", "on");
    await screen.findByText("Pods crash looping");
    expect(screen.queryByRole("button", { name: "Choose how" })).toBeNull();
  });
});

describe("opened from Today", () => {
  it("fills the form from the address and sends nothing until Open", async () => {
    const user = userEvent.setup();
    const sent: unknown[] = [];
    listSetup("operator", "off"); // not read or off: the server still gets the choice
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      if (init?.method !== "POST") return inner(url, init);
      sent.push(JSON.parse(String(init.body)));
      return Promise.resolve(json(inc(), 201));
    });
    cleanup();
    const link = "#kind=pods?cluster=c1&namespace=shop&name=web-1";
    render(<QueryClientProvider client={new QueryClient()}><IncidentsTab view={{ page: "alerts", tab: "incidents", newIncident: { title: "web-1", severity: "info", link } }} write={vi.fn()} /></QueryClientProvider>);
    expect((await screen.findByRole<HTMLInputElement>("textbox", { name: "What is wrong" })).value).toBe("web-1");
    expect(screen.getByDisplayValue(link)).toBeTruthy();
    expect(sent).toEqual([]);
    await user.click(screen.getByRole("button", { name: "Open incident" }));
    await waitFor(() => expect(sent).toEqual([{ title: "web-1", severity: "info", tell: true, link }]));
  });
});

describe("keyboard focus", () => {
  it("moves to the title on open and back to that incident's row on return", async () => {
    const { rerender, tree } = listSetup("viewer", "on");
    const row = await screen.findByRole("button", { name: "Pods crash looping" });
    rerender(tree("i1"));
    const title = await screen.findByRole("heading", { name: "Pods crash looping" });
    await waitFor(() => expect(document.activeElement).toBe(title));
    rerender(tree());
    await waitFor(() => expect((document.activeElement as HTMLElement).dataset.incident).toBe("i1"));
    expect(row.isConnected || document.activeElement?.textContent === "Pods crash looping").toBe(true);
  });

  it("falls back to the list heading when the incident is gone", async () => {
    const { rerender, tree } = listSetup("viewer", "on");
    await screen.findByRole("button", { name: "Pods crash looping" });
    rerender(tree("gone"));
    await screen.findByText(/not there/);
    rerender(tree());
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("heading", { name: "Incidents" })));
  });
});

describe("the On call link", () => {
  it("opens the on-call page of Calendar, not the calendar", async () => {
    const user = userEvent.setup();
    hubFixture.current = { ...bothRunning(), apps: [...bothRunning().apps, hubApp("calendar")] };
    grantsFixture.current = [{ app: "monitoring", role: "admin", scope: null }];
    vi.stubGlobal("fetch", (url: string) => {
      if (url === "/api/hub/me") return Promise.resolve(json({ setup: "done", user: null, grants: [{ app: "monitoring", role: "admin", scope: null }], sso: { configured: false, provider: null, label: null } }));
      if (url.startsWith("/api/monitoring/incidents?")) return Promise.resolve(json({ items: [], next: null, told: "on" }));
      if (url === "/api/monitoring/incidents/settings") return Promise.resolve(json({ open_for: "critical", channel_id: "c1", wait_minutes: 5, everybody: true }));
      if (url === "/api/monitoring/incidents/channels") return Promise.resolve(json({ channels: [{ id: "c1", kind: "email", name: "Ops mail" }] }));
      if (url.startsWith("/api/hub/across/agenda")) return Promise.resolve(json({ read_at: new Date().toISOString(), apps: [{ id: "calendar", title: "Calendar", state: "answered", why: null, partial: [], items: [] }] }));
      return Promise.resolve(json({}, 404));
    });
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><IncidentsTab view={{ page: "alerts", tab: "incidents" }} write={vi.fn()} /></QueryClientProvider>);
    await screen.findByText(/No incidents/);
    await user.click(screen.getByText("Settings"));
    const link = await screen.findByRole("link", { name: "On call" });
    expect(link.getAttribute("href")).toBe("#/calendar/on-call");
    expect(screen.getByRole("link", { name: "Open the page" }).getAttribute("href")).toBe("#/incidents");
  }, 15000);
});

describe("the public status page", () => {
  it("an Operator switches an incident on with a public text", async () => {
    const one = inc({ status_page: true, on_status_page: false, public_text: null });
    let now = one;
    const { calls } = setup("operator", {
      "GET /api/monitoring/incidents/i1": () => json(now),
      "PUT /api/monitoring/incidents/i1/status-page": () => json((now = { ...one, on_status_page: true, public_text: "Payments are slow." })),
    }, one);
    const u = userEvent.setup();
    await u.click(await screen.findByLabelText("Show on the status page"));
    expect(screen.getByText("Write what the public reads before you show it.")).toBeTruthy();
    await u.type(screen.getByLabelText(/What the public reads/), "Payments are slow.");
    await u.click(screen.getByRole("button", { name: "Save for the status page" }));
    await screen.findByText("Saved.");
    expect(calls.find((c) => c.method === "PUT")?.body).toEqual({ show: true, text: "Payments are slow.", was_show: false, was_text: null });
  });

  it("keeps unsaved words when somebody else changes the text, and shows theirs", async () => {
    let now = inc({ status_page: true, on_status_page: true, public_text: "Payments are slow." });
    const { calls } = setup("operator", {
      "GET /api/monitoring/incidents/i1": () => json(now),
      "PUT /api/monitoring/incidents/i1/status-page": () => json({ detail: { code: "changed", message: "Somebody changed this meanwhile. Look again, then save." } }, 409),
    }, now);
    const u = userEvent.setup();
    const box = await screen.findByLabelText<HTMLTextAreaElement>(/What the public reads/);
    await u.type(box, " We are on it.");
    now = { ...now, public_text: "Payments are down." };
    await u.click(screen.getByRole("button", { name: "Save for the status page" }));
    await screen.findByText(/the public text is: “Payments are down\.”$/);
    expect(screen.getByRole("alert").textContent).toContain("Somebody changed this meanwhile");
    expect(box.value).toBe("Payments are slow. We are on it.");
    await u.click(screen.getByRole("button", { name: "Keep mine" }));
    expect(document.activeElement).toBe(box);
    await u.click(screen.getByRole("button", { name: "Save for the status page" }));
    const sent = calls.filter((c) => c.method === "PUT").map((c) => (c.body as { was_text: string }).was_text);
    expect(sent).toEqual(["Payments are slow.", "Payments are down."]);
    now = { ...now, public_text: "Fixed." };
    await u.click(screen.getByRole("button", { name: "Save for the status page" }));
    await u.click(await screen.findByRole("button", { name: "Use theirs" }));
    expect(box.value).toBe("Fixed.");
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("asks nothing while the page is not set up, and nothing of a Viewer", async () => {
    setup("operator", {}, inc({ status_page: false }));
    await screen.findByText(/Posted in/);
    expect(screen.queryByLabelText("Show on the status page")).toBeNull();
    cleanup();
    setup("viewer", {}, inc({ status_page: true }));
    await screen.findByText(/Posted in/);
    expect(screen.queryByLabelText("Show on the status page")).toBeNull();
  });

  it("chooses nothing by itself, asks for a public name, and previews the file in a sandbox", async () => {
    const sent: unknown[] = [];
    let saved: unknown = { title: null, checks: [] };
    grantsFixture.current = [{ app: "monitoring", role: "admin", scope: null }];
    vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
      if (url === "/api/monitoring/status-page" && init?.method === "PUT") { saved = JSON.parse(String(init.body)); sent.push(saved); return Promise.resolve(json(saved)); }
      if (url === "/api/monitoring/status-page") return Promise.resolve(json(saved));
      if (url === "/api/monitoring/status-page/file") return Promise.resolve(new Response("<h1>Shop status</h1>"));
      if (url === "/api/monitoring/checks") return Promise.resolve(json([{ id: "c1", kind: "web", name: "int-checkout" }, { id: "j1", kind: "job", name: "nightly job" }]));
      return Promise.resolve(json({ detail: { code: "not_found", message: "no" } }, 404));
    });
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><StatusPageSettings /></QueryClientProvider>);
    const u = userEvent.setup();
    const tick = await screen.findByLabelText<HTMLInputElement>("int-checkout");
    expect(tick.checked).toBe(false);
    expect(screen.queryByText("nightly job")).toBeNull();
    await u.type(screen.getByLabelText("Page title"), "Shop status");
    await u.click(tick);
    const button = screen.getByRole("button", { name: "Set up status page" });
    expect(button.getAttribute("aria-disabled")).toBe("true");
    await u.type(screen.getByLabelText("Public name for int-checkout"), "Checkout");
    await u.click(button);
    const frame = await screen.findByTitle("Preview of the status page file");
    expect(frame.getAttribute("sandbox")).toBe("");
    expect(frame.getAttribute("srcdoc")).toBe("<h1>Shop status</h1>");
    expect(sent).toEqual([{ title: "Shop status", checks: [{ id: "c1", name: "Checkout" }] }]);
    expect(document.querySelector("code")?.textContent).toContain('Authorization: Bearer YOUR_READ_TOKEN');
  });
});
