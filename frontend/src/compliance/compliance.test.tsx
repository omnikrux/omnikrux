import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { grantsFixture } from "../test/grants";
import { hubApp, hubFixture } from "../test/hubApps";
import ComplianceApp from "./ComplianceApp";
import { useChange, useScanRunning } from "./api";
import { RevokeAt } from "./Access";
import { byReview, countedOver, RecordForm } from "./Isms";
import { dueGroup, since, when } from "./Process";
import { controlState, readiness, stateWord } from "./Readiness";
import { decode, itemState } from "./Frameworks";

const library = {
  frameworks: {
    iso27001: { title: "ISO/IEC 27001:2022 Annex A", items: { "5.1": "Security policies", "8.13": "Backups taken and tested" } },
    soc2: { title: "SOC 2 Trust Services Criteria", categories: { security: "Security", availability: "Availability" },
      items: { "CC6.1": { category: "security", title: "Logical access protected" }, "A1.2": { category: "availability", title: "Recovery infrastructure" } } },
  },
  areas: { GOV: "Governance", OPS: "Operations" },
  controls: [
    { id: "GOV-1", area: "GOV", title: "An approved security policy", guidance: "Write the policy and have leadership approve it.", iso: ["5.1"], soc2: [] },
    { id: "OPS-3", area: "OPS", title: "Backups that restore", guidance: "Back up on a schedule and test a restore.", iso: ["8.13"], soc2: ["A1.2"] },
  ],
};

const SCAN = { id: "s-1", started_at: "2026-12-13T09:00:00Z", finished_at: "2026-12-13T09:00:01Z", started_by: "u-ada", unread: null, issues: 2 };
const keep = { kind: "apply", steps: ["Open Settings, Audit."], label: "Keep audit records 400 days", method: "PUT", path: "/api/audit/keep", body: { days: 400 } };
const issue = (over: object) => ({ target: null, severity: "blocker", status: "fail", attest: false, task: null, risk: null, controls: ["OPS-3"], fix: { kind: "task", steps: [] }, ...over });
const scanned = {
  on: false, scan: SCAN, open_blockers: 2,
  issues: [
    issue({ check: "H8", title: "Audit records kept long enough", found: "Audit records are kept 90 days.", fix: keep }),
    issue({ check: "H19", title: "MFA at the identity provider", found: "OmniKrux cannot see this.", attest: true, task: { id: "t-1", check: "H19", target: null, title: "MFA", owner: "Bo", due: "2026-12-27", created_at: SCAN.started_at, created_by: "u-ada", done_at: null, done_by: null, note: null } }),
    issue({ check: "H2", title: "Two-step sign-in", found: "TOTP is optional.", fix: { kind: "switch", steps: [] } }),
  ],
  passed: [{ check: "H9", title: "Audit chain intact", found: "The chain is intact.", controls: ["GOV-1"] }],
  tasks: [], scans: [SCAN],
  risks: [{ id: "r-1", check: "H12", target: null, title: "Secret key from the environment", reason: "Moving next quarter.", owner: "Cy", expires: "2027-03-01", created_at: SCAN.started_at, created_by: "u-ada", ended_at: null, ended_by: null, active: true }],
};
const fresh = { on: null, scan: null, open_blockers: 0, issues: [], passed: [], tasks: [], risks: [], scans: [] };

let status = 200;
let failUrl = ""; // only this address answers 500
let view: object = fresh;
let calls: { method: string; url: string; body?: unknown }[] = [];
let security: object | null = null;
let secops: object | null = null;
let extra: Record<string, unknown> = {};
function answer(method: string, url: string): unknown {
  const key = `${method} ${url.split("?")[0]}`;
  if (key in extra) return extra[key];
  if (url === "/api/hub/team") return { people: [{ id: "u-bo", name: "Bo Builder" }, { id: "u-cy", name: "Cy Coder" }] };
  if (url === "/api/compliance/me/reviews") return [];
  if (url === "/api/compliance/controls") return library;
  if (url === "/api/compliance/process" || (method === "POST" && url === "/api/compliance/scans")) return view;
  if (method === "POST" && url === "/api/compliance/on") return { ...view, on: true };
  if (url === "/api/compliance/scans/s-1") return { ...SCAN, facts: { settings: [{ id: "totp", title: "Two-step sign-in", value: "optional" }], ...(security ? { security } : {}), ...(secops ? { secops } : {}) }, results: [...scanned.issues, { ...scanned.passed[0], target: null, severity: "blocker", status: "pass" }] };
  if (url === "/api/compliance/me") return { policies: [{ id: "access-control", title: "Access control", version: 2, body: "Least access.", accepted: false }], training: [], tasks: [] };
  if (url === "/api/compliance/record-kinds") return [{ id: "risk", title: "Risk register", hint: "Company risks.", controls: ["GOV-1"], fields: [{ name: "title", label: "Risk", type: "text", required: true, choices: [] }, { name: "impact", label: "Impact", type: "choice", required: true, choices: ["low", "high"] }] }];
  if (url === "/api/compliance/records/risk" || url === "/api/compliance/records/soa") return [];
  if (url === "/api/compliance/policies") return { people: 3, counted_over: { list: "signed_in", provider: null, read_at: null, failed_at: null, error: null, group: null, stale: false }, policies: [{ id: "access-control", title: "Access control", controls: ["OPS-3"], accepted_by_people: true, draft: "Least access.", owner: null, review_due: null, version: 1, published_at: SCAN.started_at, published_by: "u-ada", unpublished: false, accepted: 2 }] };
  if (url === "/api/compliance/frameworks") return [];
  if (url === "/api/compliance/me/channel") return { known: true, channel: null };
  if (url === "/api/compliance/evidence") return [{ id: "e-1", name: "restore-test.pdf", size: 10, sha256: "ab", controls: ["OPS-3"], note: null, evidence_date: "2026-11-02", added_at: SCAN.started_at, added_by: "Ada" }];
  return {};
}
beforeEach(() => {
  status = 200; failUrl = ""; view = fresh; calls = []; security = null; secops = null; extra = {};
  grantsFixture.current = [{ app: "compliance", role: "admin", scope: {} }];
  hubFixture.current = { hub: { version: "0.1.0" }, apps: ["compliance", "infra", "secops", "kubernetes"].map((id) => hubApp(id)), available: [] };
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const ok = status < 300 && !(failUrl && url.startsWith(failUrl));
    return { ok, status: ok ? 200 : status, json: async () => (ok ? answer(method, url) : { detail: "down" }) } as Response;
  }));
  location.hash = "#/compliance/controls";
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const show = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><ComplianceApp /></QueryClientProvider>);

describe("Controls", () => {
  it("lists every control by area with its framework ids", async () => {
    show();
    expect(await screen.findByText("An approved security policy")).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Governance/ })).toBeTruthy();
    expect(screen.getByText("A.8.13")).toBeTruthy();
    expect(screen.getByText("A1.2")).toBeTruthy();
    expect(screen.getByText("2 controls")).toBeTruthy();
  });

  it("switches to the ISO view and shows which control covers each id", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: "ISO 27001" }));
    expect(screen.getByRole("button", { name: "ISO 27001" }).getAttribute("aria-pressed")).toBe("true");
    expect(screen.getByRole("heading", { name: /Organisation/ })).toBeTruthy();
    expect(screen.getByRole("link", { name: "OPS-3" }).getAttribute("href")).toBe("#/compliance/controls/OPS-3");
    expect(screen.getByText("2 Annex A controls")).toBeTruthy();
  });

  it("finds by id or words, and says when nothing matches", async () => {
    show();
    fireEvent.change(await screen.findByRole("searchbox"), { target: { value: "restore" } });
    expect(screen.queryByText("An approved security policy")).toBeNull();
    expect(screen.getByText("1 of 2 controls")).toBeTruthy();
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "zzz" } });
    expect(screen.getByText(/Nothing matches/)).toBeTruthy();
  });

  it("does not say no scan has run when the scan results could not be read", async () => {
    failUrl = "/api/compliance/process";
    location.hash = "#/compliance/controls/OPS-3";
    show();
    expect(await screen.findByText("The scan results could not be loaded")).toBeTruthy();
    expect(screen.queryByText(/No scan has run yet/)).toBeNull();
  });

  it("opens one control from the hash", async () => {
    location.hash = "#/compliance/controls/OPS-3";
    show();
    expect(await screen.findByRole("heading", { name: "Backups that restore" })).toBeTruthy();
    expect(screen.getByText("Back up on a schedule and test a restore.")).toBeTruthy();
    expect(screen.getByText("Recovery infrastructure")).toBeTruthy();
    expect((await screen.findAllByText(/No scan has run yet/)).length).toBeGreaterThan(0);
    act(() => { location.hash = "#/compliance/controls/NOPE-1"; dispatchEvent(new HashChangeEvent("hashchange")); });
    expect(screen.getByText("There is no control NOPE-1")).toBeTruthy();
  });

  it("opens a control from the singular address too", async () => {
    location.hash = "#/compliance/control/OPS-3";
    show();
    expect(await screen.findByRole("heading", { name: "Backups that restore" })).toBeTruthy();
  });

  it("shows the error with a retry when the library cannot load", async () => {
    status = 503;
    show();
    expect(await screen.findByRole("alert")).toBeTruthy();
    status = 200;
    fireEvent.click(screen.getByRole("button", { name: "Try again" }));
    expect(await screen.findByText("An approved security policy")).toBeTruthy();
  });
});

const sent = (method: string, url: string) => calls.filter(c => c.method === method && c.url === url);
const go = (hash: string) => { location.hash = hash; };
// A title shows in Do next and again in the results below it: the results come last.
const last = async (title: string) => (await screen.findAllByText(title)).at(-1)!;
const runScan = async (opener = "Run the scan") => { fireEvent.click(await screen.findByRole("button", { name: opener })); fireEvent.click(await screen.findByRole("button", { name: "Start the scan" })); };

describe("The process", () => {
  it("says what it checks, what it changes, what stays the company's work, and who certifies, in the scan window", async () => {
    go("#/compliance");
    show();
    expect(await screen.findByText("Nothing has been checked yet.")).toBeTruthy();
    expect(screen.queryByText("What it checks")).toBeNull(); // the explaining text is in the window, not on the page
    fireEvent.click(screen.getByRole("button", { name: "Run the scan" }));
    for (const h of ["What it checks", "What it changes", "What stays your company’s work"]) expect(screen.getByText(h)).toBeTruthy();
    expect(within(screen.getByRole("dialog")).getByText(/Only an accredited auditor certifies a company/)).toBeTruthy();
    expect(sent("POST", "/api/compliance/scans")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
    expect(screen.queryByText("What it changes")).toBeNull();
  });

  it("runs the scan for an admin and groups what it found", async () => {
    go("#/compliance");
    show();
    view = scanned;
    await runScan();
    expect(await screen.findByRole("heading", { name: "2 issues block compliance mode." })).toBeTruthy();
    expect(sent("POST", "/api/compliance/scans")).toHaveLength(1);
    expect(screen.getByRole("heading", { name: /Blocks compliance mode/ })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Set when compliance mode is turned on/ })).toBeTruthy();
    expect(screen.getByText("Owner Bo, due " + new Date("2026-12-27T00:00:00").toLocaleDateString(undefined, { dateStyle: "medium" }))).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Passed/ })).toBeTruthy();
    expect(screen.getByRole("link", { name: /No issues|2 issues/ }).getAttribute("href")).toBe("#/compliance/scans/s-1");
  });

  it("counts a framework item as met only when a scan check covers it and all such checks passed", () => {
    // GOV-1 passed (5.1 met); OPS-3 fails (8.13, A1.2 not met); CC6.1 has no check, so it is unchecked and never met.
    const r = readiness(scanned as never, library as never);
    expect(r.iso).toEqual({ met: 1, total: 2, unchecked: 0, pct: 50 });
    expect(r.soc2).toEqual({ met: 0, total: 2, unchecked: 1, pct: 0 });
    const all = readiness({ ...scanned, issues: [], passed: [{ check: "H9", title: "x", found: "", controls: ["GOV-1", "OPS-3"] }] } as never, library as never);
    expect(all.iso.pct).toBe(100);
    expect(all.soc2).toMatchObject({ met: 1, unchecked: 1, pct: 50 });
    // 29 of 50 must read 58, not 57 (floating point)
    const ids = Array.from({ length: 50 }, (_, i) => "X" + i);
    const lib = { ...library, frameworks: { ...library.frameworks, iso27001: { ...library.frameworks.iso27001, items: Object.fromEntries(ids.map(i => [i, i])) } },
      controls: ids.map((i, n) => ({ id: "C" + n, area: "GOV", title: i, guidance: "", iso: [i], soc2: [] })) };
    const v = { ...scanned, issues: [], passed: ids.slice(0, 29).map((_, n) => ({ check: "H" + n, title: "x", found: "", controls: ["C" + n] })) };
    expect(readiness(v as never, lib as never).iso.pct).toBe(58);
  });

  it("shows Not scanned yet with no ring and no number before any scan", async () => {
    go("#/compliance");
    show();
    expect(await screen.findAllByText("Not scanned yet")).toHaveLength(2);
    expect(screen.queryByText(/%/)).toBeNull();
    expect(screen.getByText(/Nothing is due/)).toBeTruthy();
  });

  it("shows readiness cards and the next actions after a scan, urgent findings first", async () => {
    view = scanned;
    go("#/compliance");
    show();
    await screen.findByText("50%");
    const iso = screen.getByRole("group", { name: /ISO/ });
    expect(iso.textContent).toMatch(/1 of 2 Annex A controls met/);
    expect(screen.getByRole("group", { name: /SOC 2/ }).textContent).toMatch(/1 not covered by a scan check yet/);
    const steps = screen.getAllByRole("button", { name: /^Steps/ });
    expect(steps.length).toBeLessThanOrEqual(3);
    expect(steps[0].getAttribute("aria-label")).toMatch(/Audit records kept long enough/);
    expect(screen.getByRole("button", { name: /Show all 3 below/ })).toBeTruthy();
    expect(screen.getByText(/already in Do next above/)).toBeTruthy();
  });

  it("hides the scan from a person who is not an admin", async () => {
    grantsFixture.current = [{ app: "compliance", role: "viewer", scope: {} }];
    go("#/compliance");
    show();
    expect(await screen.findByText(/Nothing has been checked yet/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Run the scan" }).getAttribute("aria-disabled")).toBe("true");
    expect(screen.getByText("Needs Admin on Compliance.")).toBeTruthy();
  });

  it("applies a fix through the hub's own setting, then scans again", async () => {
    view = scanned;
    go("#/compliance");
    show();
    fireEvent.click(await last("Audit records kept long enough"));
    fireEvent.click(screen.getByRole("button", { name: "Keep audit records 400 days…" }));
    expect(sent("PUT", "/api/audit/keep")).toHaveLength(0); // shown first, applied on the second click
    fireEvent.click(screen.getByRole("button", { name: "Apply" }));
    await vi.waitFor(() => expect(sent("POST", "/api/compliance/scans")).toHaveLength(1));
    expect(sent("PUT", "/api/audit/keep")[0].body).toEqual({ days: 400 });
  });

  it("accepts an issue as a risk with a reason, an owner and an end date", async () => {
    view = scanned;
    go("#/compliance");
    show();
    fireEvent.click(await last("Audit records kept long enough"));
    fireEvent.click(screen.getAllByRole("button", { name: /^Accept as a risk: Audit records kept long enough/ })[0]);
    const form = screen.getByRole("form", { name: "Accept as a risk" });
    fireEvent.change(form.querySelector("textarea")!, { target: { value: "Legal keeps a copy." } });
    fireEvent.change(await within(form).findByRole("combobox"), { target: { value: "u-cy" } });
    fireEvent.submit(form);
    await vi.waitFor(() => expect(sent("POST", "/api/compliance/risks")).toHaveLength(1));
    expect(sent("POST", "/api/compliance/risks")[0].body).toMatchObject({ check: "H8", target: null, reason: "Legal keeps a copy.", owner_id: "u-cy" });
  });

  it("attests a check OmniKrux cannot see", async () => {
    view = scanned;
    go("#/compliance");
    show();
    fireEvent.click(await last("MFA at the identity provider"));
    const form = screen.getByRole("form", { name: "Attest" });
    fireEvent.change(form.querySelector("textarea")!, { target: { value: "IdP policy screenshot in the wiki." } });
    fireEvent.submit(form);
    await vi.waitFor(() => expect(sent("POST", "/api/compliance/tasks/t-1/attest")[0]?.body).toEqual({ note: "IdP policy screenshot in the wiki." }));
  });

  it("lists the risk register and ends a risk", async () => {
    view = scanned;
    go("#/compliance/risks");
    show();
    expect(await screen.findByText("Moving next quarter.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "End" }));
    expect(sent("POST", "/api/compliance/risks/r-1/end")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "End it" }));
    await vi.waitFor(() => expect(sent("POST", "/api/compliance/risks/r-1/end")).toHaveLength(1));
  });

  it("rates a risk with a chip, lists High first and says when a date is past", async () => {
    const mk = (id: string, title: string, likelihood: string, impact: string, more: Record<string, string> = {}) => ({ id, updated_at: SCAN.started_at, fields: { title, likelihood, impact, status: "open", owner: "Sam", treatment: "reduce", ...more } });
    extra["GET /api/compliance/records/risk"] = [mk("k-1", "Small thing", "low", "low"), mk("k-2", "Lost laptop", "medium", "high", { due: "2020-01-01" })];
    go("#/compliance/risks");
    show();
    const titles = (await screen.findAllByText(/Small thing|Lost laptop/)).map(n => n.textContent);
    expect(titles).toEqual(["Lost laptop", "Small thing"]);
    expect(screen.getAllByTitle("Likelihood times impact").map(n => n.textContent)).toEqual(["High", "Low"]);
    expect(screen.getByText("(overdue)")).toBeTruthy();
  });

  it("shows one scan as kept evidence", async () => {
    go("#/compliance/scans/s-1");
    show();
    expect(await screen.findByText("What OmniKrux said about itself")).toBeTruthy();
    expect(screen.getByText("optional")).toBeTruthy();
    expect(screen.getAllByText("Passed").length).toBeGreaterThan(0);
  });

  it("shows the latest results on a control's evidence card", async () => {
    view = scanned;
    go("#/compliance/controls/OPS-3");
    show();
    expect(await last("Audit records kept long enough")).toBeTruthy();
    expect(screen.getAllByRole("link", { name: /scan of/ })[0].getAttribute("href")).toBe("#/compliance/scans/s-1");
  });

  it("turns compliance mode on once nothing blocks it, after saying what it sets", async () => {
    view = { ...scanned, open_blockers: 0, issues: [scanned.issues[2]] };
    go("#/compliance");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Turn compliance mode on" }));
    expect(screen.getByText(/idle sessions end after 30 minutes/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Turn it on" }));
    await vi.waitFor(() => expect(sent("POST", "/api/compliance/on")).toHaveLength(1));
    expect(await screen.findByText(/Compliance mode is on\./)).toBeTruthy();
  });

  it("offers turning on to nobody while a blocker is open, and only an admin may", async () => {
    view = scanned;
    go("#/compliance");
    show();
    await last("Audit records kept long enough");
    expect(screen.queryByRole("button", { name: "Turn compliance mode on" })).toBeNull();
    cleanup();
    grantsFixture.current = [{ app: "compliance", role: "operator", scope: {} }];
    view = { ...scanned, open_blockers: 0, issues: [] };
    show();
    expect(await screen.findByText("An admin of Compliance can now turn compliance mode on.")).toBeTruthy();
  });

  it("says when a scan fails", async () => {
    go("#/compliance");
    show();
    await screen.findByText("Nothing has been checked yet.");
    status = 403;
    await runScan();
    expect((await screen.findAllByRole("alert"))[0].textContent).toContain("down");
  });
});

describe("scan progress", () => {
  it("does not show an earlier run's progress while the new scan starts", async () => {
    vi.stubGlobal("fetch", vi.fn(() => new Promise(() => {}))); // the new run's first answer has not come
    const client = new QueryClient();
    client.setQueryData(["compliance", "process", "running"], { started_at: "2026-12-13T08:00:00Z", done: 3, total: 4, reading: ["x"] });
    const wrap = ({ children }: { children: ReactNode }) => <QueryClientProvider client={client}>{children}</QueryClientProvider>;
    const { result, rerender } = renderHook(({ on }) => useScanRunning(on), { wrapper: wrap, initialProps: { on: false } });
    rerender({ on: true });
    expect(result.current.data).toBeUndefined();
  });
});

describe("ISMS core", () => {
  it("shows a Member only their own tasks, and accepts a version", async () => {
    grantsFixture.current = [{ app: "compliance", role: "member", scope: {} }];
    show();
    expect(await screen.findByText("Access control")).toBeTruthy();
    expect(screen.queryByRole("navigation")).toBeNull();
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "I have read this and accept it", hidden: true })); });
    expect(calls.find(c => c.url === "/api/compliance/me/accept")?.body).toEqual({ item: "access-control", version: 2 });
    expect(calls.some(c => c.url === "/api/compliance/controls")).toBe(false);
  });

  it("calls an unanswered Applicability row Not answered, in the chip and the filter", async () => {
    extra["GET /api/compliance/record-kinds"] = [{ id: "soa", title: "Applicability", hint: "", controls: [], fields: [] }];
    location.hash = "#/compliance/soa";
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Not answered" }));
    expect((await screen.findAllByText("Not answered")).length).toBeGreaterThan(1);
    expect(screen.queryByRole("button", { name: "Open" })).toBeNull();
  });

  it("adds a record with the fields of its kind", async () => {
    location.hash = "#/compliance/risks";
    show();
    fireEvent.change(await screen.findByLabelText("Risk"), { target: { value: "Lost laptop" } });
    fireEvent.change(screen.getByLabelText("Impact"), { target: { value: "high" } });
    await act(async () => { fireEvent.submit(screen.getByRole("form", { name: "Add to Risk register" })); });
    expect(calls.find(c => c.method === "POST")?.body).toEqual({ fields: { title: "Lost laptop", impact: "high" } });
  });

  it("counts acceptance over people who have signed in, and publishes only saved text", async () => {
    location.hash = "#/compliance/policies";
    show();
    expect(await screen.findByText("Accepted by 2 of 3 people")).toBeTruthy();
    expect(screen.getByText(/people who have signed in/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Publish", hidden: true })).toBeNull();
  });

  it("names the directory list with its read time, and an old or failed read as such", () => {
    const read = { list: "directory" as const, provider: "entra", read_at: "2026-12-10T08:00:00+00:00", failed_at: null, error: null, group: null, stale: false };
    expect(countedOver(read)).toBe(`Acceptance is counted over everyone active in the sign-in directory, as read ${when(read.read_at)}.`);
    const failed = { ...read, group: "Staff", stale: true, failed_at: "2026-12-13T08:00:00+00:00", error: "The directory answered 401." };
    expect(countedOver(failed)).toBe(`Acceptance is counted over the active members of Staff in the sign-in directory, as read ${when(read.read_at)}. That read is more than two days old. The directory read at ${when(failed.failed_at)} failed: The directory answered 401.`);
    expect(countedOver({ ...failed, list: "signed_in", read_at: null })).toMatch(/^Acceptance is counted over the people who have signed in\. The directory read at .* failed/);
    expect(countedOver(null)).toMatch(/can't be read just now/);
  });
  it("keeps typed text through a refresh and a 409, and both choices ask first", async () => {
    const kind = { id: "risks", title: "Risk register", hint: "", controls: [], fields: [{ name: "title", label: "Risk", type: "text", required: true }] } as never;
    const rec = (v: string, title: string) => ({ id: "r1", kind: "risks", version: v, fields: { title }, created_at: "1", created_by: "a", updated_at: v, updated_by: "a" });
    const puts: { version: string; title: string }[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
      const b = JSON.parse(String(init?.body));
      puts.push({ version: b.version, title: b.fields.title });
      return b.version === "v2" ? new Response(JSON.stringify(rec("v3", b.fields.title)), { status: 200 })
        : new Response(JSON.stringify({ detail: { code: "changed", message: "This was changed by someone else since you opened it." } }), { status: 409 });
    }));
    const ui = (r: ReturnType<typeof rec>) => <QueryClientProvider client={new QueryClient()}><RecordForm kind={kind} record={r} /></QueryClientProvider>;
    const { rerender } = render(ui(rec("v1", "Old")));
    fireEvent.change(screen.getByLabelText("Risk"), { target: { value: "Mine" } });
    rerender(ui(rec("v2", "Theirs")));
    expect((screen.getByLabelText("Risk") as HTMLInputElement).value).toBe("Mine");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    const notice = await screen.findByText(/changed by someone else/);
    expect(puts).toEqual([{ version: "v1", title: "Mine" }]); // the stamp it was opened from, not the refreshed one
    expect(document.activeElement).toBe(notice.closest("[role=alert]"));
    expect((screen.getByLabelText("Risk") as HTMLInputElement).value).toBe("Mine");
    fireEvent.click(screen.getByRole("button", { name: "Save mine over it" }));
    expect(puts.length).toBe(1); // asks first
    fireEvent.click(screen.getByRole("button", { name: "Save mine" }));
    await screen.findByText("Saved.");
    expect(puts[1]).toEqual({ version: "v2", title: "Mine" });
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Risk")));
  });
  it("a supplier whose next review is before the last review is not sent", () => {
    const kind = { id: "supplier", title: "Supplier register", hint: "", controls: [], fields: [{ name: "title", label: "Supplier", type: "text", required: true }, { name: "reviewed", label: "Last reviewed", type: "date" }, { name: "review_due", label: "Next review", type: "date" }] } as never;
    const fetchMock = vi.fn();
    vi.stubGlobal("fetch", fetchMock);
    render(<QueryClientProvider client={new QueryClient()}><RecordForm kind={kind} /></QueryClientProvider>);
    fireEvent.change(screen.getByLabelText("Supplier"), { target: { value: "Acme" } });
    fireEvent.change(screen.getByLabelText("Last reviewed"), { target: { value: "2030-01-10" } });
    fireEvent.change(screen.getByLabelText("Next review"), { target: { value: "2030-01-02" } });
    fireEvent.submit(screen.getByRole("form", { name: "Add to Supplier register" }));
    expect(screen.getByRole("alert").textContent).toMatch(/can't be before the last review/);
    expect(fetchMock).not.toHaveBeenCalled();
  });
  it("a record deleted by someone else keeps the typed text on screen and cannot be saved", () => {
    const kind = { id: "risks", title: "Risk register", hint: "", controls: [], fields: [{ name: "title", label: "Risk", type: "text", required: true }] } as never;
    const rec = { id: "r1", kind: "risks", version: "v1", fields: { title: "Old" }, created_at: "1", created_by: "a", updated_at: "1", updated_by: "a" };
    const ui = (gone: boolean) => <QueryClientProvider client={new QueryClient()}><RecordForm kind={kind} record={rec} gone={gone} /></QueryClientProvider>;
    const { rerender } = render(ui(false));
    fireEvent.change(screen.getByLabelText("Risk"), { target: { value: "Mine" } });
    rerender(ui(true));
    expect(screen.getByText("This was deleted by someone else. Your text is still here, copy it if you need it.")).toBeTruthy();
    expect((screen.getByLabelText("Risk") as HTMLInputElement).value).toBe("Mine");
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
  });
  it("says a removed grant is removed, with no button, also after a reload", () => {
    const row = { area: "omnikrux", key: "k", subject: { kind: "User", name: "Bo" }, what: "Admin", revoke: { kind: "omnikrux", grant: "g1" }, removed: true } as never;
    render(<QueryClientProvider client={new QueryClient()}><RevokeAt row={row} /></QueryClientProvider>);
    expect(screen.getByText("Removed in OmniKrux. The next scan shows it gone.")).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Remove grant/ })).toBeNull();
    expect(document.activeElement).toBe(document.body);
  });
  it("loads the saved one after a 409 once confirmed", async () => {
    const kind = { id: "risks", title: "Risk register", hint: "", controls: [], fields: [{ name: "title", label: "Risk", type: "text", required: true }] } as never;
    const rec = (v: string, title: string) => ({ id: "r1", kind: "risks", version: v, fields: { title }, created_at: "1", created_by: "a", updated_at: v, updated_by: "a" });
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: { code: "changed", message: "x" } }), { status: 409 })));
    const ui = (r: ReturnType<typeof rec>) => <QueryClientProvider client={new QueryClient()}><RecordForm kind={kind} record={r} /></QueryClientProvider>;
    const { rerender } = render(ui(rec("v1", "Old")));
    fireEvent.change(screen.getByLabelText("Risk"), { target: { value: "Mine" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText(/changed by someone else/);
    rerender(ui(rec("v2", "Theirs")));
    fireEvent.click(screen.getByRole("button", { name: "Load the saved one" }));
    fireEvent.click(screen.getByRole("button", { name: "Load it" }));
    expect((screen.getByLabelText("Risk") as HTMLInputElement).value).toBe("Theirs");
    expect(screen.queryByText(/changed by someone else/)).toBeNull();
  });
  it("never writes over an answer that appeared after a form opened with none", async () => {
    const kind = { id: "soa", title: "Applicability", hint: "", controls: [], fields: [{ name: "note", label: "Note", type: "text", required: false }] } as never;
    const sent: unknown[] = [];
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => { sent.push(JSON.parse(String(init?.body)).version); return new Response(JSON.stringify({ detail: { code: "changed", message: "x" } }), { status: 409 }); }));
    const ui = (r?: { id: string; kind: string; version: string; fields: Record<string, string>; created_at: string; created_by: string; updated_at: string; updated_by: string }) => <QueryClientProvider client={new QueryClient()}><RecordForm kind={kind} record={r} /></QueryClientProvider>;
    const { rerender } = render(ui());
    fireEvent.change(screen.getByLabelText("Note"), { target: { value: "Mine" } });
    rerender(ui({ id: "r9", kind: "soa", version: "v1", fields: { note: "Theirs" }, created_at: "1", created_by: "a", updated_at: "1", updated_by: "a" }));
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await screen.findByText(/changed by someone else/);
    expect(sent).toEqual([""]);
    expect((screen.getByLabelText("Note") as HTMLInputElement).value).toBe("Mine");
  });
});

const at =(days: number) => new Date(Date.now() + days * 86_400_000).toISOString();
const vuln = { namespace: "shop", workload: "ReplicaSet/web", container: "app", image: "docker.io/shop:1.2", updated: at(0),
  counts: { critical: 2, high: 1, medium: 0, low: 0 }, top: [{ id: "CVE-2026-1", severity: "CRITICAL", package: "openssl", installed: "3.0.1", fixed: "3.0.9", published: "2026-10-01T00:00:00Z" }] };
const prod = {
  name: "prod", read_at: at(0),
  trivy: { installed: true, newest: at(0), vulnerabilities: { reports: 4, critical: 2, high: 1, items: [vuln], truncated: false },
    config: { items: [{ namespace: "shop", workload: "Deployment/web", container: null, updated: at(0), failed: [{ id: "KSV017", title: "Privileged container", severity: "HIGH" }] }], truncated: false, scanned: 9 },
    secrets: { items: [], truncated: false, scanned: 4 } },
  certificates: { tls: { items: [
    { namespace: "shop", name: "old-tls", certificate: null, subject: "old.example", issuer: "Shop CA", dns: [], not_after: at(-3) },
    { namespace: "shop", name: "web-tls", certificate: null, subject: "shop.example", issuer: "Shop CA", dns: [], not_after: at(10.5) },
  ], truncated: false }, cert_manager: { installed: false } },
  secrets: { count: 7, credentials: 1, truncated: false, items: [{ namespace: "shop", name: "db-password", type: "Opaque", created: at(-500), service_account: null }] },
};

describe("Security", () => {
  beforeEach(() => { view = scanned; });

  it("shows each cluster's vulnerabilities, and a cluster without Trivy, an old read or no answer as such", async () => {
    security = { clusters: { c1: prod, c2: { ...prod, name: "test", read_at: at(-3), trivy: { installed: false } }, c3: { name: "edge", error: "Kubernetes is not responding." }, c4: { ...prod, name: "stale", trivy: { ...prod.trivy, newest: at(-5), vulnerabilities: { reports: 0, critical: 0, high: 0, items: [], truncated: false }, config: { items: [], truncated: false } } } }, cloud: null };
    go("#/compliance/vulnerabilities");
    show();
    expect(await screen.findByRole("heading", { name: "prod" })).toBeTruthy();
    expect(screen.getByText("docker.io/shop:1.2")).toBeTruthy();
    expect(screen.getByText("2 critical")).toBeTruthy();
    expect(screen.getByText(/openssl 3\.0\.1, fixed in 3\.0\.9/)).toBeTruthy();
    expect(screen.getByText(/KSV017 Privileged container/)).toBeTruthy();
    expect(screen.getByText(/shop\/Deployment\/web/)).toBeTruthy();
    expect(screen.getByText("Trivy Operator is not installed in this cluster")).toBeTruthy();
    expect(screen.getByText("Read 3 days ago, not current")).toBeTruthy();
    expect(screen.getByText("Did not answer")).toBeTruthy();
    expect(screen.getAllByText("Reports not current")).toHaveLength(1); // only the stale cluster
    expect(screen.getByText("This cluster could not be read. Nothing from it is current.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Vulnerabilities" }).getAttribute("aria-current")).toBe("page");
  });

  it("orders certificates by expiry and flags old credentials", async () => {
    security = { clusters: { c1: prod }, cloud: null };
    go("#/compliance/certificates");
    show();
    expect(await screen.findByText("Expired")).toBeTruthy();
    expect(screen.getByText("10 days left")).toBeTruthy();
    const names = screen.getAllByText(/^shop\/(old|web)-tls$/).map(e => e.textContent);
    expect(names).toEqual(["shop/old-tls", "shop/web-tls"]);
    expect(screen.getByText(/cert-manager is not installed/)).toBeTruthy();
    act(() => { go("#/compliance/secrets"); dispatchEvent(new HashChangeEvent("hashchange")); });
    expect(await screen.findByText("shop/db-password")).toBeTruthy();
    expect(screen.getByText("Over a year")).toBeTruthy();
    expect(screen.getByText(/7 Secrets, 1 of them hold a credential/)).toBeTruthy();
  });

  it("shows the Cloud grade as the Cloud app gave it, or says no account is connected", async () => {
    security = { clusters: {}, cloud: null };
    go("#/compliance/cloud");
    const { unmount } = show();
    expect(await screen.findByText("No Cloud account is connected")).toBeTruthy();
    unmount();
    security = { clusters: {}, cloud: { truncated: false, accounts: [{ id: "a1", name: "Shop AWS", provider: "aws", graded_at: at(0), updated_at: at(0), error: null, score: 72, letter: "C", open: 1,
      findings: [{ rule: "s3_public", title: "Bucket is public", severity: "high", resource: "logs", type: "s3_bucket", region: "eu-west-1", found_at: at(-1) }] }] } };
    show();
    expect(await screen.findByText("Bucket is public")).toBeTruthy();
    expect(screen.getByText("Security C, 72 of 100")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open in Cloud" }).getAttribute("href")).toBe("#/infra/grade");
  });

  it("says nothing was read before the first scan", async () => {
    view = fresh;
    go("#/compliance/secrets");
    show();
    expect(await screen.findByText("Nothing has been read yet")).toBeTruthy();
  });
});

describe("Access", () => {
  const READ = new Date(Date.now() - 3600_000).toISOString();
  const row = (over: object) => ({ area: "omnikrux", subject: { kind: "User", name: "ana" }, person: "d:ana", match: "directory id", service: false, owner: null, flags: null, ...over });
  const grant = row({ key: "g:g-1", what: "Operator on kubernetes", revoke: { kind: "omnikrux", grant: "g-1" } });
  const binding = row({ area: "cluster:c1", key: "b:rb", subject: { kind: "User", name: "oidc:ana@shop.io", id: "User:oidc:ana@shop.io" }, what: "ClusterRole edit in shop, through RoleBinding ana-edit", match: "email",
    flags: ["secrets"], revoke: { kind: "kubernetes", cluster: "c1", resource: "rolebindings.rbac.authorization.k8s.io", namespace: "shop", name: "ana-edit" } });
  const loose = row({ area: "cluster:c1", key: "b:x", subject: { kind: "User", name: "ci-bot", id: "User:ci-bot" }, what: "ClusterRole view", person: null, match: null,
    revoke: { kind: "kubernetes", cluster: "c1", resource: "clusterrolebindings.rbac.authorization.k8s.io", namespace: null, name: "ci", uid: "u-ci" } });
  const leaver = row({ key: "g:g-2", person: "d:bo", subject: { kind: "User", name: "bo" }, what: "Viewer on monitoring", revoke: { kind: "omnikrux", grant: "g-2" } });
  const reach = {
    read_at: READ, stale: false, leavers: ["d:bo"],
    directory: { provider: "Google Workspace", read_at: READ, error: null, stale: false },
    areas: [{ id: "omnikrux", kind: "omnikrux", name: "OmniKrux", error: null, truncated: false }, { id: "cluster:c1", kind: "cluster", name: "prod", error: null, truncated: true, prefix: "oidc:" },
      { id: "cloud:a1", kind: "cloud", name: "Shop Azure", provider: "azure", error: "IAM not read yet for this provider.", truncated: false, iam: false }],
    people: [{ key: "d:ana", name: "Ana", email: "ana@shop.io", status: "active", break_glass: false, marked: null, rows: [grant, binding] },
      { key: "d:bo", name: "Bo", email: "bo@shop.io", status: "disabled", break_glass: false, marked: null, rows: [leaver] }],
    unmatched: [loose], services: [],
  };
  const open = { id: "r-1", area: "omnikrux", area_name: "OmniKrux", reviewer: "ana@shop.io", started_at: READ, started_by: "u-ada", closed_at: null, cancelled: false, items: 2, decided: 0, removed: 0, gone: 0 };
  const item = (key: string, r: object, over: object = {}) => ({ key, row: r, decision: null, reason: null, decided_at: null, decided_by: null, gone_at: null, decider: null, mine: true, ...over });
  beforeEach(() => { extra = { "GET /api/compliance/access": reach }; });

  it("shows each person with what they reach, what was read, and a cut list as cut", async () => {
    location.hash = "#/compliance/access";
    show();
    expect(await screen.findByText("Ana")).toBeTruthy();
    expect(screen.getByText("Cut short")).toBeTruthy();
    expect(screen.getByText("IAM not read yet for this provider.")).toBeTruthy();
    expect(screen.getByText("Reads Secrets")).toBeTruthy();
    expect(screen.getByText("Not matched")).toBeTruthy();
    expect(screen.getByRole("link", { name: "People and grants" }).getAttribute("aria-current")).toBe("page");
    // the one binding: its cluster, its name (and namespace), opened by uid when the read has it
    expect(screen.getAllByRole("link", { name: "Open ci in Kubernetes", hidden: true })[0].getAttribute("href")).toBe("#kind=clusterrolebindings.rbac.authorization.k8s.io?cluster=c1&name=ci&uid=u-ci");
    expect(screen.getAllByRole("link", { name: "Open ana-edit in Kubernetes", hidden: true })[0].getAttribute("href")).toBe("#kind=rolebindings.rbac.authorization.k8s.io?cluster=c1&name=ana-edit&namespace=shop");
  });

  it("removes an OmniKrux grant only after a second click", async () => {
    location.hash = "#/compliance/access";
    show();
    fireEvent.click((await screen.findAllByRole("button", { name: "Remove grant…", hidden: true }))[0]);
    expect(calls.some(c => c.method === "DELETE")).toBe(false);
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Remove grant", hidden: true })); });
    expect(calls.find(c => c.method === "DELETE")?.url).toBe("/api/hub/grants/g-1");
    expect(await screen.findByText(/The next scan shows it gone/)).toBeTruthy();
  });

  it("lets an Admin link a subject the read could not match, with a reason", async () => {
    extra["GET /api/compliance/access/people"] = [{ key: "d:ana", name: "Ana", email: "ana@shop.io", status: "active" }];
    location.hash = "#/compliance/access";
    show();
    fireEvent.change(await screen.findByLabelText("Find a person", { selector: "input" }), { target: { value: "ana" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Find", hidden: true })); });
    fireEvent.change(screen.getByLabelText("Person", { selector: "select" }), { target: { value: "d:ana" } });
    fireEvent.change(screen.getAllByLabelText("Why", { selector: "input" })[0], { target: { value: "Ana's CI login" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Link to this person", hidden: true })); });
    expect(calls.find(c => c.url === "/api/compliance/access/links")?.body).toEqual({ area: "cluster:c1", subject: "User:ci-bot", reason: "Ana's CI login", person: "d:ana" });
  });

  it("says so when finding a person fails, instead of doing nothing", async () => {
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => url.startsWith("/api/compliance/access/people")
      ? ({ ok: false, status: 500, json: async () => ({ detail: "down" }) } as Response)
      : base(url, init)));
    location.hash = "#/compliance/access";
    show();
    fireEvent.change(await screen.findByLabelText("Find a person", { selector: "input" }), { target: { value: "ana" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Find", hidden: true })); });
    expect((await screen.findAllByRole("alert", { hidden: true })).some(a => /down|could not|failed/i.test(a.textContent ?? ""))).toBe(true);
    expect(screen.queryByLabelText("Person", { selector: "select" })).toBeNull();
  });

  it("lets an Admin undo a link, and says in a review what is matched to nobody", async () => {
    const linked = { ...binding, match: "link", link: { reason: "her old login", by: "u-ada", at: READ } };
    extra["GET /api/compliance/access"] = { ...reach, people: [{ ...reach.people[0], rows: [grant, linked] }, reach.people[1]] };
    location.hash = "#/compliance/access";
    const { unmount } = show();
    await act(async () => { fireEvent.click(await screen.findByRole("button", { name: /^Undo link/, hidden: true })); });
    expect(calls.find(c => c.method === "DELETE")?.url).toBe("/api/compliance/access/links?area=cluster%3Ac1&subject=User%3Aoidc%3Aana%40shop.io");
    expect(screen.getAllByRole("button", { name: /^Undo link/, hidden: true })).toHaveLength(1); // only the linked grant
    unmount();
    grantsFixture.current = [{ app: "compliance", role: "member", scope: {} }];
    extra["GET /api/compliance/me/reviews"] = [{ ...open, area: "cluster:c1", rows: [item("b:x", loose), item("b:rb", binding)] }];
    location.hash = "#/compliance/mine";
    show();
    expect(await screen.findByText(/ClusterRole view. Not matched to a person/)).toBeTruthy();
    expect(screen.getAllByText(/Not matched to a person/)).toHaveLength(1);
    expect(screen.queryByRole("button", { name: /^Undo link/, hidden: true })).toBeNull();
  });

  it("names leavers who still hold a grant", async () => {
    location.hash = "#/compliance/leavers";
    show();
    expect(await screen.findByText("Bo", { selector: "b" })).toBeTruthy();
    expect(screen.getByText("Disabled")).toBeTruthy();
    expect(screen.getByText(/so this list may be short/)).toBeTruthy();
    expect(screen.queryByText("Ana")).toBeNull();
  });

  it("keeps the area from a Viewer, and shows an Operator only the reviews", async () => {
    grantsFixture.current = [{ app: "compliance", role: "viewer", scope: {} }];
    location.hash = "#/compliance/access";
    const { unmount } = show();
    expect(await screen.findByText("This needs Auditor or Admin on Compliance")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "Access reviews" })).toBeNull();
    expect(calls.some(c => c.url === "/api/compliance/access")).toBe(false);
    unmount();
    grantsFixture.current = [{ app: "compliance", role: "operator", scope: {} }];
    extra["GET /api/compliance/access/reviews"] = { areas: [{ id: "omnikrux", name: "OmniKrux", kind: "omnikrux", items: 2, whole: true }, { id: "cluster:c1", name: "prod", kind: "cluster", items: 3, whole: false }], reviews: [] };
    extra["POST /api/compliance/access/reviews"] = open;
    location.hash = "#/compliance/reviews";
    show();
    expect(await screen.findByText("Start a review")).toBeTruthy();
    expect(screen.queryByRole("link", { name: "People and grants" })).toBeNull();
    expect((screen.getByRole("option", { name: /prod, 3 grants, not read whole/, hidden: true }) as HTMLOptionElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Area", { selector: "select" }), { target: { value: "omnikrux" } });
    fireEvent.change(screen.getByLabelText("Reviewer's email", { selector: "input" }), { target: { value: "ana@shop.io" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Start review", hidden: true })); });
    expect(calls.find(c => c.method === "POST" && c.url === "/api/compliance/access/reviews")?.body).toEqual({ area: "omnikrux", reviewer: "ana@shop.io" });
  });

  it("lets an Operator cancel an open review with a reason, without opening its items", async () => {
    grantsFixture.current = [{ app: "compliance", role: "operator", scope: {} }];
    extra["GET /api/compliance/access/reviews"] = { areas: [], reviews: [open] };
    extra["POST /api/compliance/access/reviews/r-1/cancel"] = { ...open, closed_at: READ, cancelled: true };
    location.hash = "#/compliance/reviews";
    show();
    expect((await screen.findByRole("button", { name: /OmniKrux/ }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Cancel review…" }));
    fireEvent.change(screen.getByLabelText("Why it is cancelled"), { target: { value: "The reviewer left" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Cancel review" })); });
    expect(calls.find(c => c.method === "POST" && c.url === "/api/compliance/access/reviews/r-1/cancel")?.body).toEqual({ reason: "The reviewer left" });
  });

  it("lets a Member reviewer keep one grant and remove another with a reason, in My tasks", async () => {
    grantsFixture.current = [{ app: "compliance", role: "member", scope: {} }];
    extra["GET /api/compliance/me/reviews"] = [{ ...open, rows: [item("g:g-1", grant), item("g:g-2", leaver)] }];
    show();
    expect(await screen.findByText("Access review: OmniKrux")).toBeTruthy();
    expect(screen.getByText("3 things are waiting for you.")).toBeTruthy();
    await act(async () => { fireEvent.click(screen.getAllByRole("button", { name: "Keep", hidden: true })[0]); });
    expect(calls.find(c => c.url === "/api/compliance/me/reviews/r-1/decide")?.body).toEqual({ key: "g:g-1", decision: "keep", reason: null });
    fireEvent.click(screen.getAllByRole("button", { name: "Remove…", hidden: true })[1]);
    fireEvent.change(screen.getByLabelText("Why it is removed"), { target: { value: "Left the team" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Remove", hidden: true })); });
    expect(calls.filter(c => c.url === "/api/compliance/me/reviews/r-1/decide").at(-1)?.body).toEqual({ key: "g:g-2", decision: "remove", reason: "Left the team" });
  });

  it("groups the loose list by where it was read and filters it to the ones with no owner", async () => {
    const svc = { ...loose, area: "omnikrux", service: true, owner: null, subject: { id: "s-1", name: "svc-bot", kind: "service" } };
    extra["GET /api/compliance/access"] = { ...reach, unmatched: [loose], services: [svc] };
    location.hash = "#/compliance/access";
    show();
    await screen.findByText("Ana");
    expect(screen.getByRole("button", { name: /^No owner/ })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: /^No owner/ }));
    expect(screen.getByText("svc-bot")).toBeTruthy();
    expect(screen.queryByText(loose.subject.name)).toBeNull();
  });

  it("says what was decided and offers one Change button", async () => {
    grantsFixture.current = [{ app: "compliance", role: "member", scope: {} }];
    extra["GET /api/compliance/me/reviews"] = [{ ...open, rows: [item("g:g-1", grant, { decision: "keep", decided_at: READ, decided_by: "u-ada" })] }];
    show();
    await screen.findByText("Access review: OmniKrux");
    expect(screen.queryByRole("button", { name: "Keep", hidden: true })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: /^Change the decision on/, hidden: true }));
    expect(screen.getByRole("button", { name: "Keep", hidden: true })).toBeTruthy();
  });

  it("never offers a reviewer their own access: it says who decides it", async () => {
    grantsFixture.current = [{ app: "compliance", role: "member", scope: {} }];
    extra["GET /api/compliance/me/reviews"] = [{ ...open, rows: [item("g:g-1", grant, { decider: "op@x.io", mine: false }), item("g:g-2", leaver)] }];
    show();
    expect(await screen.findByText("Your own access: op@x.io decides it.")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Keep", hidden: true })).toHaveLength(1);
    expect(screen.getByText("2 things are waiting for you.")).toBeTruthy();
  });

  it("shows the person an item was routed to why it came to them", async () => {
    grantsFixture.current = [{ app: "compliance", role: "admin", scope: {} }];
    extra["GET /api/compliance/me/reviews"] = [{ ...open, rows: [item("g:g-1", grant, { decider: "admin" })] }];
    location.hash = "#/compliance/mine";
    show();
    expect(await screen.findByText(/own access, so they come to you/)).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "Keep", hidden: true })).toHaveLength(1);
  });
});

describe("Follow-ups", () => {
  it("lists a control's files and policies, each opening where it lives", async () => {
    location.hash = "#/compliance/controls/OPS-3";
    show();
    expect((await screen.findByRole("link", { name: "restore-test.pdf" })).getAttribute("href")).toBe("/api/compliance/evidence/e-1/file");
    expect(screen.getByRole("link", { name: "Access control" }).getAttribute("href")).toBe("#/compliance/policies/access-control");
    expect(screen.getByText(/Version 1, published/)).toBeTruthy();
  });

  it("deletes a file only with a reason, and says when no mail will go out", async () => {
    location.hash = "#/compliance/evidence";
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Delete restore-test.pdf" }));
    fireEvent.change(screen.getByLabelText(/Why delete it/), { target: { value: "wrong file" } });
    await act(async () => { fireEvent.click(screen.getByRole("button", { name: "Delete it" })); });
    expect(calls.find(c => c.method === "POST")).toEqual({ method: "POST", url: "/api/compliance/evidence/e-1/delete", body: { reason: "wrong file" } });
    cleanup();
    location.hash = "#/compliance/policies";
    show();
    expect(await screen.findByText(/nobody gets mail/)).toBeTruthy();
  });

  it("gives a control to a person as a task of its own", async () => {
    view = scanned;
    extra = { "POST /api/compliance/tasks": {} };
    go("#/compliance/controls/OPS-3");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Give to…" }));
    const form = screen.getByRole("form", { name: "Give to" });
    await within(form).findByRole("option", { name: "Cy Coder" });
    fireEvent.change(within(form).getByRole("combobox"), { target: { value: "u-cy" } });
    fireEvent.submit(form);
    await vi.waitFor(() => expect(sent("POST", "/api/compliance/tasks")[0]?.body).toMatchObject({ check: "OPS-3", target: null, owner_id: "u-cy" }));
  });

  it("takes an issue back from its owner through the task it has", async () => {
    const task = { id: "t-1", check: "H19", target: null, title: "MFA", owner: "Bo Builder", owner_id: "u-bo", due: "2026-12-27", version: "v1", created_at: SCAN.started_at, created_by: "u-ada", done_at: null, done_by: null, note: null };
    view = { ...scanned, issues: [issue({ check: "H19", title: "MFA at the identity provider", found: "OmniKrux cannot see this.", task })] };
    extra = { "PATCH /api/compliance/tasks/t-1": task };
    go("#/compliance");
    show();
    fireEvent.click(await last("MFA at the identity provider"));
    fireEvent.click(screen.getByRole("button", { name: "Give to…" }));
    const form = screen.getByRole("form", { name: "Give to" });
    await within(form).findByRole("option", { name: "Cy Coder" });
    fireEvent.change(within(form).getByRole("combobox"), { target: { value: "" } });
    fireEvent.submit(form);
    await vi.waitFor(() => expect(sent("PATCH", "/api/compliance/tasks/t-1")[0]?.body).toEqual({ owner_id: null, due: "2026-12-27", version: "v1" }));
  });

  it("asks a task's owner from the issue", async () => {
    view = scanned;
    location.hash = "#/compliance";
    show();
    await act(async () => { fireEvent.click(await screen.findByRole("button", { name: "Request from owner" })); });
    expect(calls.some(c => c.method === "POST" && c.url === "/api/compliance/tasks/t-1/remind")).toBe(true);
  });
});

it("a failing check found in another app links to that app", async () => {
  const link = { href: "#/calendar", label: "Open Calendar" };
  view = { ...scanned, issues: [issue({ check: "M5", severity: "warning", title: "Somebody is on call", found: "Nobody is on call.", fix: { kind: "task", steps: [], link } })] };
  location.hash = "#/compliance";
  show();
  expect((await screen.findByRole("link", { name: "Open Calendar" })).getAttribute("href")).toBe("#/calendar");
});

describe("Apps that are not installed", () => {
  it("leaves out the Cloud grade tab and the links into Cloud and Security", async () => {
    view = scanned; security = { clusters: {}, cloud: null };
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("compliance")], available: [] };
    location.hash = "#/compliance/vulnerabilities";
    show();
    await screen.findByRole("heading", { name: "Vulnerabilities" });
    expect(screen.queryByRole("link", { name: "Cloud grade" })).toBeNull();
    expect(screen.queryByRole("link", { name: /Open in (Cloud|Security)/ })).toBeNull();
  });
});

describe("Clusters without the Kubernetes app", () => {
  it("says clusters are read through an app that is not installed, and with it says to connect one", async () => {
    view = scanned; security = { clusters: {}, cloud: null };
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("compliance")], available: [] };
    location.hash = "#/compliance/certificates";
    const { unmount } = show();
    expect(await screen.findByText("Nothing to read here")).toBeTruthy();
    expect(screen.queryByText("No cluster is connected")).toBeNull();
    unmount();
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("compliance"), hubApp("kubernetes")], available: [] };
    show();
    expect(await screen.findByText("No cluster is connected")).toBeTruthy();
  });
});

describe("Security summary", () => {
  const area = (name: string, critical: number, overdue = 0, last: string | null = at(-1)) => ({ area: name, open: { critical, high: 1, medium: 0, low: 2 }, overdue, last_scan_at: last });
  const summary = (over: object = {}) => ({ generated_at: at(0), areas: [area("code", 2, 1), area("images", 0)], connections: 1, scanned_repos: 1, accepted: 0,
    siem: { sending: true, destinations: 1, wazuh_linked: false, last_sent_at: at(0) }, detections: { rules_on: 4, rules_total: 5, last_7_days: { critical: 1, high: 3 }, critical_new_over_7_days: 1, falco_clusters: 1 }, ...over });
  beforeEach(() => { view = scanned; security = { clusters: {}, cloud: null }; });

  it("replaces the four tabs with one summary of counts and links into Security", async () => {
    secops = summary();
    go("#/compliance/security");
    show();
    expect(await screen.findByText("Open findings by area")).toBeTruthy();
    expect(screen.getByText("2 critical")).toBeTruthy();
    expect(screen.getByText(/2 critical, 1 high, 0 medium, 2 low, 1 overdue/)).toBeTruthy();
    expect(screen.getByText("3 open")).toBeTruthy();
    expect(screen.getByText(/4 of 5 default rules on/)).toBeTruthy();
    expect(screen.getByText("1 critical waiting")).toBeTruthy();
    expect(screen.queryByText("Handled")).toBeNull();
    expect(screen.getAllByRole("link", { name: "Open in Security" })[0].getAttribute("href")).toBe("#/secops/code");
    const hrefs = screen.getAllByRole("link", { name: "Open in Security" }).map(a => a.getAttribute("href"));
    expect(hrefs.slice(-2)).toEqual(["#/secops/siem", "#/secops/detections"]);
    expect(screen.getByRole("link", { name: "Vulnerabilities" }).getAttribute("href")).toBe("#/compliance/vulnerabilities");
    expect(screen.getByRole("link", { name: "Summary" }).getAttribute("aria-current")).toBe("page");
  });

  it("says Security has not scanned yet, and shows SIEM and detections as not set up", async () => {
    secops = summary({ areas: [], siem: null, detections: null });
    go("#/compliance/security");
    show();
    expect(await screen.findByText("Security has not scanned yet")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Connections" }).getAttribute("href")).toBe("#/secops/connections");
    expect(screen.getAllByText("Not set up")).toHaveLength(2);
  });

  it("keeps the four pages when Security is off, and says so when it is on but not answering", async () => {
    go("#/compliance/vulnerabilities");
    const { unmount } = show();
    expect(await screen.findByRole("link", { name: "Vulnerabilities" })).toBeTruthy();
    expect(screen.queryByText(/Security is not answering/)).toBeNull();
    unmount();
    secops = { error: "Security is not responding." };
    show();
    expect(await screen.findByText("Security is not answering, showing what Kubernetes and Cloud report.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Vulnerabilities" })).toBeTruthy();
  });
});

describe("Summary and clusters", () => {
  it("shows image findings and names a cluster that was not read", async () => {
    view = scanned;
    security = { clusters: { c1: prod, c3: { name: "edge", error: "Kubernetes is not responding." } }, cloud: null };
    secops = { generated_at: at(0), areas: [], connections: 1, scanned_repos: 1, accepted: 0, siem: null, detections: null };
    go("#/compliance/security");
    show();
    expect(await screen.findByText("1 of 2 sources read, 1 unreachable")).toBeTruthy();
    expect(screen.getByRole("link", { name: "edge" })).toBeTruthy();
    expect(screen.getByText("2 critical")).toBeTruthy();
  });

  it("never calls an area nobody scanned clear (X69)", async () => {
    view = scanned;
    security = { clusters: {}, cloud: null };
    secops = { generated_at: at(0), areas: [{ area: "code", open: { critical: 0, high: 0, medium: 0, low: 0 }, overdue: 0, last_scan_at: null }], connections: 1, scanned_repos: 1, accepted: 0, siem: null, detections: null };
    go("#/compliance/security");
    show();
    expect(await screen.findByText("0 of 1 source read, 1 not read yet")).toBeTruthy();
    expect(screen.getByText("Not scanned")).toBeTruthy();
    expect(screen.queryByText("Clear")).toBeNull();
  });

  it("counts what Security could not read and calls no such area clear (X69)", async () => {
    view = scanned;
    security = { clusters: {}, cloud: null };
    secops = { generated_at: at(0), areas: [{ area: "code", open: { critical: 0, high: 0, medium: 0, low: 0 }, overdue: 0, last_scan_at: at(0) }], connections: 2, connections_stale: 1, unread: { repos: 2, clusters: 0 }, scanned_repos: 1, accepted: 0, siem: null, detections: null };
    go("#/compliance/security");
    show();
    expect(await screen.findByText("1 of 4 sources read, 3 could not be read")).toBeTruthy();
    expect(screen.getByRole("link", { name: "2 repositories" })).toBeTruthy();
    expect(screen.getByText("Not all read")).toBeTruthy();
    expect(screen.queryByText("Clear")).toBeNull();
  });

  it("never calls a cluster with old reports clear", async () => {
    view = scanned;
    security = { clusters: { c1: { ...prod, trivy: { ...prod.trivy, newest: at(-5), vulnerabilities: { reports: 0, critical: 0, high: 0, items: [], truncated: false } } } }, cloud: null };
    secops = { generated_at: at(0), areas: [], connections: 1, scanned_repos: 1, accepted: 0, siem: null, detections: null };
    go("#/compliance/security");
    show();
    expect(await screen.findByText("Not current")).toBeTruthy();
    expect(screen.queryByText("Clear")).toBeNull();
  });
});

describe("Safety steps", () => {
  const draft = { id: "custom-1", title: "Clean desk", controls: ["GOV-1"], accepted_by_people: true, custom: true, draft: "Lock your screen.", owner: null, review_due: null, version: 0, published_at: null, published_by: null, unpublished: true, accepted: 0, placeholder: null };
  const policies = (...list: object[]) => ({ people: 3, counted_over: { list: "signed_in", provider: null, read_at: null, failed_at: null, error: null, group: null, stale: false }, policies: list });

  it("publishes only after saying who is asked, and never with a placeholder left", async () => {
    extra = { "GET /api/compliance/policies": policies(draft, { ...draft, id: "access-control", title: "Access control", custom: false, placeholder: "[Company]" }) };
    go("#/compliance/policies");
    show();
    fireEvent.click(await screen.findByText("Access control"));
    expect(screen.getByText("Replace [Company] with your own words before publishing.")).toBeTruthy();
    fireEvent.click(screen.getByText("Clean desk"));
    fireEvent.click(screen.getAllByRole("button", { name: "Publish…" })[0]);
    expect(screen.getByText(/3 people are asked to read and accept it/)).toBeTruthy();
    expect(sent("POST", "/api/compliance/policies/custom-1/publish")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Publish it" }));
    await vi.waitFor(() => expect(sent("POST", "/api/compliance/policies/custom-1/publish")).toHaveLength(1));
  });

  it("keeps the saved text and sends the new stamp when the list read after a save still shows the old one", async () => {
    extra = { "GET /api/compliance/policies": policies({ ...draft, stamp: "s1" }), "PUT /api/compliance/policies/custom-1": { ...draft, stamp: "s2", draft: "Mine" } };
    go("#/compliance/policies");
    show();
    fireEvent.click(await screen.findByText("Clean desk"));
    fireEvent.change(within(document.querySelector<HTMLElement>("form[aria-label=\"Clean desk\"]")!).getByLabelText("Text"), { target: { value: "Mine" } });
    fireEvent.click(within(document.querySelector<HTMLElement>("form[aria-label=\"Clean desk\"]")!).getByRole("button", { name: "Save" }));
    await screen.findByText("Saved.");
    await vi.waitFor(() => expect(calls.filter(c => c.method === "GET" && c.url === "/api/compliance/policies").length).toBeGreaterThan(1)); // the stale read came back
    expect((within(document.querySelector<HTMLElement>("form[aria-label=\"Clean desk\"]")!).getByLabelText("Text") as HTMLTextAreaElement).value).toBe("Mine");
    fireEvent.change(within(document.querySelector<HTMLElement>("form[aria-label=\"Clean desk\"]")!).getByLabelText("Text"), { target: { value: "Mine again" } });
    fireEvent.click(within(document.querySelector<HTMLElement>("form[aria-label=\"Clean desk\"]")!).getByRole("button", { name: "Save" }));
    await vi.waitFor(() => expect(sent("PUT", "/api/compliance/policies/custom-1")).toHaveLength(2));
    expect(sent("PUT", "/api/compliance/policies/custom-1").map(c => (c.body as { stamp: string }).stamp)).toEqual(["s1", "s2"]);
  });

  it("deletes a company policy that was never published, after a second click", async () => {
    extra = { "GET /api/compliance/policies": policies(draft) };
    status = 200;
    go("#/compliance/policies");
    show();
    fireEvent.click(await screen.findByText("Clean desk"));
    fireEvent.click(screen.getByRole("button", { name: "Delete draft" }));
    expect(sent("DELETE", "/api/compliance/policies/custom-1")).toHaveLength(0);
    fireEvent.click(screen.getByRole("button", { name: "Delete it" }));
    await vi.waitFor(() => expect(sent("DELETE", "/api/compliance/policies/custom-1")).toHaveLength(1));
  });

  it("sends the ticked controls, found by search", async () => {
    go("#/compliance/policies");
    show();
    const form = (await screen.findByRole("form", { name: "Add a company policy", hidden: true })) as HTMLFormElement;
    fireEvent.change(form.querySelector('input[type="search"]')!, { target: { value: "restore" } });
    expect(form.querySelector('input[value="GOV-1"]')!.closest("li")!.hidden).toBe(true);
    fireEvent.click(form.querySelector('input[value="OPS-3"]')!);
    fireEvent.change(form.querySelector('input[name="title"]')!, { target: { value: "Clean desk" } });
    fireEvent.change(form.querySelector("textarea")!, { target: { value: "Lock your screen." } });
    fireEvent.submit(form);
    await vi.waitFor(() => expect(sent("POST", "/api/compliance/policies")[0]?.body).toMatchObject({ controls: ["OPS-3"] }));
  });

  it("finds an Annex A control typed as its chip shows it", async () => {
    show();
    fireEvent.change(await screen.findByRole("searchbox"), { target: { value: "A.8.13" } });
    expect(screen.getByText("Backups that restore")).toBeTruthy();
    expect(screen.getByText("1 of 2 controls")).toBeTruthy();
  });
});

describe("control page", () => {
  it("See the issues goes to this control's own checks", async () => {
    Element.prototype.scrollIntoView = () => {};
    view = scanned;
    location.hash = "#/compliance/controls/OPS-3";
    show();
    fireEvent.click(await screen.findByRole("button", { name: "See the issues" }));
    expect(document.activeElement?.id).toBe("cmp-control-evidence");
  });
});

describe("X113 logic", () => {
  it("gives each control a state word that agrees with the Overview percentage", () => {
    const v = scanned as never;
    const words = Object.fromEntries(library.controls.map(c => [c.id, stateWord(controlState(v, c.id))]));
    expect(words).toEqual({ "GOV-1": "Met", "OPS-3": "Open 3" });
    expect(stateWord(controlState({ ...scanned, issues: [], passed: [] } as never, "OPS-3"))).toBe("Not covered by a check");
    // the ISO ids met by readiness() are exactly the ids whose only control reads Met
    const metIso = library.controls.filter(c => controlState(v, c.id).kind === "met").flatMap(c => c.iso).length;
    expect(readiness(v, library as never).iso.met).toBe(metIso);
    expect(readiness(v, library as never).iso.pct).toBe(Math.floor((metIso / 2) * 100));
  });

  it("sends a change once when the button is pressed twice fast", async () => {
    let calls = 0;
    const send = () => new Promise(r => { calls++; setTimeout(() => r(null), 5); });
    const wrap = ({ children }: { children: ReactNode }) => <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>;
    const { result } = renderHook(() => useChange(send), { wrapper: wrap });
    await act(async () => { result.current.mutate(undefined); result.current.mutate(undefined); await new Promise(r => setTimeout(r, 30)); });
    expect(calls).toBe(1);
  });

  it("groups tasks by due date and says since when one is overdue", () => {
    expect(dueGroup("2026-12-10", "2026-12-22")).toBe("overdue");
    expect(dueGroup(null, "2026-12-22")).toBe("none");
    expect(dueGroup("2099-01-01", "2026-12-22")).toBe("later");
    expect(dueGroup(new Date(Date.now() + 2 * 864e5).toISOString().slice(0, 10))).toBe("soon");
    expect(since("2026-12-17")).toMatch(/^Overdue since .*17/);
    expect(since("2019-12-17")).toMatch(/2019/); // another year says the year
  });

  it("calls an accepted risk Accepted with its end date, never Not checked", async () => {
    const risk = { id: "r-9", check: "H12", target: null, title: "x", reason: "Moving.", owner: "Cy", expires: "2027-03-01", created_at: SCAN.started_at, created_by: "Ada", ended_at: null };
    view = { ...scanned, issues: [issue({ check: "H12", title: "Secret key from the environment", status: "unread", severity: "blocker", risk, found: "Not read." })] };
    go("#/compliance");
    show();
    const row = (await screen.findByText("Secret key from the environment")).closest("summary")!;
    expect(row.textContent).toMatch(/Accepted/);
    expect(row.textContent).toMatch(/Until/);
    expect(row.textContent).not.toMatch(/Not checked/);
  });
});

const TASK = { id: "t-1", check: "H19", target: null, title: "MFA at the identity provider", owner: "Bo Builder", owner_id: "u-bo", due: "2026-12-27", created_at: SCAN.started_at, created_by: "Ada Admin", done_at: null, done_by: null, note: null, reminded_at: null, version: "v1" };
const TASK_VIEW = { task: TASK, issue: { status: "fail", found: "OmniKrux cannot see this.", fix: { kind: "task", steps: ["Turn on MFA."] }, attest: true }, controls: [{ id: "OPS-3", title: "Backups that restore" }] };

describe("Passed list (X158)", () => {
  it("folds a long run of passed checks behind Show all and badges each as Passed", async () => {
    view = { ...scanned, passed: Array.from({ length: 7 }, (_, i) => ({ check: `P${i}`, title: `Check ${i}`, found: "Fine.", controls: ["GOV-1"] })) };
    go("#/compliance");
    show();
    await screen.findByText("Check 0");
    expect(screen.queryByText("Check 6")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show all 7" }));
    expect(screen.getByText("Check 6")).toBeTruthy();
  });
});

describe("One task (X158)", () => {
  it("opens from My tasks and reads what was found, why and how to fix it, who made it", async () => {
    extra = { "GET /api/compliance/tasks/t-1": TASK_VIEW };
    view = scanned;
    go("#/compliance/task/t-1");
    show();
    expect(await screen.findByRole("heading", { name: "MFA at the identity provider" })).toBeTruthy();
    expect(screen.getByText("OmniKrux cannot see this.")).toBeTruthy();
    expect(screen.getByText(/Turn on MFA/)).toBeTruthy();
    expect(screen.getByText(/By Ada Admin/)).toBeTruthy();
    expect(screen.getByRole("link", { name: "Open the check" })).toBeTruthy();
  });

  it("lets a manager change the owner to a listed person with the version it was opened from", async () => {
    extra = { "GET /api/compliance/tasks/t-1": TASK_VIEW, "PATCH /api/compliance/tasks/t-1": TASK };
    go("#/compliance/task/t-1");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Change owner or due date" }));
    const pick = await screen.findByRole("combobox");
    fireEvent.change(pick, { target: { value: "u-cy" } });
    fireEvent.submit(screen.getByRole("form", { name: "Change the task" }));
    await vi.waitFor(() => expect(sent("PATCH", "/api/compliance/tasks/t-1")).toHaveLength(1));
    expect(sent("PATCH", "/api/compliance/tasks/t-1")[0].body).toMatchObject({ owner_id: "u-cy", version: "v1" });
  });

  it("sends the version the form was opened from, so a colleague's later change is refused, not overwritten", async () => {
    extra = { "GET /api/compliance/tasks/t-1": TASK_VIEW, "PATCH /api/compliance/tasks/t-1": TASK };
    go("#/compliance/task/t-1");
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><ComplianceApp /></QueryClientProvider>);
    fireEvent.click(await screen.findByRole("button", { name: "Change owner or due date" }));
    await screen.findByRole("form", { name: "Change the task" });
    const later = { ...TASK_VIEW, task: { ...TASK_VIEW.task, version: "v2", due: "2031-01-01" } };
    extra = { "GET /api/compliance/tasks/t-1": later, "PATCH /api/compliance/tasks/t-1": TASK };
    await act(async () => { await client.refetchQueries(); });
    await screen.findByText(/Due .*2031/);
    fireEvent.submit(screen.getByRole("form", { name: "Change the task" }));
    await vi.waitFor(() => expect(sent("PATCH", "/api/compliance/tasks/t-1")).toHaveLength(1));
    expect(sent("PATCH", "/api/compliance/tasks/t-1")[0].body).toMatchObject({ version: "v1" });
  });

  it("gives a Member only the page, without the manager's buttons", async () => {
    grantsFixture.current = [{ app: "compliance", role: "member", scope: {} }];
    extra = { "GET /api/compliance/tasks/t-1": TASK_VIEW };
    go("#/compliance/task/t-1");
    show();
    expect(await screen.findByRole("heading", { name: "MFA at the identity provider" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Change owner or due date" })).toBeNull();
    expect(screen.queryByRole("link", { name: "Open the check" })).toBeNull();
  });

  it("tells a stranger there is no such task", async () => {
    status = 404;
    go("#/compliance/task/t-9");
    show();
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(screen.queryByText("OmniKrux cannot see this.")).toBeNull();
  });

  it("says the people cannot be read, and keeps the owner, instead of an empty list", async () => {
    extra = { "GET /api/compliance/tasks/t-1": TASK_VIEW, "GET /api/hub/team": undefined };
    vi.stubGlobal("fetch", vi.fn(async (url: string) => url === "/api/hub/team"
      ? ({ ok: false, status: 503, json: async () => ({ detail: "down" }) } as Response)
      : ({ ok: true, status: 200, json: async () => TASK_VIEW } as Response)));
    go("#/compliance/task/t-1");
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Change owner or due date" }));
    expect(await screen.findByText(/people could not be read/)).toBeTruthy();
    expect(screen.queryByRole("combobox")).toBeNull();
  });
});

describe("Own frameworks", () => {
  const item = (id: string, controls: string[]) => ({ id, position: 0, ref: id.toUpperCase(), title: `Rule ${id}`, text: "", controls, version: "v" });
  const passed = (...c: string[]) => ({ ...fresh, scan: SCAN, passed: c.map(x => ({ check: x, title: x, found: "", controls: [x] })) }) as never;

  it("never counts an unmapped item as covered, and a two-control item only when both are met", () => {
    expect(itemState([], passed("GOV-1", "OPS-3"))).toBe("unmapped");
    expect(itemState(["GOV-1", "OPS-3"], passed("GOV-1", "OPS-3"))).toBe("covered");
    expect(itemState(["GOV-1", "OPS-3"], passed("GOV-1"))).toBe("unchecked");
    expect(itemState(["GOV-1", "OPS-3"], { ...scanned, passed: scanned.passed } as never)).toBe("open");
  });

  it("reads a Windows file as Windows-1252 and a UTF-8 file as UTF-8", () => {
    expect(decode(new Uint8Array([0x4d, 0xe4, 0x72, 0x7a]).buffer)).toBe("März");
    expect(decode(new TextEncoder().encode("März").buffer as ArrayBuffer)).toBe("März");
  });

  it("explains the columns and offers an example when there is none yet", async () => {
    location.hash = "#/compliance/frameworks";
    show();
    expect(await screen.findByText("No own framework yet.")).toBeTruthy();
    expect(screen.getByText("ref")).toBeTruthy();
    expect(screen.getByText("controls")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Copy an example" })).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save framework" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("names each problem of a pasted list and keeps Save off", async () => {
    extra["POST /api/compliance/frameworks/preview"] = { rows: [], problems: [{ row: 3, reason: "Ref R1 is already on row 2." }] };
    location.hash = "#/compliance/frameworks";
    show();
    fireEvent.change(await screen.findByLabelText("Cells"), { target: { value: "ref;title\nR1;A\nR1;B" } });
    expect(await screen.findByText(/Row 3: Ref R1 is already on row 2/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "Save framework" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("says how many items are covered and how many are not mapped", async () => {
    view = scanned;
    extra["GET /api/compliance/frameworks/f-1"] = { id: "f-1", title: "Customer rules", version: null, created_at: SCAN.started_at, created_by: "Ada", items: [item("a", ["GOV-1"]), item("b", []), item("c", ["GOV-1", "OPS-3"])] };
    location.hash = "#/compliance/frameworks/f-1";
    show();
    expect(await screen.findByText("1 of 3 covered, 1 not mapped")).toBeTruthy();
    expect(screen.getByText("Not mapped")).toBeTruthy();
  });

  it("asks in a sheet before removing a framework", async () => {
    extra["GET /api/compliance/frameworks/f-1"] = { id: "f-1", title: "Customer rules", version: null, created_at: SCAN.started_at, created_by: "Ada", items: [item("a", [])] };
    extra["DELETE /api/compliance/frameworks/f-1"] = {};
    location.hash = "#/compliance/frameworks/f-1";
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Remove framework" }));
    expect(calls.some(c => c.method === "DELETE")).toBe(false);
    await act(async () => { fireEvent.click(await screen.findByRole("button", { name: "Remove", hidden: true })); });
    expect(calls.find(c => c.method === "DELETE")?.url).toContain("/api/compliance/frameworks/f-1");
  });
});

describe("Late reviews in My tasks", () => {
  it("lists a late review with a link to it and counts it", async () => {
    extra["GET /api/compliance/me"] = { policies: [], training: [], tasks: [], late: [{ id: "review-vendor:v1", title: "Review vendor Acme", due: "2020-01-01", link: "#/compliance/records" }] };
    location.hash = "#/compliance/mine";
    show();
    expect(await screen.findByText("1 thing is waiting for you.")).toBeTruthy();
    expect(screen.getByRole("link", { name: "Review vendor Acme" }).getAttribute("href")).toBe("#/compliance/records");
  });
});

describe("Vendor reviews", () => {
  it("lists the soonest review first and vendors without a date last", () => {
    const v = (id: string, review_due?: string) => ({ id, fields: review_due ? { review_due } : {} }) as never;
    expect([v("a"), v("b", "2027-05-01"), v("c", "2026-01-01")].sort(byReview).map((r: { id: string }) => r.id)).toEqual(["c", "b", "a"]);
  });
});
