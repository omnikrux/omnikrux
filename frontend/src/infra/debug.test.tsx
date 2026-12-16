import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { PathOut } from "./api";
import Canvas from "./Canvas";
import { dbPort } from "./PathCheck";
import InfraApp from "./InfraApp";

const iso = (minAgo = 1) => new Date(Date.now() - minAgo * 60_000).toISOString();
const res = (id: string, name: string, kind = "vm") => ({
  id, name, native_id: `i-${id}`, kind, type: "ec2:instance", provider: "aws", account_id: "a1", account: "AWS 1234", scope: "1234", region: "eu-west-1",
  state: "running", service: "orders", environment: "prod", tags: {}, ips: [], current: true,
});
const overview = {
  accounts: [{ id: "a1", provider: "aws", name: "AWS 1234", state: "ok", phase: null, updated_at: iso(), tried_at: iso(), current: true, resources: 2, scopes: 1, error: null, notices: [], problems: [] }],
  has_logins: true, totals: { resources: 2, services: 1, environments: 1, by_provider: { aws: 2 } },
  grid: { environments: ["prod"], protected: [], services: [{ name: "orders", team: null, cells: { prod: { resources: 2, providers: ["aws"], regions: [["eu-west-1", 2]], current: true } } }] },
  not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [],
};
const blocked: PathOut = {
  verdict: "blocked", sentence: "web-1 cannot reach db-1 on TCP 5432.", reasons: [], note: null, fetched_at: iso(), error: null, protocol: "tcp", port: 5432,
  a: { id: "r1", name: "web-1", kind: "vm", provider: "aws" }, b: { id: "r3", name: "db-1", kind: "database", provider: "aws" },
  hops: [
    { side: "from", name: "security group web-sg", native_id: "sg-web", resource_id: null, verdict: "allow", text: "Allowed by rule 1: Allow all out" },
    { side: "to", name: "security group db-sg", native_id: "sg-db", resource_id: null, verdict: "deny", text: "No rule in db-sg allows TCP 5432 from 10.0.1.0/24" },
  ],
};
const canvas = {
  title: "vpc-main", grouped: false, note: null, fetched_at: iso(), error: null, notes: ["Peering to another account is not drawn."],
  blocks: [
    { id: "vpc", name: "vpc-main", kind: "network", parent: null, resource_id: "n1" },
    { id: "sub", name: "subnet-a", kind: "subnet", parent: "vpc", resource_id: null },
    { id: "i-1", name: "web-1", kind: "vm", parent: "sub", resource_id: "r1" },
    { id: "sg-db", name: "db-sg", kind: "other", parent: "vpc", resource_id: null },
    { id: "db", name: "db-1", kind: "database", parent: "sub", resource_id: "r3" },
  ],
  lines: [{ a: "i-1", b: "db", kind: "rule", label: "5432" }],
};
let answers: Record<string, () => unknown>;
let posted: unknown;
function serve() {
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;
    if (init?.method === "POST") { posted = JSON.parse(String(init.body)); return answer(answers.path()); }
    if (url === "/api/infra/overview") return answer(overview);
    if (url.startsWith("/api/infra/search")) return answer({ total: 2, groups: [{ service: "orders", resources: [res("r1", "web-1"), res("r3", "db-1", "database")] }], stale_accounts: [] });
    const one = /^\/api\/infra\/resources\/(\w+)$/.exec(url);
    if (one) return answer({ resource: { ...res(one[1], one[1] === "n1" ? "vpc-main" : "web-1", one[1] === "n1" ? "network" : "vm"), native_id: "i-1", created_at: null, first_seen: iso(), last_seen: iso() }, detail: null });
    const key = Object.keys(answers).find(k => url.includes(k));
    return key ? answer(answers[key]()) : answer({ detail: "nope" }, 404);
  }));
}
const wrap = (el: React.ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{el}</QueryClientProvider>);
const ok = { note: null, fetched_at: iso(), error: null };

beforeEach(() => {
  posted = undefined;
  answers = {
    "/detail": () => ({ fields: [], sections: [], fetched_at: null, error: null, rich: false }),
    "cursor=c2": () => ({ ...ok, events: [{ at: iso(500), who: "old", action: "Start instances", source_ip: null, raw: {}, failed: false }], next: null, window: "90 days", seen: [] }),
    "/changes": () => ({ ...ok, events: [{ at: iso(10), who: "ana", action: "Stop instances", source_ip: "203.0.113.9", raw: { eventName: "StopInstances" }, failed: true }], next: "c2", window: "90 days", seen: [{ at: iso(5), text: "OmniKrux saw its state change from running to stopped" }] }),
    "/health": () => ({ ...ok, state: "running", checks: [{ name: "System status check", status: "bad", text: "Impaired" }] }),
    "/access": () => ({
      reach: { ...ok, lines: [{ text: "It has no public address.", tone: "info", native_id: null, resource_id: null }] },
      act: { ...ok, total: 60, notes: ["Inline policies are not read."], grants: Array.from({ length: 60 }, (_, i) => ({ who: `Role r${i}`, can: "can stop it", via: "a policy", native_id: null, resource_id: null, unsure: i === 0 ? "a condition applies: aws:SourceIp" : null, deny: false })) },
    }),
    "/canvas": () => canvas,
    path: () => blocked,
  };
  serve();
  location.hash = "#/infra/resource/r1";
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); location.hash = "#/infra"; });

describe("resource tabs", () => {
  it("reads each tab only when opened and shows its parts", async () => {
    wrap(<InfraApp />);
    await screen.findByRole("dialog", { name: "Resource web-1" });
    expect(vi.mocked(fetch).mock.calls.some(c => String(c[0]).includes("/health"))).toBe(false);
    const tabs = screen.getByRole("tablist");
    fireEvent.keyDown(tabs, { key: "ArrowRight" });
    expect(await screen.findByText("Stop instances", { exact: false })).toBeTruthy();
    expect(screen.getByText("Failed")).toBeTruthy();
    expect(screen.getByText("Seen by OmniKrux")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Raw event: Stop instances" }));
    expect(within(screen.getByRole("dialog", { name: "Raw event" })).getByText(/StopInstances/)).toBeTruthy();
    fireEvent.click(within(screen.getByRole("dialog", { name: "Raw event" })).getByRole("button", { name: "Close" }));
    fireEvent.click(screen.getByRole("button", { name: "Load more" }));
    expect(await screen.findByText("old")).toBeTruthy();
    fireEvent.click(screen.getByRole("tab", { name: "Health" }));
    expect(await screen.findByText("Problem")).toBeTruthy();
        fireEvent.click(screen.getByRole("tab", { name: "Networking and security" }));
    expect(await screen.findByText("It has no public address.")).toBeTruthy();
    expect(screen.getByText(/a condition applies: aws:SourceIp/)).toBeTruthy();
    expect(screen.queryByText("Role r55")).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show all 60" }));
    expect(screen.getByText("Role r55")).toBeTruthy();
  });

  it("shows an error together with the kept answer and its age", async () => {
    answers["/health"] = () => ({ state: "running", checks: [{ name: "System status check", status: "ok", text: "Passed" }], note: null, fetched_at: iso(30), error: { code: "no_permission", message: "Grant ec2:DescribeInstanceStatus to this AWS login." } });
    wrap(<InfraApp />);
    fireEvent.click(await screen.findByRole("tab", { name: "Health" }));
    expect(await screen.findByText("Grant ec2:DescribeInstanceStatus to this AWS login.")).toBeTruthy();
    expect(screen.getByText("OK")).toBeTruthy();
    expect(screen.getByText("Updated 30 min ago")).toBeTruthy();
  });
});

describe("path check", () => {
  it("picks A and B, then shows the blocked verdict and the hop text", async () => {
    location.hash = "#/infra";
    wrap(<InfraApp />);
    fireEvent.click(await screen.findByRole("button", { name: "Can A reach B?" }));
    const dlg = screen.getByRole("dialog", { name: "Check a path" });
    const [from, to] = within(dlg).getAllByRole("textbox");
    fireEvent.change(from, { target: { value: "web" } });
    fireEvent.click(await within(dlg).findByRole("button", { name: /web-1/ }));
    fireEvent.change(within(dlg).getByRole("textbox"), { target: { value: "db" } });
    expect(to).toBeTruthy();
    fireEvent.click(await within(dlg).findByRole("button", { name: /db-1/ }));
    fireEvent.change(within(dlg).getByLabelText("Port"), { target: { value: "5432" } });
    fireEvent.click(within(dlg).getByRole("button", { name: "Check path" }));
    expect(await within(dlg).findByText("web-1 cannot reach db-1 on TCP 5432.")).toBeTruthy();
    expect(within(dlg).getByText("Blocked")).toBeTruthy();
    expect(within(dlg).getByText(/No rule in db-sg allows TCP 5432/)).toBeTruthy();
    expect(posted).toEqual({ a: "r1", b: "r3", port: 5432, protocol: "tcp" });
    // The answer belongs to the question: a changed port clears it.
    fireEvent.change(within(dlg).getByLabelText("Port"), { target: { value: "5433" } });
    await waitFor(() => expect(within(dlg).queryByText("Blocked")).toBeNull());
  });
  it("gives the focus back to Check a path on Escape, and a second Escape closes the resource panel", async () => {
    const user = userEvent.setup();
    wrap(<InfraApp />);
    const panel = await screen.findByRole("dialog", { name: "Resource web-1" });
    const opener = await within(panel).findByRole("button", { name: "Check a path" });
    opener.focus();
    await user.keyboard("{Enter}");
    const dlg = screen.getByRole("dialog", { name: "Check a path" });
    await user.type(within(dlg).getByRole("textbox"), "db");
    await user.click(await within(dlg).findByRole("button", { name: /db-1/ }));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(document.activeElement).toBe(opener));
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("canvas", () => {
  const show = (path: PathOut | null, onOpen = vi.fn()) => { wrap(<Canvas target={{ resource: "n1" }} title="vpc-main" now={new Date()} path={path} onOpen={onOpen} onClose={() => {}} />); return onOpen; };

  it("draws the blocks, the notes, and opens a resource with Enter", async () => {
    const onOpen = show(null);
    expect(await screen.findByText("Peering to another account is not drawn.")).toBeTruthy();
    const block = screen.getByRole("button", { name: /web-1, vm/ });
    block.focus();
    fireEvent.keyDown(block, { key: "Enter" });
    expect(onOpen).toHaveBeenCalledWith("r1");
    expect(screen.getByLabelText(/subnet-a, subnet/)).toBeTruthy();
  });

  it("takes the pointer only once a press turns into a drag, so a click still reaches the block", async () => {
    const taken = vi.fn();
    Element.prototype.setPointerCapture = taken;
    show(null);
    const view = await screen.findByRole("group", { name: /^Canvas\./ });
    fireEvent.pointerDown(view, { pointerId: 1, clientX: 10, clientY: 10 });
    fireEvent.pointerMove(view, { pointerId: 1, clientX: 11, clientY: 10 });
    expect(taken).not.toHaveBeenCalled();
    fireEvent.pointerMove(view, { pointerId: 1, clientX: 40, clientY: 10 });
    expect(taken).toHaveBeenCalled();
    delete (Element.prototype as { setPointerCapture?: unknown }).setPointerCapture;
  });

  it("names no rule on a path that is reachable", async () => {
    show({ ...blocked, verdict: "reachable" });
    await screen.findByText("Peering to another account is not drawn.");
    await waitFor(() => expect(document.querySelector('[data-state="path"]')).toBeTruthy());
    expect(document.querySelector("svg")?.textContent).not.toContain("No rule in db-sg");
  });

  it("draws the blocked hop in red and the rest of the path in green", async () => {
    const container = document.body;
    show(blocked);
    await screen.findByText("Peering to another account is not drawn.");
    await waitFor(() => expect(container.querySelector('[data-state="bad"]')).toBeTruthy());
    expect(container.querySelector('[data-state="bad"]')?.getAttribute("aria-label")).toMatch(/db-sg/);
    expect(container.querySelector('path[data-tone="bad"]')).toBeTruthy();
    expect(container.querySelector("svg")?.textContent).toContain("No rule in db-sg allows TCP 5432");
    expect(container.querySelector('[data-state="path"]')?.getAttribute("aria-label")).toMatch(/web-1/);
  });
});

it("prefills the port each database engine listens on", () => {
  expect(["MySQL 8.4", "MariaDB 11", "SQL Server 2022", "Oracle 19c", "PostgreSQL 16", ""].map(dbPort)).toEqual(["3306", "3306", "1433", "1521", "5432", "5432"]);
});
