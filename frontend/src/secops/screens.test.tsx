import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { overviewSources } from "./api";
import { Briefing } from "./Briefing";
import { ConnectForm } from "./ConnectForm";
import { Connections } from "./Connections";
import { FindingPage } from "./FindingPage";
import { Layout } from "./Layout";
import type { Finding, FindingDetail, RepoScore } from "./model";

afterEach(cleanup);
const idle = { state: "idle" as const, last: "today at 06:02", repos: 2 };
const f = (id: string, severity: Finding["severity"], title: string): Finding => ({ id, severity, title, repo: "payments-api", path: "Dockerfile", line: 22, status: "open", openFor: "3 days" });
const none = { critical: 0, high: 0, medium: 0, low: 0 };
const repos: RepoScore[] = [
  { id: "r1", name: "web", platform: "GitHub", score: 90, partly: false, counts: none },
  { id: "r2", name: "api", platform: "GitLab", score: 40, partly: true, counts: { ...none, high: 1 } },
  { id: "r3", name: "big", platform: "GitLab", score: null, partly: true, counts: none },
];
const props = { connected: true, scan: idle, findings: [], repos, onOpen: vi.fn(), onConnect: vi.fn(), onSeeAreas: vi.fn() };

describe("Briefing", () => {
  it("asks to connect a platform and shows no table when nothing is connected", () => {
    render(<Briefing {...props} connected={false} />);
    expect(screen.getByText("No platform connected")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
  });
  it("lists the worst finding first and opens it from the row", () => {
    const onOpen = vi.fn();
    render(<Briefing {...props} onOpen={onOpen} findings={[f("a", "low", "Low one"), f("b", "critical", "Critical one")]} />);
    const rows = screen.getAllByRole("row");
    expect(rows[1].textContent).toContain("Critical one");
    fireEvent.click(rows[1]);
    expect(onOpen).toHaveBeenCalledWith("b");
  });
  it("shows a clean state, never fake rows, and says partly checked and not scored", () => {
    render(<Briefing {...props} sources={{ total: 3, gaps: [] }} />);
    expect(screen.getByText("Nothing open")).toBeTruthy();
    expect(screen.queryByRole("table")).toBeNull();
    expect(screen.getAllByText("Partly checked").length).toBe(2);
    expect(screen.getByText("Not scored")).toBeTruthy();
  });
  it("with one source down says what was read, never Nothing open (X69)", () => {
    const sources = overviewSources(
      [{ id: "r1", connection_id: "c1", full_name: "web", state: "checked", note: null, score: 90, open: null }],
      [], [{ id: "k", name: "prod", read_at: null, error: "The API did not answer.", cis: null as never, notes: [] }]);
    render(<Briefing {...props} sources={sources} />);
    expect(screen.getByRole("status").textContent).toContain("1 of 2 sources read, 1 unreachable");
    expect(screen.getByRole("link", { name: "prod" }).getAttribute("href")).toBe("#/secops/clusters");
    expect(screen.getByText("Nothing found in what was read")).toBeTruthy();
    expect(screen.queryByText("Nothing open")).toBeNull();
  });
  it("counts an unread cloud account and a partly read cluster (X69)", () => {
    const sources = overviewSources([], [], [{ id: "k", name: "prod", read_at: "2026-12-17T08:00:00Z", error: null, cis: null as never, notes: ["Secrets were not read."] }],
      { places: [{ id: "p", kind: "aws", name: "aws-main", read: false, read_at: null, reason: "Sign in again.", not_checked: [] }] });
    expect(sources.total).toBe(2);
    expect(sources.gaps.map(g => [g.name, g.kind])).toEqual([["prod", "partly"], ["Identity, aws-main", "failed"]]);
  });
  it("says findings fill in while a scan runs", () => {
    render(<Briefing {...props} scan={{ state: "running", done: 1, total: 3 }} />);
    expect(screen.getByText("Reading your repos")).toBeTruthy();
  });
});

const detail = (over: Partial<FindingDetail> = {}): FindingDetail => ({
  ...f("a", "high", "Container runs as root"), platform: "GitHub", why: "Root in the container.", evidence: "CMD node",
  edits: [{ path: "Dockerfile", old: "CMD node", new: "USER app\nCMD node" }], steps: "", repoScore: 54, fixPr: null, ...over,
});
const fp = { canFix: true, canAccept: true, today: "2026-12-15", busy: false, error: null, onBack: vi.fn(), onOpenFix: vi.fn(), onReopen: vi.fn(), onAccept: vi.fn() };

describe("overviewSources names and limits", () => {
  it("is not held back by checks OmniKrux never does, and names each cluster", () => {
    const place = (check: string) => ({ kind: "omnikrux", id: "o", name: "OmniKrux", read: true, read_at: null, reason: null, not_checked: [{ check, reason: "why" }] });
    expect(overviewSources([], [], [], { places: [place("sso_mfa")] })).toEqual({ total: 1, gaps: [] });
    expect(overviewSources([], [], [], { places: [place("mfa")] }).gaps).toHaveLength(1);
    const prod = { id: "k", name: "prod", read_at: "2026-12-17T08:00:00Z", error: null, cis: null as never, notes: [] };
    const img = (need: string) => overviewSources([], [], [prod], { images: [{ connection_id: "x", field: "cluster", need }] }).gaps[0].name;
    expect(img("prod: only part of its images could be read.")).toBe("Images, prod");
    expect(img("Vulnerability report pending for 4 running images: not counted.")).toBe("Images, running images");
  });

  it("shows what was not read before any platform is connected", () => {
    render(<Briefing connected={false} scan={{ state: "idle", last: null, repos: 0, failed: null }} findings={[]} repos={[]} sources={{ total: 2, gaps: [{ name: "prod", kind: "unreachable" }] }} onOpen={vi.fn()} onConnect={vi.fn()} onSeeAreas={vi.fn()} />);
    expect(screen.getByRole("status").textContent).toBe("1 of 2 sources read, 1 unreachable");
  });
});

describe("FindingPage", () => {
  it("shows the fix and opens the PR on click", () => {
    const onOpenFix = vi.fn();
    render(<FindingPage {...fp} f={detail()} onOpenFix={onOpenFix} />);
    expect(screen.getByText("Fix, ready to review")).toBeTruthy();
    fireEvent.click(screen.getByText("Open fix PR"));
    expect(onOpenFix).toHaveBeenCalled();
  });
  it("shows steps and no PR button when there is no edit", () => {
    render(<FindingPage {...fp} f={detail({ edits: [], steps: "Pin it by hand." })} />);
    expect(screen.getByText("Pin it by hand.")).toBeTruthy();
    expect(screen.queryByText("Open fix PR")).toBeNull();
  });
  it("links an existing fix PR instead of offering another", () => {
    render(<FindingPage {...fp} f={detail({ fixPr: { number: "#7", url: "https://x/7" } })} />);
    expect(screen.queryByText("Open fix PR")).toBeNull();
    expect(screen.getByText("Pull request #7 is open").getAttribute("href")).toBe("https://x/7");
  });
  it("accepts only with a reason and a date within a year", () => {
    const onAccept = vi.fn();
    render(<FindingPage {...fp} f={detail()} onAccept={onAccept} />);
    fireEvent.click(screen.getByText("Accept risk"));
    const submit = screen.getByText("Accept until this date", { selector: "button" }) as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Fixed next sprint" } });
    fireEvent.change(screen.getByLabelText("Accept until this date"), { target: { value: "2028-01-01" } });
    expect(submit.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Accept until this date"), { target: { value: "2026-12-31" } });
    expect(submit.disabled).toBe(false);
    fireEvent.click(submit);
    expect(onAccept).toHaveBeenCalledWith({ reason: "Fixed next sprint", until: "2026-12-31", owner: "" });
  });
  it("disables actions for a viewer", () => {
    render(<FindingPage {...fp} canFix={false} canAccept={false} f={detail()} />);
    expect((screen.getByText("Open fix PR") as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByText("Accept risk") as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("Connections", () => {
  const conn = { id: "c1", platform: "GitHub", label: "acme", mode: "all" as const, excludes: ["old"], repos: [{ name: "a", chosen: true }], reads: "GitHub Actions, Dockerfile", error: null };
  const cp = { connections: [conn], canEdit: true, onConnect: vi.fn(), onMode: vi.fn(), onExclude: vi.fn(), onChoose: vi.fn(), onEdit: vi.fn(), onRemove: vi.fn() };
  it("adds and removes an exclude", () => {
    const onExclude = vi.fn();
    render(<Connections {...cp} onExclude={onExclude} />);
    fireEvent.change(screen.getByLabelText("Exclude a repo, as owner/name"), { target: { value: "acme/scratch" } });
    fireEvent.click(screen.getByText("+ Add exclude"));
    expect(onExclude).toHaveBeenCalledWith("c1", ["old", "acme/scratch"]);
    fireEvent.click(screen.getByLabelText("Remove exclude old"));
    expect(onExclude).toHaveBeenCalledWith("c1", []);
  });
  it("asks before removing a connection", () => {
    const onRemove = vi.fn();
    render(<Connections {...cp} onRemove={onRemove} />);
    fireEvent.click(screen.getByRole("button", { name: /^Remove connection/ }));
    expect(onRemove).not.toHaveBeenCalled();
    fireEvent.click(screen.getByRole("button", { name: "Remove connection" }));
    expect(onRemove).toHaveBeenCalledWith("c1", expect.any(Function));
  });
  it("shows the platform's reason and locks editing for non-admins", () => {
    render(<Connections {...cp} canEdit={false} connections={[{ ...conn, error: "The token was refused." }]} />);
    expect(screen.getByRole("alert").textContent).toBe("The token was refused.");
    expect(screen.queryByText("+ Add exclude")).toBeNull();
    expect((screen.getByText("Chosen repos") as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("Layout", () => {
  it("shows later areas as not set up without numbers and disables Scan while running", () => {
    render(<Layout page="images" scan={{ state: "running", done: 0, total: 2 }} counts={{ findings: null, repos: null, clusters: null }} canScan admin onScan={vi.fn()}>x</Layout>);
    for (const group of ["Overview", "Findings", "Assets", "Detections", "Setup"]) expect(screen.getByRole("link", { name: group })).toBeTruthy();
    expect(screen.getByRole("link", { name: "Images" }).getAttribute("aria-current")).toBe("page");
    expect(screen.getByRole("link", { name: /Clusters.*Not set up/ })).toBeTruthy();
    expect((screen.getByText("Scanning...") as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("FindingPage by state", () => {
  it("offers no fix or accept on a finding that is not open, and ends an acceptance", () => {
    const onReopen = vi.fn();
    render(<FindingPage {...fp} onReopen={onReopen} f={detail({ status: "accepted" })} />);
    expect(screen.queryByText("Open fix PR")).toBeNull();
    expect(screen.queryByText("Accept risk")).toBeNull();
    fireEvent.click(screen.getByText("End the acceptance"));
    expect(onReopen).toHaveBeenCalled();
  });
});

describe("ConnectForm", () => {
  it("masks the token, needs an address for Azure and sends trimmed values", () => {
    const onSave = vi.fn();
    render(<ConnectForm busy={false} error={null} onSave={onSave} onCancel={vi.fn()} />);
    const token = screen.getByLabelText("Access token") as HTMLInputElement;
    expect(token.type).toBe("password");
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: " acme " } });
    fireEvent.change(token, { target: { value: " tok " } });
    fireEvent.change(screen.getByLabelText("Platform"), { target: { value: "azure" } });
    expect((screen.getByText("Connect", { selector: "button" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Organization address"), { target: { value: "https://dev.azure.com/acme" } });
    fireEvent.click(screen.getByText("Connect", { selector: "button" }));
    expect(onSave).toHaveBeenCalledWith({ kind: "azure", name: "acme", base_url: "https://dev.azure.com/acme", token: "tok", mode: "all" });
  });
});
