import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { SignedIn } from "../../api/session";
import { grantsFixture } from "../../test/grants";
import { bothRunning, hubApp, hubFixture } from "../../test/hubApps";
import { ChecksTab } from "./ChecksTab";
import { NO_CHECKS, daysLeft, stateWords } from "./words";
import type { Check, CheckDetail } from "./api";

const ADDRESS = "https://omni.example.com/ping/abcdefghijklmnopqrstuvwxyzABCDEFGHIJ0123456";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const NOW = Date.now();
const iso = (ms: number) => new Date(NOW + ms).toISOString();
const check = (over: Partial<Check> = {}): Check => ({
  id: "c1", kind: "web", grace_minutes: null, name: "Main site", url: "https://omnikrux.com", url_hidden: false, every_minutes: 5, expect_status: null, expect_text: null,
  cert_days: 14, severity: "critical", paused: false, state: "ok", state_since: iso(-3_600_000), overdue: false, last_at: iso(-60_000),
  last_ok_at: iso(-60_000), last_status: 200, last_ms: 120, last_error: null, cert_ends_at: iso(60 * 86_400_000), created_by: null, ...over,
});
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function setup(role: "viewer" | "operator" | "admin", items: Check[], view: { check?: string } = {}, routes: Record<string, () => Response> = {}) {
  const calls: { method: string; url: string; body: unknown }[] = [];
  grantsFixture.current = [{ app: "monitoring", role, scope: null }];
  vi.stubGlobal("fetch", (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const hit = routes[`${method} ${url}`];
    if (hit) return Promise.resolve(hit());
    if (url === "/api/monitoring/checks") return Promise.resolve(json(items));
    if (url === "/api/monitoring/checks/c1") return Promise.resolve(json({ ...items[0], changes: [{ id: 1, at: iso(-1000), state: "failing", text: "Not answering: The connection was refused" }], incident_id: "i9" } satisfies CheckDetail));
    return Promise.resolve(json({ detail: { code: "not_found", message: "no" } }, 404));
  });
  const write = vi.fn();
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const user = { id: "u1", kind: "user" as const, name: "Gus Hale", email: null, method: "password" as const, actor: "u1" };
  render(<QueryClientProvider client={client}><SignedIn.Provider value={user}><ChecksTab view={{ page: "alerts", tab: "websites", ...view }} write={write} /></SignedIn.Provider></QueryClientProvider>);
  return { calls, write };
}

describe("website words", () => {
  it("says what the check is doing", () => {
    expect(stateWords(check(), NOW)).toBe("Answers");
    expect(stateWords(check({ state: "new", last_at: null }), NOW)).toBe("Not checked yet");
    expect(stateWords(check({ state: "new", last_error: "The connection was refused" }), NOW)).toBe("The first look failed, it is tried again");
    expect(stateWords(check({ paused: true }), NOW)).toBe("Paused");
    expect(stateWords(check({ state: "cert_soon", cert_ends_at: iso(5 * 86_400_000 + 1000) }), NOW)).toBe("Certificate ends in 5 days");
    expect(stateWords(check({ state: "failing" }), NOW)).toMatch(/^Not answering since /);
    expect(stateWords(check({ overdue: true }), NOW)).toMatch(/^Not checked since /);
    expect(daysLeft(null, NOW)).toBeNull();
  });

  it("says a site is down behind another, not down by itself", () => {
    expect(stateWords(check({ state: "failing", behind: "Router" }), NOW)).toBe("Down, behind Router");
  });

  it("says what a job is doing", () => {
    const job = (over: Partial<Check> = {}) => check({ kind: "job", url: "", grace_minutes: 30, every_minutes: 1440, state: "ok", last_at: iso(-5 * 60_000), ...over });
    expect(stateWords(job({ state: "new", last_at: null }), NOW)).toBe("Waiting for the first call");
    expect(stateWords(job(), NOW)).toBe("Called 5 minutes ago");
    expect(stateWords(job({ state: "failing", state_since: iso(-1000) }), NOW)).toMatch(/^Late since /);
    expect(stateWords(job({ state: "failing", last_error: "The job said that it failed" }), NOW)).toBe("The job said that it failed");
    expect(stateWords(job({ paused: true }), NOW)).toBe("Paused");
  });
});

describe("Websites and jobs tab", () => {
  it("invites the first website when there is none", async () => {
    setup("admin", []);
    expect(await screen.findByText(NO_CHECKS)).toBeTruthy();
  });

  it("lists a website with its answer time and certificate", async () => {
    setup("viewer", [check()]);
    expect(await screen.findByText("Main site")).toBeTruthy();
    expect(screen.getByText("Answers")).toBeTruthy();
    expect(screen.getByText(/answered in 120 ms/)).toBeTruthy();
    expect(screen.getByText(/certificate ends in 59 days|certificate ends in 60 days/)).toBeTruthy();
  });

  it("shows a failing and a certificate warning apart", async () => {
    setup("viewer", [check({ state: "failing" }), check({ id: "c2", name: "Shop", state: "cert_soon", cert_ends_at: iso(5 * 86_400_000 + 1000) })]);
    expect(await screen.findByText(/Not answering since/)).toBeTruthy();
    expect(screen.getByText("Certificate ends in 5 days")).toBeTruthy();
  });

  it("keeps adding and changing for an admin", async () => {
    setup("viewer", [check()]);
    await screen.findByText("Main site");
    expect(screen.getByRole("button", { name: "Add" }).getAttribute("aria-disabled")).toBe("true");
  });

  it("adds a website with only a name and an address", async () => {
    const { calls } = setup("admin", [], {}, { "POST /api/monitoring/checks": () => json(check(), 201) });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("button", { name: "Watch a website" }));
    await user.type(screen.getByLabelText("Name"), "Main site");
    await user.type(screen.getByLabelText("Address"), "https://omnikrux.com");
    await user.click(document.querySelector("form button[type=submit]")!);
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ name: "Main site", url: "https://omnikrux.com", every_minutes: 5, cert_days: 14 });
  });

  it("refuses an address that is not http or https before asking the server", async () => {
    const { calls } = setup("admin", []);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("button", { name: "Watch a website" }));
    await user.type(screen.getByLabelText("Name"), "x");
    await user.type(screen.getByLabelText("Address"), "ftp://x");
    await user.click(document.querySelector("form button[type=submit]")!);
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "The address starts with http:// or https://.");
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("names the instructions link when it is not http or https", async () => {
    const { calls } = setup("admin", []);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("button", { name: "Watch a website" }));
    await user.type(screen.getByLabelText("Name"), "x");
    await user.type(screen.getByLabelText("Address"), "https://x.example");
    await user.type(screen.getByLabelText("Instructions link (optional)"), "ftp://wrong.example");
    await user.click(document.querySelector("form button[type=submit]")!);
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "The instructions link starts with http:// or https://.");
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("says the server's words when it refuses an address", async () => {
    setup("admin", [], {}, { "POST /api/monitoring/checks": () => json({ detail: { code: "blocked_address", message: "That address is not allowed." } }, 422) });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("button", { name: "Watch a website" }));
    await user.type(screen.getByLabelText("Name"), "x");
    await user.type(screen.getByLabelText("Address"), "http://169.254.169.254/");
    await user.click(document.querySelector("form button[type=submit]")!);
    expect(await screen.findByText("That address is not allowed.")).toBeTruthy();
  });

  it("shows the changes and the incident, and hides change controls below admin", async () => {
    const { write } = setup("operator", [check({ state: "failing" })], { check: "c1" });
    expect(await screen.findByText(/connection was refused/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Check now" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Remove" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Change" })).toBeNull();
    await userEvent.setup().click(screen.getByText("Open incident"));
    expect(write).toHaveBeenCalledWith({ tab: "incidents", incident: "i9" });
  });

  it("asks before removing", async () => {
    const { calls } = setup("admin", [check()], { check: "c1" }, { "DELETE /api/monitoring/checks/c1": () => new Response(null, { status: 204 }) });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Remove" }));
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
    await user.click(screen.getAllByRole("button", { name: "Remove" })[0]!);
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE")).toBe(true));
  });
});

describe("jobs", () => {
  const job = (over: Partial<Check> = {}) => check({ kind: "job", name: "Backup", url: "", grace_minutes: 30, every_minutes: 1440, last_at: iso(-5 * 60_000), ...over });

  it("asks what to watch before it shows a form", async () => {
    setup("admin", []);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add" }));
    expect(screen.getByRole("button", { name: "Watch a website" })).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Watch a job" }));
    expect(screen.getByRole("form", { name: "Add job" })).toBeTruthy();
    expect(screen.getByLabelText("Wait this long before telling (minutes)")).toHaveProperty("value", "30");
    expect(screen.queryByLabelText("Address")).toBeNull();
  });

  it("makes a job and shows its address once, with the curl lines", async () => {
    const { calls } = setup("admin", [], {}, { "POST /api/monitoring/checks": () => json({ ...job(), changes: [], incident_id: null, ping_url: ADDRESS }, 201) });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("button", { name: "Watch a job" }));
    await user.type(screen.getByLabelText("Name"), "Backup");
    await user.selectOptions(screen.getByLabelText("It runs every"), "1440");
    await user.click(document.querySelector("form button[type=submit]")!);
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ kind: "job", name: "Backup", every_minutes: 1440, grace_minutes: 30 });
    expect(await screen.findByText(/shown only now/)).toBeTruthy();
    expect(screen.getByText(ADDRESS)).toBeTruthy();
    expect(screen.getByText(`curl -fsS -m 10 --retry 5 "${ADDRESS}"`)).toBeTruthy();
    expect(screen.getByText(`curl -fsS -m 10 --retry 5 "${ADDRESS}/fail"`)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "I have saved it" }));
    expect(screen.queryByText(ADDRESS)).toBeNull();
  });

  it("says before the fields that a job needs a saved address, and does not send", async () => {
    const { calls } = setup("admin", [], {}, { "GET /api/hub/address": () => json({ address: null, effective: "http://127.0.0.1:8091", needs_https: false }) });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("button", { name: "Watch a job" }));
    const link = await screen.findByRole("link", { name: /Save the public address in Settings/ });
    expect(link.getAttribute("href")).toBe("#/settings/address");
    await user.type(screen.getByLabelText("Name"), "Backup");
    await user.click(document.querySelector("form button[type=submit]")!);
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("shows no address warning when one is saved", async () => {
    setup("admin", [], {}, { "GET /api/hub/address": () => json({ address: "https://omni.example.com", effective: "https://omni.example.com", needs_https: false }) });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("button", { name: "Watch a job" }));
    await screen.findByRole("form", { name: "Add job" });
    expect(screen.queryByRole("link", { name: /Save the public address/ })).toBeNull();
  });

  it("refuses a job that runs more often than every 5 minutes before asking the server", async () => {
    const { calls } = setup("admin", []);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("button", { name: "Watch a job" }));
    await user.type(screen.getByLabelText("Name"), "x");
    await user.selectOptions(screen.getByLabelText("It runs every"), "own");
    await user.clear(screen.getByLabelText("Minutes between two runs"));
    await user.type(screen.getByLabelText("Minutes between two runs"), "2");
    await user.click(document.querySelector("form button[type=submit]")!);
    expect(await screen.findByRole("alert")).toHaveProperty("textContent", "A job runs every 5 minutes to 5 weeks.");
    expect(calls.some((c) => c.method === "POST")).toBe(false);
  });

  it("lists a job by what it did last, never by an address", async () => {
    setup("viewer", [job(), job({ id: "c2", name: "Report", state: "new", last_at: null }), job({ id: "c3", name: "Sync", state: "failing", state_since: iso(-1000) })]);
    expect(await screen.findByText("Called 5 minutes ago")).toBeTruthy();
    expect(screen.getByText("Waiting for the first call")).toBeTruthy();
    expect(screen.getByText(/^Late since /)).toBeTruthy();
    expect(screen.getAllByText(/Job, runs every day, 30 min to spare/).length).toBe(3);
    expect(document.body.textContent).not.toContain("/ping/");
  });

  it("asks before it makes a new address, then shows it once", async () => {
    const { calls } = setup("admin", [job()], { check: "c1" }, { "POST /api/monitoring/checks/c1/address": () => json({ ...job(), changes: [], incident_id: null, ping_url: ADDRESS }) });
    const user = userEvent.setup();
    expect(screen.queryByRole("button", { name: "Check now" })).toBeNull();
    await user.click(await screen.findByRole("button", { name: "New address" }));
    expect(calls.some((c) => c.method === "POST")).toBe(false);
    expect(screen.getByText(/old address stops working at once/)).toBeTruthy();
    await user.click(screen.getAllByRole("button", { name: "New address" })[0]!);
    expect(await screen.findByText(ADDRESS)).toBeTruthy();
  });
});

describe("Uptime and Kuma import", () => {
  it("shows a month with since, down time and the monthly mail", async () => {
    const row = { id: "c1", name: "Main site", percent: 99.99, down_seconds: 600, planned_seconds: 300, measured_percent: 61.96, since: "2027-05-20", incidents: 1, longest_seconds: 600 };
    const { calls } = setup("operator", [check()], {}, {
      "GET /api/monitoring/checks/uptime?month=2027-01": () => json([row]),
      [`GET /api/monitoring/checks/uptime?month=${new Date().toISOString().slice(0, 7)}`]: () => json([row]),
      "GET /api/monitoring/checks/report": () => json({ on: true, contact_point_id: "cp1", last_sent: "2027-04", last_error: null }),
      "GET /api/monitoring/alerts/contact-points": () => json([{ id: "cp1", name: "Team mail", type: "email", settings: {}, secrets_set: [], summary: "", used_by: [] }]),
      "POST /api/monitoring/checks/report/send": () => json({ on: true, contact_point_id: "cp1", last_sent: "2027-05", last_error: null }),
    });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Uptime" }));
    expect(await screen.findByText(/99\.99 %, since (20 May|May 20), measured 61.96 % of the time, down 10 min, planned 5 min, 1 incident/)).toBeTruthy();
    expect(screen.getByText(/jobs call in/)).toBeTruthy();
    await user.click(await screen.findByRole("button", { name: "Send last month now" }));
    await waitFor(() => expect(calls.some((c) => c.method === "POST" && c.url.endsWith("/report/send"))).toBe(true));
  });

  it("says a website that never answered, not no data", async () => {
    const row = { id: "c1", name: "Main site", percent: null, down_seconds: 0, planned_seconds: 0, measured_percent: 0, since: null, incidents: 1, longest_seconds: 46 };
    const month = new Date().toISOString().slice(0, 7);
    setup("operator", [check()], {}, { [`GET /api/monitoring/checks/uptime?month=${month}`]: () => json([row]) });
    await userEvent.click(await screen.findByRole("button", { name: "Uptime" }));
    expect(await screen.findByText(/^Not measured, 1 incident/)).toBeTruthy();
  });

  it("previews a Kuma file, sends only check fields, and says the interval changed", async () => {
    const kuma = JSON.stringify({ monitorList: { 1: { name: "Shop", type: "http", url: "https://shop.example.com", method: "GET", interval: 20, active: true, basic_auth_pass: "PW-SECRET", telegramBotToken: "TOKEN-SECRET" }, 2: { name: "Ping", type: "ping" } } });
    const { calls } = setup("admin", [], {}, { "POST /api/monitoring/checks/import": () => json({ added: [{ id: "n1", name: "Shop", ping_url: null }], skipped: 0 }, 201) });
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Import from Uptime Kuma" }));
    await user.upload(screen.getByLabelText("Kuma file"), new File([kuma], "kuma.json", { type: "application/json" }));
    expect(await screen.findByText(/Every 20 s becomes every 1 min/)).toBeTruthy();
    expect(screen.getByText(/Type "ping" is not taken over/)).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Import 1" }));
    expect(await screen.findByText("Imported 1 check")).toBeTruthy();
    const sent = calls.find((c) => c.method === "POST" && c.url.endsWith("/import"));
    expect(sent?.body).toEqual({ checks: [{ kind: "web", name: "Shop", url: "https://shop.example.com", every_minutes: 1, severity: "critical", paused: false }] });
    expect(JSON.stringify(calls)).not.toMatch(/SECRET/);
  });
});

describe("The certificate's end date in Calendar", () => {
  const hub = (calendar: boolean) => {
    hubFixture.current = { ...bothRunning(), apps: calendar ? [...bothRunning().apps, hubApp("calendar")] : bothRunning().apps };
    return {
    "GET /api/hub/team": () => json({ people: [{ id: "u-ana", name: "Ana" }] }),
    "POST /api/monitoring/checks": () => json(check(), 201),
    };
  };
  const fill = async (address: string) => {
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Add" }));
    await user.click(screen.getByRole("button", { name: "Watch a website" }));
    await user.type(screen.getByLabelText("Name"), "Shop");
    await user.type(screen.getByLabelText("Address"), address);
    return user;
  };

  it("sends the owner picked for an https address", async () => {
    const { calls } = setup("admin", [], {}, hub(true));
    const user = await fill("https://shop.test");
    await user.selectOptions(await screen.findByLabelText(/end date in Calendar/), "u-ana");
    await user.click(document.querySelector("form button[type=submit]")!);
    await waitFor(() => expect(calls.some((c) => c.method === "POST")).toBe(true));
    expect(calls.find((c) => c.method === "POST")?.body).toMatchObject({ cert_owner_id: "u-ana" });
  });

  it("offers nothing for an http address or when Calendar is not installed", async () => {
    setup("admin", [], {}, hub(false));
    await fill("https://shop.test");
    expect(screen.queryByLabelText(/end date in Calendar/)).toBeNull();
  });

  it("says when the date is not in Calendar yet", async () => {
    setup("admin", [check({ cert_owner_id: "u-ana", cert_calendar: "waiting" })], { check: "c1" }, hub(true));
    expect(await screen.findByText(/not in Calendar yet/)).toBeTruthy();
  });
});
