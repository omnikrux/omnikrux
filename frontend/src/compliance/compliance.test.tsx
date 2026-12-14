import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { grantsFixture } from "../test/grants";
import ComplianceApp from "./ComplianceApp";
import { countedOver } from "./Isms";
import { when } from "./Process";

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
let view: object = fresh;
let calls: { method: string; url: string; body?: unknown }[] = [];
function answer(method: string, url: string): unknown {
  if (url === "/api/compliance/controls") return library;
  if (url === "/api/compliance/process" || (method === "POST" && url === "/api/compliance/scans")) return view;
  if (method === "POST" && url === "/api/compliance/on") return { ...view, on: true };
  if (url === "/api/compliance/scans/s-1") return { ...SCAN, facts: { settings: [{ id: "totp", title: "Two-step sign-in", value: "optional" }] }, results: [...scanned.issues, { ...scanned.passed[0], target: null, severity: "blocker", status: "pass" }] };
  if (url === "/api/compliance/me") return { policies: [{ id: "access-control", title: "Access control", version: 2, body: "Least access.", accepted: false }], training: [], tasks: [] };
  if (url === "/api/compliance/record-kinds") return [{ id: "risk", title: "Risk register", hint: "Company risks.", controls: ["GOV-1"], fields: [{ name: "title", label: "Risk", type: "text", required: true, choices: [] }, { name: "impact", label: "Impact", type: "choice", required: true, choices: ["low", "high"] }] }];
  if (url === "/api/compliance/records/risk") return [];
  if (url === "/api/compliance/policies") return { people: 3, counted_over: { list: "signed_in", provider: null, read_at: null, failed_at: null, error: null, group: null, stale: false }, policies: [{ id: "access-control", title: "Access control", controls: ["OPS-3"], accepted_by_people: true, draft: "Least access.", owner: null, review_due: null, version: 1, published_at: SCAN.started_at, published_by: "u-ada", unpublished: false, accepted: 2 }] };
  return {};
}
beforeEach(() => {
  status = 200; view = fresh; calls = [];
  grantsFixture.current = [{ app: "compliance", role: "admin", scope: {} }];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const ok = status < 300;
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

  it("opens one control from the hash", async () => {
    location.hash = "#/compliance/controls/OPS-3";
    show();
    expect(await screen.findByRole("heading", { name: "Backups that restore" })).toBeTruthy();
    expect(screen.getByText("Back up on a schedule and test a restore.")).toBeTruthy();
    expect(screen.getByText("Recovery infrastructure")).toBeTruthy();
    expect(await screen.findByText(/No scan has run yet/)).toBeTruthy();
    act(() => { location.hash = "#/compliance/controls/NOPE-1"; dispatchEvent(new HashChangeEvent("hashchange")); });
    expect(screen.getByText("There is no control NOPE-1")).toBeTruthy();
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

describe("The process", () => {
  it("says what it checks, what it changes, what stays the company's work, and who certifies", async () => {
    go("#/compliance");
    show();
    expect(screen.getByRole("heading", { name: "Make OmniKrux ISO 27001 and SOC 2 compliant" })).toBeTruthy();
    for (const h of ["What it checks", "What it changes", "What stays your company’s work"]) expect(screen.getByRole("heading", { name: h })).toBeTruthy();
    expect(screen.getByText(/Only an accredited auditor certifies a company/)).toBeTruthy();
    expect(await screen.findByText("Nothing has been checked yet.")).toBeTruthy();
  });

  it("runs the scan for an admin and groups what it found", async () => {
    go("#/compliance");
    show();
    view = scanned;
    fireEvent.click(await screen.findByRole("button", { name: "Run the scan" }));
    expect(await screen.findByRole("heading", { name: "2 issues block compliance mode." })).toBeTruthy();
    expect(sent("POST", "/api/compliance/scans")).toHaveLength(1);
    expect(screen.getByRole("heading", { name: /Blocks compliance mode/ })).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Set when compliance mode is turned on/ })).toBeTruthy();
    expect(screen.getByText("Task due " + new Date("2026-12-27T00:00:00").toLocaleDateString(undefined, { dateStyle: "medium" }))).toBeTruthy();
    expect(screen.getByRole("heading", { name: /Passed/ })).toBeTruthy();
    expect(screen.getByRole("link", { name: /No issues|2 issues/ }).getAttribute("href")).toBe("#/compliance/scans/s-1");
  });

  it("hides the scan from a person who is not an admin", async () => {
    grantsFixture.current = [{ app: "compliance", role: "viewer", scope: {} }];
    go("#/compliance");
    show();
    expect(await screen.findByText(/An admin of Compliance runs the first scan/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Run the scan" })).toBeNull();
  });

  it("applies a fix through the hub's own setting, then scans again", async () => {
    view = scanned;
    go("#/compliance");
    show();
    fireEvent.click(await screen.findByText("Audit records kept long enough"));
    fireEvent.click(screen.getByRole("button", { name: "Keep audit records 400 days" }));
    await vi.waitFor(() => expect(sent("POST", "/api/compliance/scans")).toHaveLength(1));
    expect(sent("PUT", "/api/audit/keep")[0].body).toEqual({ days: 400 });
  });

  it("accepts an issue as a risk with a reason, an owner and an end date", async () => {
    view = scanned;
    go("#/compliance");
    show();
    fireEvent.click(await screen.findByText("Audit records kept long enough"));
    const form = screen.getAllByRole("form", { name: "Accept as a risk" })[0];
    fireEvent.change(form.querySelector("textarea")!, { target: { value: "Legal keeps a copy." } });
    fireEvent.change(form.querySelector('input[name="risk-owner"]')!, { target: { value: "Cy" } });
    fireEvent.submit(form);
    await vi.waitFor(() => expect(sent("POST", "/api/compliance/risks")).toHaveLength(1));
    expect(sent("POST", "/api/compliance/risks")[0].body).toMatchObject({ check: "H8", target: null, reason: "Legal keeps a copy.", owner: "Cy" });
  });

  it("attests a check OmniKrux cannot see", async () => {
    view = scanned;
    go("#/compliance");
    show();
    fireEvent.click(await screen.findByText("MFA at the identity provider"));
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
    await vi.waitFor(() => expect(sent("POST", "/api/compliance/risks/r-1/end")).toHaveLength(1));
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
    expect(await screen.findByText("Audit records kept long enough")).toBeTruthy();
    expect(screen.getAllByRole("link", { name: /Scan of/ })[0].getAttribute("href")).toBe("#/compliance/scans/s-1");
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
    await screen.findByText("Audit records kept long enough");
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
    fireEvent.click(screen.getByRole("button", { name: "Run the scan" }));
    expect((await screen.findAllByRole("alert"))[0].textContent).toContain("down");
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
});
