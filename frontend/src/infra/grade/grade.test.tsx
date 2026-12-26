import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import InfraApp from "../InfraApp";
import { pulledBy } from "./Grade";
import { grantsFixture } from "../../test/grants";
import type { Finding, Summary } from "./api";

const summary = (over: Partial<Summary> = {}): Summary => ({
  score: 72, letter: "C", checked: 40, not_checked: 2, resources: 12, not_checked_why: [{ rule: "db-public", title: "Database open to the internet", service: "RDS", reason: "Access denied." }],
  counts: { high: 1, medium: 0, low: 0 }, categories: [{ category: "security", score: 50, letter: "F", open: 1 }, { category: "cost", score: 100, letter: "A", open: 0 }],
  states: [{ environment_id: "e1", name: "prod", score: 72, letter: "C", open: 1 }], graded_at: new Date().toISOString(), ...over,
});
const finding: Finding = {
  id: "f1", rule: "r", title: "SSH is open to the internet", why: "Anyone can try to log in.", fix: "Limit the source range.", category: "security", severity: "high", status: "open",
  resource_id: "res1", resource_name: "web-sg", resource_type: "aws_security_group", provider: "aws", region: "eu-west-1", environment_id: "e1", environment_name: "prod",
  found_at: new Date().toISOString(), dismissed_by: null, dismissed_at: null, reason: null,
};

let grade: Summary;
let items: Finding[];
let saving: { usd: number; unknown: number } | undefined;
let calls: { method: string; url: string; body?: unknown }[];
beforeEach(() => {
  grade = summary(); items = [finding]; saving = undefined; calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;
    if (url === "/api/hub/me") return answer({ grants: grantsFixture.current });
    if (method === "POST") { items = []; return answer({ ...finding, status: "dismissed" }); }
    if (url.startsWith("/api/infra/grade/findings")) return answer({ items, total: items.length, saving });
    if (url.startsWith("/api/infra/grade")) return answer(grade);
    if (url === "/api/infra/resources/res1") return answer({ resource: { id: "res1", name: "web-sg", type: "aws_security_group", provider: "aws", account: "main", scope: "1", native_id: "sg-1", tags: {}, current: true, ips: [], first_seen: null, last_seen: null }, detail: null });
    if (url === "/api/infra/overview") return answer({ accounts: [], has_logins: true, totals: { resources: 0, services: 0, environments: 0, by_provider: {} }, grid: { environments: [], protected: [], services: [] }, not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [] });
    return answer({ detail: { code: "not_found", message: "No such thing." } }, 404);
  }));
});
const open = (hash = "#/infra/grade") => { location.hash = hash; return render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><InfraApp /></QueryClientProvider>); };
afterEach(() => { cleanup(); vi.unstubAllGlobals(); location.hash = ""; });

describe("grade", () => {
  it("names the category that pulls the grade down, and none when nothing is open", () => {
    expect(pulledBy(summary())).toBe("Security has the lowest score: 1 open finding.");
    expect(pulledBy(summary({ categories: [{ category: "cost", score: 100, letter: "A", open: 0 }] }))).toBeNull();
  });

  it("dismisses a finding only with a reason", async () => {
    open();
    const card = within((await screen.findByRole("heading", { name: "SSH is open to the internet" })).closest("li")!);
    expect(screen.getByText("2 rules could not run, so they are not counted")).toBeTruthy();
    fireEvent.click(card.getByRole("button", { name: "Dismiss" }));
    const send = card.getByRole("button", { name: "Dismiss finding" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true);
    fireEvent.change(card.getByLabelText("Why is this fine?"), { target: { value: " jump host " } });
    fireEvent.click(send);
    await screen.findByText("Dismissed: SSH is open to the internet on web-sg");
    expect(calls.find(c => c.method === "POST")).toMatchObject({ url: "/api/infra/grade/findings/f1/dismiss", body: { reason: "jump host" } });
    await screen.findByText("No findings. 40 rules passed across 12 resources.");
  });

  it("puts a finding aside for a number of days or until a date", async () => {
    open();
    const soon = new Date(Date.now() + 10 * 864e5).toISOString().slice(0, 10);
    const card = within((await screen.findByRole("heading", { name: "SSH is open to the internet" })).closest("li")!);
    fireEvent.click(card.getByRole("button", { name: "Dismiss" }));
    fireEvent.change(card.getByLabelText("Why is this fine?"), { target: { value: "later" } });
    fireEvent.change(card.getByLabelText("How long"), { target: { value: "date" } });
    const send = card.getByRole("button", { name: "Dismiss finding" }) as HTMLButtonElement;
    expect(send.disabled).toBe(true); // a date must be picked
    fireEvent.change(card.getByLabelText("Last day it stays aside"), { target: { value: soon } });
    fireEvent.click(send);
    await screen.findByText("Dismissed: SSH is open to the internet on web-sg");
    expect(calls.find(c => c.method === "POST")).toMatchObject({ body: { reason: "later", until: soon } });
  });

  it("says one rule once for many resources and dismisses them all with one reason", async () => {
    items = [finding, { ...finding, id: "f2", resource_id: "res2", resource_name: "db-sg" }];
    open();
    expect(await screen.findByRole("heading", { name: /SSH is open to the internet on 2 resources/ })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "db-sg" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Show all 2" }));
    expect(screen.getByRole("button", { name: "db-sg" })).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Dismiss all 2" }));
    fireEvent.change(screen.getByLabelText("Why are these 2 fine?"), { target: { value: "lab" } });
    fireEvent.click(screen.getByRole("button", { name: "Dismiss findings" }));
    await screen.findByText("Dismissed 2: SSH is open to the internet");
    expect(calls.filter(c => c.method === "POST").map(c => [c.url, c.body])).toEqual(
      ["f1", "f2"].map(id => [`/api/infra/grade/findings/${id}/dismiss`, { reason: "lab" }]));
  });

  it("gives no number where only tag rules apply, and names the rules not run", async () => {
    grade = summary({ score: null, letter: null, tags_only: true });
    items = [];
    open("#/infra/resource/res1");
    expect(await screen.findByText("Only tag rules apply to this, so it has no score")).toBeTruthy();
    expect(screen.getByText("Not run: Database open to the internet. Access denied.")).toBeTruthy();
  });

  it("says what a cost finding saves a month, or that the price is not known, and sums them", async () => {
    const cost = { ...finding, category: "cost", severity: "low" as const };
    items = [{ ...cost, id: "c1", rule: "unattached-disk", title: "Disk attached to nothing", saves_usd: 12 }, { ...cost, id: "c2", rule: "old-snapshot", title: "Old snapshot", saves_usd: null }, finding];
    saving = { usd: 12, unknown: 1 };
    open();
    expect(await screen.findByText("About $12.00 a month, public list price")).toBeTruthy();
    expect(screen.getAllByText("Price not known")).toHaveLength(1);
    expect(screen.getByText(/Cleaning these up saves about \$12\.00 a month. 1 has no known price./)).toBeTruthy();
  });

  it.each([
    [{ usd: 0, unknown: 3 }, "3 have no known price.", /saves about/],
    [{ usd: 12, unknown: 0 }, /saves about \$12\.00 a month\./, /no known price/],
  ])("says only what is true in the sum line: %o", async (sum, shown, hidden) => {
    items = [{ ...finding, category: "cost", severity: "low" as const, saves_usd: sum.usd || null }];
    saving = sum;
    open();
    expect(await screen.findByText(shown)).toBeTruthy();
    expect(screen.queryByText(hidden)).toBeNull();
  });

  it("offers an operator of a state-bucket environment no Dismiss or Fix", async () => {
    grantsFixture.current = [{ app: "infra", role: "operator", scope: {} }];
    items = [{ ...finding, environment_service: "omnikrux-state", fixable: true }];
    open();
    const card = within((await screen.findByRole("heading", { name: "SSH is open to the internet" })).closest("li")!);
    expect(card.queryByRole("button", { name: "Dismiss" })).toBeNull();
    expect(card.queryByRole("button", { name: /^Fix/ })).toBeNull();
  });

  it("asks for a state's findings when the state is chosen", async () => {
    open();
    fireEvent.click(await screen.findByRole("button", { name: /prod/ }));
    await waitFor(() => expect(calls.some(c => c.url === "/api/infra/grade/findings?environment=e1&status=open")).toBe(true));
  });

  it("never shows a grade before a scan", async () => {
    grade = summary({ score: null, letter: null, graded_at: null, states: [] });
    open();
    expect(await screen.findByText(/Scan an account to grade it/)).toBeTruthy();
    expect(screen.queryByText(/of 100/)).toBeNull();
  });

  it("shows one resource's grade in the Inspector and its link closes the panel", async () => {
    grade = summary({ score: null, letter: null });
    items = [];
    open("#/infra/resource/res1");
    expect(await screen.findByText("Not graded: no rule could run on this resource")).toBeTruthy();
    expect(calls.some(c => c.url === "/api/infra/grade?resource=res1")).toBe(true);
    fireEvent.click(screen.getByRole("link", { name: "Open the Grade page" }));
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });

  it("reads the grade again after a scan too quick to be seen running", async () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    location.hash = "#/infra";
    render(<QueryClientProvider client={client}><InfraApp /></QueryClientProvider>);
    await screen.findByRole("link", { name: /Grade 72 of 100/ });
    grade = summary({ score: 80, letter: "B" });
    client.setQueryData(["infra", "overview"], (o: object) => ({ ...o, accounts: [{ id: "a1", provider: "aws", name: "Acme", state: "ok", phase: null, updated_at: new Date().toISOString(), tried_at: null, current: true, resources: 1, scopes: 1, error: null, notices: [], problems: [] }] }));
    expect(await screen.findByRole("link", { name: /Grade 80 of 100/ })).toBeTruthy();
  });

  it("puts the account letter on Overview", async () => {
    open("#/infra");
    expect((await screen.findByRole("link", { name: /Grade 72 of 100/ })).getAttribute("href")).toBe("#/infra/grade");
  });
});
