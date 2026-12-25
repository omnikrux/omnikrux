import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { overviewSources } from "./api";
import { Briefing } from "./Briefing";
import type { Gap } from "../design/Coverage";
import { sourceChips, type Setup } from "./Home";
import { ConnectForm } from "./ConnectForm";
import { Connections } from "./Connections";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { FindingPage } from "./FindingPage";
import { Layout } from "./Layout";
import { hubApp, hubFixture } from "../test/hubApps";

import type { Finding, FindingDetail } from "./model";

afterEach(cleanup);
const idle = { state: "idle" as const, last: "today at 06:02", repos: 2 };
const f = (id: string, severity: Finding["severity"], title: string): Finding => ({ id, severity, title, repo: "payments-api", path: "Dockerfile", line: 22, status: "open", openFor: "3 days" });
const all: Setup = { Code: true, Clusters: true, Identity: true, Exposure: true, Images: true };
const props = { admin: true, scan: idle, findings: [] as Finding[], sources: { total: 3, gaps: [] as Gap[] }, setup: all };
const tile = (name: string) => screen.getByRole("link", { name: new RegExp(name) });

describe("Briefing", () => {
  it("says Not set up, never zero, when nothing is connected, and offers one setup prompt", () => {
    render(<Briefing {...props} sources={{ total: 0, gaps: [] }} setup={{ Code: false, Clusters: false, Identity: false, Exposure: false, Images: false }} />);
    expect(tile("Critical").textContent).toContain("Not set up");
    expect(tile("Critical").textContent).not.toMatch(/\b0\b/);
    expect(screen.getByText(/No code platform connected/)).toBeTruthy();
    expect(screen.getAllByText("Connect")).toHaveLength(1);
    expect(screen.queryByRole("table")).toBeNull();
  });
  it("counts each severity and each count opens Findings with that severity", () => {
    render(<Briefing {...props} findings={[f("a", "low", "Low one"), f("b", "critical", "Critical one"), f("c", "critical", "Another")]} />);
    expect(tile("Critical").textContent).toContain("2");
    expect(tile("Critical").getAttribute("href")).toBe("#/secops/findings?severity=critical");
    expect(tile("High").getAttribute("href")).toBe("#/secops/findings?severity=high");
    expect(tile("Medium").getAttribute("href")).toBe("#/secops/findings?severity=medium");
    expect(screen.getByRole("link", { name: "All 3 open findings" }).getAttribute("href")).toBe("#/secops/findings");
  });
  it("a clean install shows zeros with no warning, and every source as read", () => {
    render(<Briefing {...props} />);
    expect(tile("Critical").textContent).toBe("Critical0");
    expect(screen.getByRole("group", { name: "Sources" }).textContent).toBe("SourcesCode readClusters readIdentity readExposure readImages read");
    expect(screen.queryByText(/not read|not set up/)).toBeNull();
  });
  it("with a source not read, the zero says so beside it (X69)", () => {
    const sources = overviewSources(
      [{ id: "r1", connection_id: "c1", full_name: "web", state: "checked", note: null, score: 90, open: null }],
      [], [{ id: "k", name: "prod", read_at: null, error: "The API did not answer.", cis: null as never, notes: [] }]);
    render(<Briefing {...props} sources={sources} />);
    expect(tile("Critical").textContent).toBe("Critical01 source not read");
    expect(screen.getByRole("link", { name: "Clusters not read" }).getAttribute("href")).toBe("#/secops/clusters");
    expect(screen.getByRole("link", { name: "prod" }).getAttribute("href")).toBe("#/secops/clusters");
  });
  it("a source that is partly read or not set up also shows beside the count", () => {
    render(<Briefing {...props} sources={{ total: 2, gaps: [{ name: "Images, prod", kind: "partly", href: "#/secops/images" }] }} setup={{ ...all, Identity: false }} />);
    expect(tile("High").textContent).toContain("1 source partly read");
    expect(tile("High").textContent).not.toContain("not set up"); // that stands in the chips and the prompt
    expect(screen.getByText(/Identity is not set up/)).toBeTruthy();
  });
  it("names one place once, with its reason and every source it touches, and counts no second sum", () => {
    const gaps: Gap[] = [
      { name: "kind-b", why: "Couldn't read the cluster.", href: "#/secops/clusters", kind: "unreachable" },
      { name: "Exposure, kind-b", why: "Couldn't read the cluster.", href: "#/secops/exposure", kind: "failed" },
      { name: "Images, kind-b", why: "No vulnerability reports.", href: "#/secops/images", kind: "partly" },
    ];
    render(<Briefing {...props} sources={{ total: 3, gaps }} setup={all} />);
    expect(screen.getByText(/: Couldn't read the cluster \(Clusters, Exposure\)/)).toBeTruthy();
    expect(screen.getByText(/: No vulnerability reports \(Images\)/)).toBeTruthy();
    expect(screen.getAllByText("kind-b")).toHaveLength(2); // one line per reason
    expect(screen.queryByText(/of 3 sources read/)).toBeNull();
  });
  it("one of two clusters down is partly read, both down is not read; the same place is not named twice in a line (X140)", () => {
    const down = { id: "k2", name: "kind-b", read_at: null, error: "kind-b: Cannot reach the cluster.", cis: null as never, notes: [] };
    const up = { id: "k1", name: "kind-a", read_at: "2026-12-22T10:00:00Z", error: null, cis: null as never, notes: [] };
    const repo = { id: "r", connection_id: "c1", full_name: "web", state: "checked" as const, note: null, score: 90, open: null };
    const one = overviewSources([repo], [], [up, down], { exposure: { repos: { read: 0, not_checked: [] }, clusters: [{ id: "k1", name: "kind-a", read: true, reason: null }, { id: "k2", name: "kind-b", read: false, reason: "Cannot reach" }], clouds: [] } });
    expect(one.read).toEqual(expect.arrayContaining(["Clusters", "Exposure"]));
    expect(sourceChips(all, one.gaps, one.read).filter(c => c.state === "partly read").map(c => c.name)).toEqual(["Clusters", "Exposure"]);
    const both = overviewSources([repo], [], [{ ...up, read_at: null, error: "x" }, down], { exposure: { repos: { read: 0, not_checked: [] }, clusters: [{ id: "k1", name: "kind-a", read: false, reason: "x" }, { id: "k2", name: "kind-b", read: false, reason: "y" }], clouds: [] } });
    expect(sourceChips(all, both.gaps, both.read).filter(c => c.state === "not read").map(c => c.name)).toEqual(["Clusters", "Exposure"]);
    render(<Briefing {...props} sources={one} setup={all} />);
    expect(screen.getByText(/^: Cannot reach the cluster/)).toBeTruthy(); // not "kind-b: kind-b: ..."
  });
  it("shows no sentence about scanning without a code platform, and only the reason a scan failed with one", () => {
    const { rerender } = render(<Briefing {...props} scan={{ state: "idle", last: null, failed: null } as never} sources={{ total: 1, gaps: [] }} setup={{ ...all, Code: false }} />);
    expect(screen.queryByText(/Not scanned yet/)).toBeNull();
    rerender(<Briefing {...props} scan={{ state: "idle", last: null, failed: "Token expired." } as never} sources={{ total: 1, gaps: [] }} setup={all} />);
    expect(screen.getByText(/Token expired. Press Scan now/)).toBeTruthy();
  });
  it("shows placeholders, never a zero, until the findings are read, and adds a plus when truncated", () => {
    const { rerender } = render(<Briefing {...props} findings={undefined} sources={undefined} setup={undefined} />);
    expect(tile("Critical").textContent).toContain("...");
    expect(screen.getByRole("status").textContent).toBe("Reading sources...");
    rerender(<Briefing {...props} findings={[f("a", "high", "One")]} truncated />);
    expect(tile("High").textContent).toContain("1+");
  });
  it("without the Kubernetes app the prompt skips Clusters and the Clusters tab is gone", () => {
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("secops")], available: [] };
    render(<Briefing {...props} sources={{ total: 1, gaps: [] }} setup={{ Code: true, Clusters: false, Identity: false, Exposure: true, Images: true }} />);
    expect(screen.queryByText(/Clusters is not set up/)).toBeNull();
    expect(screen.getByText(/Identity is not set up/)).toBeTruthy();
  });
  it("shows no Connect button to a Viewer", () => {
    render(<Briefing {...props} admin={false} setup={{ ...all, Code: false }} />);
    expect(screen.queryByText("Connect")).toBeNull();
    expect(screen.getByText("An admin connects the platforms.")).toBeTruthy();
  });
  it("counts an unread cloud account and a partly read cluster (X69)", () => {
    const sources = overviewSources([], [], [{ id: "k", name: "prod", read_at: "2026-12-17T08:00:00Z", error: null, cis: null as never, notes: ["Secrets were not read."] }],
      { places: [{ id: "p", kind: "aws", name: "aws-main", read: false, read_at: null, reason: "Sign in again.", not_checked: [] }] });
    expect(sources.total).toBe(2);
    expect(sources.gaps.map(g => [g.name, g.kind])).toEqual([["prod", "partly"], ["Identity, aws-main", "failed"]]);
  });
});

const detail = (over: Partial<FindingDetail> = {}): FindingDetail => ({
  ...f("a", "high", "Container runs as root"), platform: "GitHub", why: "Root in the container.", evidence: "CMD node",
  edits: [{ path: "Dockerfile", old: "CMD node", new: "USER app\nCMD node" }], steps: "", repoScore: 54, fixPr: null, due: null, sourceUrl: null, ...over,
});
const fp = { canFix: true, canAccept: true, today: "2026-12-15", busy: false, error: null, onBack: vi.fn(), onOpenFix: vi.fn(), onReopen: vi.fn(), onAccept: vi.fn() };

describe("overviewSources names and limits", () => {
  it("is not held back by checks OmniKrux never does, and names each cluster", () => {
    const place = (check: string) => ({ kind: "omnikrux", id: "o", name: "OmniKrux", read: true, read_at: null, reason: null, not_checked: [{ check, reason: "why" }] });
    expect(overviewSources([], [], [], { places: [place("sso_mfa")] })).toEqual({ total: 1, gaps: [], read: ["Identity"] });
    expect(overviewSources([], [], [], { places: [place("mfa")] }).gaps).toHaveLength(1);
    const prod = { id: "k", name: "prod", read_at: "2026-12-17T08:00:00Z", error: null, cis: null as never, notes: [] };
    const img = (need: string) => overviewSources([], [], [prod], { images: [{ connection_id: "x", field: "cluster", need }] }).gaps[0].name;
    expect(img("prod: only part of its images could be read.")).toBe("Images, prod");
    expect(img("Vulnerability report pending for 4 running images: not counted.")).toBe("Images, running images");
  });

});

describe("FindingPage owner and what was found (X158)", () => {
  afterEach(() => cleanup());
  const withQuery = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);
  it("shows a detection's event as named fields and marks a hidden one", () => {
    const found = { kind: "event" as const, rule: "Shell in container", time: null, fields: [{ name: "container", value: "web-1", masked: false }, { name: "user", value: null, masked: true }] };
    render(<FindingPage {...fp} f={detail({ found })} />);
    expect(screen.getByText("web-1")).toBeTruthy();
    expect(screen.getByText("Hidden for Viewers")).toBeTruthy();
  });
  it("says in a sentence why there is nothing more to show", () => {
    render(<FindingPage {...fp} f={detail({ found: { kind: "none", text: "This check keeps no more detail than the title and place above." } })} />);
    expect(screen.getByText(/keeps no more detail/)).toBeTruthy();
  });
  it("picks the owner from the people that exist and sends the person's id with the date", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ people: [{ id: "u-bo", name: "Bo Builder" }] }) }) as Response));
    const onOwner = vi.fn();
    withQuery(<FindingPage {...fp} f={detail()} onOwner={onOwner} />);
    fireEvent.change(await screen.findByRole("combobox"), { target: { value: "u-bo" } });
    fireEvent.change(screen.getByLabelText("Due"), { target: { value: "2027-01-10" } });
    fireEvent.click(screen.getByText("Save owner"));
    expect(onOwner).toHaveBeenCalledWith({ owner_id: "u-bo", due: "2027-01-10" });
    vi.unstubAllGlobals();
  });
  it("follows a colleague's change of owner: saving only the date does not give the finding back", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ people: [{ id: "u1", name: "Ann" }, { id: "u2", name: "Dana" }] }) }) as Response));
    const onOwner = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = (f: ReturnType<typeof detail>) => <QueryClientProvider client={client}><FindingPage {...fp} f={f} onOwner={onOwner} /></QueryClientProvider>;
    const { rerender } = render(ui(detail({ owner: "Ann", ownerId: "u1" })));
    await screen.findByRole("combobox");
    rerender(ui(detail({ owner: "Dana", ownerId: "u2" })));
    fireEvent.change(screen.getByLabelText("Due"), { target: { value: "2027-01-10" } });
    fireEvent.click(screen.getByText("Save owner"));
    expect(onOwner).toHaveBeenCalledWith({ due: "2027-01-10" });
    vi.unstubAllGlobals();
  });
  it("after a pick and a save, a colleague's later change of owner still shows through", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ people: [{ id: "u1", name: "Ann" }, { id: "u2", name: "Dana" }, { id: "u3", name: "Eve" }] }) }) as Response));
    const onOwner = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const ui = (f: ReturnType<typeof detail>) => <QueryClientProvider client={client}><FindingPage {...fp} f={f} onOwner={onOwner} /></QueryClientProvider>;
    const { rerender } = render(ui(detail({ owner: "Ann", ownerId: "u1" })));
    fireEvent.change(await screen.findByRole("combobox"), { target: { value: "u2" } });
    rerender(ui(detail({ owner: "Dana", ownerId: "u2" }))); // the save came back
    rerender(ui(detail({ owner: "Eve", ownerId: "u3" }))); // then a colleague changed it
    expect((screen.getByRole("combobox") as HTMLSelectElement).value).toBe("u3");
    fireEvent.change(screen.getByLabelText("Due"), { target: { value: "2027-01-10" } });
    fireEvent.click(screen.getByText("Save owner"));
    expect(onOwner).toHaveBeenCalledWith({ due: "2027-01-10" });
    vi.unstubAllGlobals();
  });
  const people = (list: object[] | null) => vi.stubGlobal("fetch", vi.fn(async () => list ? ({ ok: true, status: 200, json: async () => ({ people: list }) }) as Response : ({ ok: false, status: 500, json: async () => ({}), text: async () => "" }) as Response));
  it("leaves the owner out when the people cannot be read, so a date change clears nobody", async () => {
    people(null);
    const onOwner = vi.fn();
    withQuery(<FindingPage {...fp} f={detail({ owner: "Pat", ownerId: "u-pat" })} onOwner={onOwner} />);
    await screen.findByRole("alert");
    fireEvent.change(screen.getByLabelText("Due"), { target: { value: "2027-01-10" } });
    fireEvent.click(screen.getByText("Save owner"));
    expect(onOwner).toHaveBeenCalledWith({ due: "2027-01-10" });
    vi.unstubAllGlobals();
  });
  it("keeps an old text owner when only the due date changes", async () => {
    people([{ id: "u-bo", name: "Bo Builder" }]);
    const onOwner = vi.fn();
    withQuery(<FindingPage {...fp} f={detail({ owner: "old text", ownerId: null })} onOwner={onOwner} />);
    await screen.findByRole("combobox");
    fireEvent.change(screen.getByLabelText("Due"), { target: { value: "2027-01-10" } });
    fireEvent.click(screen.getByText("Save owner"));
    expect(onOwner).toHaveBeenCalledWith({ due: "2027-01-10" });
    vi.unstubAllGlobals();
  });
  it("keeps the picked person when a search hides them", async () => {
    people(Array.from({ length: 12 }, (_, i) => ({ id: `u${i}`, name: i === 1 ? "Bob" : `Person ${i}` })));
    withQuery(<FindingPage {...fp} f={detail()} onOwner={vi.fn()} />);
    const select = (await screen.findByRole("combobox")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: "u1" } });
    fireEvent.change(screen.getByRole("searchbox"), { target: { value: "Person 7" } });
    expect(select.value).toBe("u1");
    vi.unstubAllGlobals();
  });
  it("shows a removed person by name until someone is picked", async () => {
    people([{ id: "u-bo", name: "Bo" }]);
    withQuery(<FindingPage {...fp} f={detail({ owner: "Gone Gary", ownerId: "u-gone" })} onOwner={vi.fn()} />);
    expect(await screen.findByRole("option", { name: /Gone Gary \(no longer in OmniKrux/ })).toBeTruthy();
    vi.unstubAllGlobals();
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
    const submit = screen.getAllByText("Accept risk", { selector: "button" })[1] as HTMLButtonElement;
    expect(submit.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "Fixed next sprint" } });
    fireEvent.change(screen.getByLabelText("Accept until"), { target: { value: "2028-01-01" } });
    expect(submit.disabled).toBe(true);
    fireEvent.change(screen.getByLabelText("Accept until"), { target: { value: "2026-12-31" } });
    expect(submit.disabled).toBe(false);
    fireEvent.click(submit);
    expect(onAccept).toHaveBeenCalledWith({ reason: "Fixed next sprint", until: "2026-12-31" });
  });
  it("closes the accept form with Escape, returns focus and keeps a half-written reason", () => {
    render(<FindingPage {...fp} f={detail()} />);
    const opener = screen.getByText("Accept risk") as HTMLButtonElement;
    fireEvent.click(opener);
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "half" } });
    fireEvent.keyDown(screen.getByLabelText("Reason"), { key: "Escape" });
    expect(screen.queryByLabelText("Reason")).toBeNull();
    expect(document.activeElement).toBe(opener);
    fireEvent.click(opener);
    expect((screen.getByLabelText("Reason") as HTMLTextAreaElement).value).toBe("half");
  });
  it("says why Accept risk is off beside the button", () => {
    render(<FindingPage {...fp} f={detail()} />);
    fireEvent.click(screen.getByText("Accept risk"));
    expect(screen.getByText("Add a reason first")).toBeTruthy();
  });
  it("shows Hidden for Viewers instead of an owner, and a source link only over https", () => {
    render(<FindingPage {...fp} f={detail({ namesHidden: true, sourceUrl: "https://git.example/acme/web/-/blob/main/Dockerfile#L3" })} />);
    expect(screen.getByText("Hidden for Viewers")).toBeTruthy();
    expect(screen.getByText(/Open in/).getAttribute("href")).toMatch(/^https:/);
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
    expect(onExclude).toHaveBeenCalledWith("c1", ["old", "acme/scratch"], expect.any(Function));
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

describe("Layout without the Kubernetes app", () => {
  it("hides the Clusters tab unless a cluster was already read", () => {
    hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("secops")], available: [] };
    const base = { page: "images", scan: { state: "idle" } as never, canScan: true, admin: true, onScan: vi.fn() } as const;
    const { unmount } = render(<Layout {...base} counts={{ findings: null, repos: null, clusters: null }}>x</Layout>);
    expect(screen.queryByRole("link", { name: /Clusters/ })).toBeNull();
    unmount();
    render(<Layout {...base} counts={{ findings: null, repos: null, clusters: "2" }}>x</Layout>);
    expect(screen.getByRole("link", { name: /Clusters/ })).toBeTruthy();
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

describe("Connections, deleted by someone else and refused excludes", () => {
  const conn = { id: "c1", platform: "GitHub", label: "acme", mode: "all" as const, excludes: [] as string[], repos: [], reads: "GitHub Actions", error: null };
  const base = { canEdit: true, onConnect: vi.fn(), onMode: vi.fn(), onChoose: vi.fn(), onEdit: vi.fn(), onRemove: vi.fn() };
  it("keeps the typed exclude until the save went through", () => {
    let done: (() => void) | undefined;
    render(<Connections {...base} connections={[conn]} onExclude={(_i, _e, d) => { done = d; }} />);
    const box = screen.getByLabelText("Exclude a repo, as owner/name") as HTMLInputElement;
    fireEvent.change(box, { target: { value: "acme/scratch" } });
    fireEvent.click(screen.getByText("+ Add exclude"));
    expect(box.value).toBe("acme/scratch"); // refused or still on its way: the text stays
    act(() => done?.());
    expect(box.value).toBe("");
  });
  it("a connection deleted while its Edit window is open stays there, with the text, Save off, and Close works", () => {
    const view = render(<Connections {...base} connections={[conn]} onExclude={vi.fn()} />);
    fireEvent.click(screen.getByLabelText("Edit connection acme"));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "acme renamed" } });
    view.rerender(<Connections {...base} connections={[]} onExclude={vi.fn()} />);
    expect(screen.getByText("This was deleted by someone else. Your text is still here, copy it if you need it.")).toBeTruthy();
    expect((screen.getByLabelText("Name") as HTMLInputElement).value).toBe("acme renamed");
    expect((screen.getByRole("button", { name: "Save" }) as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByText("acme")).toBeNull();
  });
  it("a card with a typed exclude stays, with the text and a notice, when the list drops it; Close lets it go", () => {
    const view = render(<Connections {...base} connections={[conn]} onExclude={vi.fn()} />);
    fireEvent.change(screen.getByLabelText("Exclude a repo, as owner/name"), { target: { value: "acme/scratch" } });
    view.rerender(<Connections {...base} connections={[]} onExclude={vi.fn()} />);
    expect(screen.getByText("This was deleted by someone else. Your text is still here, copy it if you need it.")).toBeTruthy();
    expect((screen.getByLabelText("Exclude a repo, as owner/name") as HTMLInputElement).value).toBe("acme/scratch");
    expect((screen.getByText("+ Add exclude") as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(screen.getByRole("button", { name: "Close" }));
    expect(screen.queryByLabelText("Exclude a repo, as owner/name")).toBeNull();
  });
});

describe("Given by (X158)", () => {
  afterEach(() => cleanup());
  it("names who gave the finding to its owner", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ people: [{ id: "u-ann", name: "Ann Lee" }] }) }) as Response));
    render(<QueryClientProvider client={new QueryClient()}><FindingPage {...fp} f={detail({ owner: "Bo", ownerId: "u-bo", ownerBy: "u-ann" })} /></QueryClientProvider>);
    expect(await screen.findByText("Ann Lee")).toBeTruthy();
    vi.unstubAllGlobals();
  });
});
