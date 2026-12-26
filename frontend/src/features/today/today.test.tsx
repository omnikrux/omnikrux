import { parseHash } from "../../route";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { TodayView } from "./TodayView";
import { hubApp, hubFixture } from "../../test/hubApps";
import { grantsFixture } from "../../test/grants";
import { agendaParts, attentionRows, incidentWords, groupByApp, gapsOf, localIso, myWork, setupOf, startOfDay, type AgendaItem, type AppAnswer, type AttentionItem, type WorkItem } from "./today";

const item = (id: string, over: Partial<AttentionItem> = {}): AttentionItem => ({ id, severity: "warning", label: "Alert", title: `Item ${id}`, detail: null, link: `#/monitoring/alerts/${id}`, at: null, ...over });
const answer = <T,>(id: string, items: T[], over: Partial<AppAnswer<T>> = {}): AppAnswer<T> => ({ id, title: id[0].toUpperCase() + id.slice(1), state: "answered", why: null, partial: [], items, ...over });

describe("reading the apps' answers", () => {
  it("lists answered items worst first, newest first, and keeps setup items out", () => {
    const rows = attentionRows([
      answer("monitoring", [item("a", { severity: "info" }), item("setup"), item("b", { severity: "critical", at: "2026-12-17T08:00:00Z" })]),
      answer("secops", [item("c", { severity: "critical", at: "2026-12-17T09:00:00Z" })]),
      answer("infra", [item("d")], { state: "failed", why: "It answered in a form OmniKrux cannot read." }),
    ]);
    expect(rows.map((r) => r.id)).toEqual(["c", "b", "a"]);
    expect(rows[0].appTitle).toBe("Secops");
  });

  it("turns silence and partial answers into gaps, never into all clear", () => {
    expect(gapsOf([
      answer("monitoring", []),
      answer("infra", [], { state: "not_answered", why: "Infra took too long to answer." }),
      answer("secops", [], { state: "failed", why: "Bad form." }),
      answer("kubernetes", [], { partial: [{ name: "prod", why: null }, { name: "dev", why: null }] }),
    ])).toEqual([
      { name: "Infra", kind: "unreachable", why: "Infra took too long to answer." },
      { name: "Secops", kind: "failed", why: "Bad form." },
      { name: "Kubernetes", kind: "partly", why: "Could not read prod, dev." },
    ]);
  });

  it("keeps the server's reason for a part that could not be read", () => {
    expect(gapsOf([answer("compliance", [], { partial: [{ name: "Compliance scan", why: "No scan has run yet." }] })]))
      .toEqual([{ name: "Compliance", kind: "partly", why: "Compliance scan: No scan has run yet." }]);
  });

  it("says whether an app is set up only from its own answer", () => {
    expect(setupOf([answer("monitoring", [item("setup")])], "monitoring")).toBe("todo");
    expect(setupOf([answer("monitoring", [item("x")])], "monitoring")).toBe("done");
    expect(setupOf([answer("monitoring", [], { state: "not_answered" })], "monitoring")).toBe("unknown");
    expect(setupOf([], "monitoring")).toBe("absent");
    expect(setupOf(undefined, "monitoring")).toBe("unknown");
  });

  it("splits my work from who is on call now", () => {
    const at = (h: number) => `2026-12-17T${String(h).padStart(2, "0")}:00:00Z`;
    const a = (id: string, kind: AgendaItem["kind"], start: string, end: string | null): AgendaItem => ({ id, kind, title: id, detail: null, start, end, link: null, shared: kind !== "meeting" && kind !== "task" });
    const parts = agendaParts([answer("calendar", [
      a("shift-now", "on_call", at(6), at(18)), a("shift-next", "on_call", at(18), at(23)),
      a("done-meeting", "meeting", at(7), at(8)), a("later", "meeting", at(14), at(15)), a("window", "window", at(22), at(23)),
    ]), answer("compliance", [a("task", "task", at(12), null)])], new Date(at(10)));
    expect(parts.onCallNow.map((i) => i.id)).toEqual(["shift-now"]);
    expect(parts.onCallNext?.id).toBe("shift-next");
    expect(parts.mine.map((i) => i.id)).toEqual(["task", "later", "window"]);
    // Later the same evening the first shift is over and the next one holds.
    const evening = agendaParts([answer("calendar", [a("shift-now", "on_call", at(6), at(18)), a("shift-next", "on_call", at(18), at(23))])], new Date(at(19)));
    expect(evening.onCallNow.map((i) => i.id)).toEqual(["shift-next"]);
    expect(evening.onCallNext).toBeNull();
  });

  it("lists what is given to me: overdue first, then the 7 days together with what is planned, then at most 5 due later and 5 with no date", () => {
    const now = new Date(2026, 11, 17, 10);
    const w = (id: string, due: string | null, over: Partial<WorkItem> = {}): WorkItem => ({ id, app: "compliance", title: id, detail: null, due, state: "open", mine: true, link: `#/x/${id}`, ...over });
    const planned = agendaParts([answer("calendar", [{ id: "meet", kind: "meeting", title: "meet", detail: null, start: new Date(2026, 11, 19, 9).toISOString(), end: null, link: null, shared: false }]),
      answer("compliance", [{ id: "tomorrow", kind: "task", title: "tomorrow", detail: null, start: new Date(2026, 11, 18).toISOString(), end: null, link: null, shared: false }])], now).mine;
    const rows = myWork(planned, [answer("compliance", [w("tomorrow", "2026-12-18"), w("late", "2026-12-01"), w("week", "2026-12-24"), ...["2027-07-01", "2027-02-01", "2027-03-01", "2027-04-01", "2027-05-01", "2027-06-01"].map((d) => w(`far ${d}`, d)), w("theirs", "2026-12-01", { mine: false }), w("closed", "2026-12-01", { state: "done" }),
      ...[1, 2, 3, 4, 5, 6].map((n) => w(`undated${n}`, null))])], now);
    expect(rows.map((r) => r.title)).toEqual(["late", "tomorrow", "meet", "week", "far 2027-02-01", "far 2027-03-01", "far 2027-04-01", "far 2027-05-01", "far 2027-06-01", "undated1", "undated2", "undated3", "undated4", "undated5"]);
    expect(rows[0].sub).toBe("Overdue, Task, Compliance");
  });

  it("keeps a task due today all day, and sends days in the browser's own zone", () => {
    const now = new Date(2026, 11, 17, 22, 30);
    const due = { id: "t", kind: "task" as const, title: "Review", detail: null, start: startOfDay(now).toISOString(), end: null, link: null, shared: false };
    expect(agendaParts([answer("compliance", [due])], now).mine).toHaveLength(1);
    const sent = localIso(startOfDay(now));
    expect(sent).toMatch(/^2026-12-17T00:00:00[+-]\d\d:\d\d$/);
    expect(Date.parse(sent)).toBe(startOfDay(now).getTime());
  });
});

describe("the Today page", () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); localStorage.clear(); });

  function serve(routes: Record<string, unknown>) {
    const fetch = vi.fn(async (url: string) => {
      const hit = Object.entries(routes).find(([prefix]) => url.startsWith(prefix));
      return hit ? new Response(JSON.stringify(hit[1]), { status: 200, headers: { "content-type": "application/json" } })
        : new Response(JSON.stringify({ detail: `no route ${url}` }), { status: 500 });
    });
    vi.stubGlobal("fetch", fetch);
    return fetch;
  }
  const show = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><TodayView /></QueryClientProvider>);
  const me = (grants: { role: string; app: string }[]) => ({ setup: "done", user: { id: "u1", kind: "user", name: "Ana", email: null, method: "sso", actor: "Ana" }, grants: grants.map((g) => ({ ...g, scope: null })), sso: { configured: false, provider: null, label: null } });

  it("shows what needs attention, who did not answer, and the first steps for an administrator", async () => {
    hubFixture.current = { hub: { version: "0.1.0" }, apps: ["kubernetes", "monitoring", "email"].map((id) => hubApp(id)), available: [] };
    serve({
      "/api/hub/me": me([{ role: "admin", app: "omnikrux" }, { role: "viewer", app: "monitoring" }]),
      "/api/hub/across/attention": { read_at: new Date().toISOString(), apps: [
        answer("monitoring", [item("r1", { title: "Disk almost full", severity: "critical" }), item("setup")]),
        answer("infra", [], { title: "Cloud", state: "not_answered", why: "Cloud is not responding." }),
      ] },
      "/api/hub/across/agenda": { read_at: new Date().toISOString(), apps: [] },
      "/api/audit": { records: [], next_before: null },
      "/api/hub/people": { users: [{ id: "u1", kind: "sso", name: "Ana", email: null, groups: [], last_seen_at: null }], grants: [] },
      "/api/hub/invites": [],
      "/api/clusters": [{ id: "c1" }],
      "/api/cloud/accounts": [],
      "/api/hub/accounts": { accounts: [] },
    });
    show();
    const attention = await screen.findByRole("region", { name: "Needs attention" });
    expect(await within(attention).findByText("Disk almost full")).toBeTruthy();
    expect(within(attention).getByRole("status").textContent).toBe("1 of 2 apps read, 1 unreachable");
    expect(within(attention).getByText("Cloud is not responding.")).toBeTruthy();
    expect(within(attention).getByRole("link", { name: "Open Disk almost full" }).getAttribute("href")).toBe("#/monitoring/alerts/r1");
    expect(within(attention).queryByText("Item setup")).toBeNull();

    const start = screen.getByRole("region", { name: "Get started" });
    expect(await within(start).findByText("1 of 5 done")).toBeTruthy();
    expect(within(start).getByRole("link", { name: "Set up" }).getAttribute("href")).toBe("#/monitoring/sources");
    fireEvent.click(within(start).getByRole("button", { name: "Hide this list" }));
    expect(screen.queryByRole("region", { name: "Get started" })).toBeNull();
    expect(localStorage.getItem("omnikrux.today.getStarted.hidden")).toBe("1");
  });

  const quiet = { "/api/hub/across/attention": { read_at: new Date().toISOString(), apps: [] }, "/api/hub/across/agenda": { read_at: new Date().toISOString(), apps: [] }, "/api/hub/across/work": { read_at: new Date().toISOString(), apps: [] },
    "/api/audit": { records: [], next_before: null }, "/api/hub/people": { users: [], grants: [] }, "/api/hub/invites": [], "/api/clusters": [], "/api/cloud/accounts": [], "/api/hub/accounts": { accounts: [] } };

  it("says who has each row that can have an owner, and lists mine under My work", async () => {
    serve({ ...quiet, "/api/hub/me": me([]),
      "/api/hub/across/attention": { read_at: new Date().toISOString(), apps: [answer("secops", [
        item("mine", { title: "Mine", can_own: true, owner: { id: "u1", name: "Ana" } }), item("theirs", { title: "Theirs", can_own: true, owner: { id: "u2", name: "Gus Hale" } }),
        item("free", { title: "Free", can_own: true }), item("pod", { title: "Pod" })])] },
      "/api/hub/across/work": { read_at: new Date().toISOString(), apps: [answer("secops", [{ id: "mine", app: "secops", title: "Mine to do", detail: null, due: null, state: "open", mine: true, link: "#/secops/findings/mine" }])] } });
    show();
    const attention = await screen.findByRole("region", { name: "Needs attention" });
    await within(attention).findByText("Mine");
    expect(within(attention).getByText("Owner: me")).toBeTruthy();
    expect(within(attention).getByText("Owner: Gus Hale")).toBeTruthy();
    expect(within(attention).getAllByText("Nobody yet")).toHaveLength(1);
    const work = screen.getByRole("region", { name: "My work" });
    expect((await within(work).findByRole("link", { name: "Mine to do" })).getAttribute("href")).toBe("#/secops/findings/mine");
    expect(within(work).queryByText(/Nothing planned/)).toBeNull();
  });

  it("does not call the week empty when an app could not be read", async () => {
    serve({ ...quiet, "/api/hub/me": me([{ role: "admin", app: "omnikrux" }]),
      "/api/hub/across/agenda": { read_at: new Date().toISOString(), apps: [answer("calendar", [], { state: "not_answered", why: "Calendar is not responding." })] } });
    show();
    expect(await screen.findByText("Nothing planned in the apps that answered.")).toBeTruthy();
    expect(screen.queryByText("Nothing planned for the next 7 days.")).toBeNull();
  });

  const line = (id: string, over = {}) => ({ id, title: `Incident ${id}`, severity: "critical", state: "nobody", since: new Date(Date.now() - 600_000).toISOString(), until: null, who: null, what: null, ...over });

  it("tells everybody the open incidents in one sentence each, with a link only for those who may open them", async () => {
    grantsFixture.current = [];
    serve({ ...quiet, "/api/hub/me": me([]),
      "/api/hub/incidents": { read_at: new Date().toISOString(), state: "answered", items: [line("i1"), line("i2", { state: "taken", who: "Gus Hale" }), line("i3", { state: "fixed", until: new Date().toISOString() })] } });
    show();
    const card = await screen.findByRole("region", { name: "Incidents" });
    expect(within(card).getByText(/Nobody has it yet, critical, open since/)).toBeTruthy();
    expect(within(card).getByText(/Gus Hale is on it/)).toBeTruthy();
    expect(within(card).queryByText(/Incident i3/)).toBeNull();
    expect(within(card).queryByRole("link", { name: /Incident|Nobody|Gus/ })).toBeNull();
    expect(within(card).getByRole("link", { name: "See all" }).getAttribute("href")).toBe("#/incidents");
  });

  it("shows no Incidents card when none is open, when it is off, or when Monitoring does not answer", async () => {
    for (const body of [{ state: "answered", items: [] }, { state: "off", items: [] }, { state: "not_answered", items: [] }, { state: "not_installed", items: [] }]) {
      serve({ ...quiet, "/api/hub/me": me([]), "/api/hub/incidents": { read_at: new Date().toISOString(), ...body } });
      show();
      await screen.findByRole("region", { name: "Needs attention" });
      expect(screen.queryByRole("region", { name: "Incidents" })).toBeNull();
      cleanup();
    }
  });

  it("offers Open an incident on a Kubernetes problem, only with Monitoring running and the right", async () => {
    const pod = item("pod:c1/shop/web-1", { label: "Pod", title: "web-1", detail: "shop, kind-dev", severity: "warning", link: "#kind=pods?cluster=c1&namespace=shop&name=web-1" });
    const apps = (monitoring: boolean) => ({ "/api/hub/across/attention": { read_at: new Date().toISOString(), apps: [answer("kubernetes", [pod]), ...(monitoring ? [answer("monitoring", [])] : [])] } });
    for (const [role, monitoring, shown] of [["operator", true, true], ["viewer", true, false], ["operator", false, false]] as const) {
      grantsFixture.current = [{ app: "monitoring", role, scope: {} }];
      serve({ ...quiet, ...apps(monitoring), "/api/hub/me": me([{ role, app: "monitoring" }]) });
      show();
      await screen.findByText("web-1");
      expect(screen.getByRole("link", { name: "What changed around web-1" }).getAttribute("href")).toMatch(/^#\/changes(\?since=|$)/);
      const open = screen.queryByRole("link", { name: "Open an incident for web-1" });
      expect(Boolean(open)).toBe(shown);
      if (open) expect(parseHash(open.getAttribute("href")!)).toEqual({ app: "monitoring", newIncident: { title: "web-1 (shop, kind-dev)", severity: "warning", link: pod.link } });
      cleanup();
    }
  });

  it("says Fixed only when a check saw it work again", () => {
    const shut = { id: "i1", title: "x", severity: "info" as const, state: "fixed" as const, since: "2026-01-01T00:00:00Z", until: "2026-01-01T00:05:00Z", who: null, what: null };
    expect(incidentWords({ ...shut, recovered: true }, () => "now")).toMatch(/^Fixed/);
    expect(incidentWords(shut, () => "now")).toMatch(/^Closed/);
  });

  it("drops wrong values that come in with the page address", () => {
    for (const q of ["link=javascript:alert(1)", "link=https://evil.example/", "link=%2F%2Fevil.example", "severity=fatal", `title=${"x".repeat(201)}`, "title=%20"]) {
      expect(parseHash(`#/monitoring/incidents?${q}`)).toEqual({ app: "monitoring", newIncident: {} });
    }
  });

  it("offers I am on it on an incident nobody has, for an Operator only, and shows who has it after a 409", async () => {
    const attention = { "/api/hub/across/attention": { read_at: new Date().toISOString(), apps: [
      answer("monitoring", [item("incident:i1", { label: "Incident", title: "Pods crash looping", detail: "Nobody has it yet, kind-dev", link: "#/monitoring/incidents/i1" })]),
    ] } };
    grantsFixture.current = [{ app: "monitoring", role: "viewer", scope: {} }];
    serve({ ...quiet, ...attention, "/api/hub/me": me([{ role: "viewer", app: "monitoring" }]) });
    show();
    await screen.findByText("Pods crash looping");
    expect(screen.queryByRole("button", { name: "I am on it" })).toBeNull();
    cleanup();

    grantsFixture.current = [{ app: "monitoring", role: "operator", scope: {} }];
    const fetch = vi.fn(async (url: string, init?: RequestInit) => {
      if (url.startsWith("/api/monitoring/incidents/i1/take")) return new Response(JSON.stringify({ detail: { code: "taken", message: "Ann Lee has it now.", by: "Ann Lee" } }), { status: 409, headers: { "content-type": "application/json" } });
      const hit = Object.entries({ ...quiet, ...attention, "/api/hub/me": me([{ role: "operator", app: "monitoring" }]) }).find(([prefix]) => url.startsWith(prefix));
      void init;
      return hit ? new Response(JSON.stringify(hit[1]), { status: 200, headers: { "content-type": "application/json" } }) : new Response("{}", { status: 500 });
    });
    vi.stubGlobal("fetch", fetch);
    show();
    fireEvent.click(await screen.findByRole("button", { name: "I am on it" }));
    expect(await screen.findByText("Ann Lee has it now.")).toBeTruthy();
    expect(fetch.mock.calls.filter((c) => String(c[0]).endsWith("/take"))).toHaveLength(1);
  });

  it("with no app installed an administrator is told so, and the only step is to install one", async () => {
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [], available: [] };
    serve({ ...quiet, "/api/hub/me": me([{ role: "admin", app: "omnikrux" }]) });
    show();
    const attention = await screen.findByRole("region", { name: "Needs attention" });
    expect((await within(attention).findByText(/No apps are installed yet/)).textContent).toContain("No apps are installed yet.");
    expect(within(attention).getByRole("link", { name: "Open Apps and versions" }).getAttribute("href")).toBe("#/settings/apps");
    const start = screen.getByRole("region", { name: "Get started" });
    expect(await within(start).findByText("Install your first app")).toBeTruthy();
    expect(within(start).queryByText("Connect a cluster")).toBeNull();
    expect(within(start).getByText("Invite someone")).toBeTruthy();
  });

  it("with only Email and Calendar, Get started leaves out clusters and cloud accounts, and the person with those roles is not told to ask for one", async () => {
    hubFixture.current = { hub: { version: "0.1.0" }, apps: ["email", "calendar"].map((id) => hubApp(id)), available: [] };
    serve({ ...quiet, "/api/hub/me": me([{ role: "admin", app: "omnikrux" }, { role: "viewer", app: "email" }]) });
    show();
    const start = await screen.findByRole("region", { name: "Get started" });
    expect(await within(start).findByText("Connect mail and calendar")).toBeTruthy();
    expect(within(start).queryByText("Connect a cluster")).toBeNull();
    expect(within(start).queryByText("Add a cloud account")).toBeNull();
    expect(within(start).queryByText("Set up Monitoring")).toBeNull();
    expect((await screen.findByText(/report no problems here/)).textContent).toContain("Email");
  });

  it("without the Kubernetes app Get started has no cluster step and the cloud step names only installed apps; with it, both read as before", async () => {
    hubFixture.current = { hub: { version: "0.1.0" }, apps: ["monitoring", "infra"].map((id) => hubApp(id)), available: [] };
    serve({ ...quiet, "/api/hub/me": me([{ role: "admin", app: "omnikrux" }, { role: "viewer", app: "monitoring" }]) });
    show();
    const start = await screen.findByRole("region", { name: "Get started" });
    expect(await within(start).findByText("Add a cloud account")).toBeTruthy();
    expect(within(start).queryByText("Connect a cluster")).toBeNull();
    expect(within(start).getByText(/for Cloud\./)).toBeTruthy();
    cleanup();
    hubFixture.current = { hub: { version: "0.1.0" }, apps: ["kubernetes", "infra"].map((id) => hubApp(id)), available: [] };
    show();
    const again = await screen.findByRole("region", { name: "Get started" });
    expect(await within(again).findByText("Connect a cluster")).toBeTruthy();
    expect(within(again).getByText(/for Cloud and Kubernetes\./)).toBeTruthy();
  });

  it("asks nothing it may not read for someone without OmniKrux roles", async () => {
    const fetch = serve({
      "/api/hub/me": me([{ role: "viewer", app: "monitoring" }]),
      "/api/hub/across/attention": { read_at: new Date().toISOString(), apps: [answer("monitoring", [])] },
      "/api/hub/across/agenda": { read_at: new Date().toISOString(), apps: [] },
    });
    show();
    expect(await screen.findByText("Nothing needs attention right now.")).toBeTruthy();
    expect(screen.getByText("Recent changes are shown to auditors and administrators.")).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Get started" })).toBeNull();
    expect(screen.queryByRole("region", { name: "Team" })).toBeNull();
    expect(fetch.mock.calls.some(([u]) => String(u).startsWith("/api/audit") || String(u).startsWith("/api/hub/people"))).toBe(false);
  });
});

describe("Today for a Viewer on OmniKrux", () => {
  afterEach(() => { cleanup(); vi.unstubAllGlobals(); localStorage.clear(); });
  it("reads the people list but never calls what needs Admin or Auditor", async () => {
    const calls: string[] = [];
    vi.stubGlobal("fetch", vi.fn(async (url: string) => {
      calls.push(String(url));
      const body = url.startsWith("/api/hub/me") ? { setup: "done", user: { id: "u1", kind: "user", name: "Ana", email: null, method: "sso", actor: "Ana" }, grants: [{ role: "viewer", app: "omnikrux", scope: null }], sso: { configured: false } }
        : url.startsWith("/api/hub/people") ? { users: [] } : url.startsWith("/api/hub/across") ? { read_at: new Date().toISOString(), apps: [] } : null;
      return new Response(JSON.stringify(body), { status: body ? 200 : 403, headers: { "content-type": "application/json" } });
    }));
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><TodayView /></QueryClientProvider>);
    expect(await screen.findByText("Recent changes are shown to auditors and administrators.")).toBeTruthy();
    await new Promise((r) => setTimeout(r, 50));
    for (const refused of ["/api/audit", "/api/hub/invites", "/api/hub/accounts"]) expect(calls.some((u) => u.startsWith(refused))).toBe(false);
  });
});

describe("the order of Needs attention", () => {
  it("critical first, a failing pod before an unreachable cluster, the same on every load", () => {
    const k = (ids: string[]) => answer("kubernetes", ids.map((id) => ({ ...item(id), severity: "critical" as const })));
    const other = answer("secops", [{ ...item("s"), severity: "critical" as const }]);
    const a = attentionRows([k(["cluster:x", "pod:a"]), other]).map((r) => r.id);
    const b = attentionRows([other, k(["cluster:x", "pod:a"])]).map((r) => r.id);
    expect(a).toEqual(["pod:a", "s", "cluster:x"]);
    expect(b).toEqual(a);
  });
});

describe("grouping attention by app", () => {
  it("takes one row from each app in turn, so one busy app cannot push the others out, and keeps the true count", () => {
    const rows = attentionRows([
      answer("monitoring", [item("a"), item("b"), item("c"), item("d")]),
      answer("secops", [item("e")]),
      answer("infra", [item("f")]),
    ]);
    const groups = groupByApp(rows, 3);
    expect(groups.map((g) => g.app).sort()).toEqual(["infra", "monitoring", "secops"]);
    expect(groups.find((g) => g.app === "monitoring")!.rows).toHaveLength(1);
    expect(groups.find((g) => g.app === "monitoring")!.total).toBe(4);
    expect(groupByApp(rows).reduce((n, g) => n + g.rows.length, 0)).toBe(6);
  });
});
