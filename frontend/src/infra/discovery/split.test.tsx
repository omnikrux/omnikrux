import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import InfraApp from "../InfraApp";

const account = { id: "a1", provider: "aws", name: "AWS 1234", state: "ok", phase: null, updated_at: "2026-12-08T08:00:00Z", tried_at: null, current: true, resources: 9, scopes: 1, error: null, notices: [], problems: [] };
const code = { in_code: 0, exceptions: 0, needs_you: 0, cloud_made: 3, elsewhere: 1, not_yet: 5, total: 9, planned_at: null };
const overview = (over: object = {}) => ({
  accounts: [account], has_logins: true, code, totals: { resources: 9, services: 0, environments: 0, by_provider: { aws: 9 } },
  grid: { environments: [], protected: [], services: [] }, not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [], ...over,
});
const state = (id: string, name: string, over: object = {}) => ({
  id, name, kind: "service", regions: ["eu-west-1"], count: 2, sure: "sure", reasons: ["tag app"], accepted: false, environment_id: null, ...over,
});
const ready = (over: object = {}) => ({
  status: "ready", scan_read_at: "2026-12-08T08:00:00Z", made_at: "2026-12-08T08:05:00Z", no_clear_home: 1, left_out: 0,
  states: [state("s1", "shop"), state("s2", "billing", { sure: "less_sure", reasons: ["name prefix", "same network"] }), state("f1", "network", { kind: "foundation" })], ...over,
});
const member = (n: number, over: object = {}) => ({ resource_id: `r${n}`, name: `queue-${n}`, native_id: `arn:aws:sqs:eu-west-1:1:q/queue-id-${n}`, region: "eu-west-1", type: "aws_sqs_queue", category: "integration", why: "tag app=shop", sure: "sure", ...over });

interface Sent { method: string; path: string; body: unknown }
const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;

/** A fake API; returns every write the screens sent. */
function api(split: unknown, { over = overview(), members = [member(1), member(2)], fail }: { over?: unknown; members?: unknown[]; fail?: string } = {}) {
  const sent: Sent[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.split("?")[0].replace("/api/infra/", "");
    const method = init?.method ?? "GET";
    if (method !== "GET") {
      sent.push({ method, path, body: init?.body ? JSON.parse(init.body as string) : null });
      return fail ? answer({ detail: { code: "refused", message: fail } }, 409) : answer({});
    }
    if (path === "overview") return answer(over);
    if (path === "split") return answer(split);
    if (path.endsWith("/members")) return answer(url.includes("page=1") ? members : []);
    return answer({ detail: { code: "not_found", message: "Not found." } }, 404);
  }));
  return sent;
}
function show(hash = "#/infra/split") {
  location.hash = hash;
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><InfraApp /></QueryClientProvider>);
}
const press = async (name: string | RegExp) => fireEvent.click(await screen.findByRole("button", { name }));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); location.hash = ""; });

it("shows every status on the home bar and links to the split", async () => {
  api(ready());
  show("#/infra");
  const bar = await screen.findByRole("region", { name: "In code" });
  for (const text of ["In code 0", "In code with exceptions 0", "Needs you 0", "Made by the cloud 3", "Owned elsewhere 1", "Not in code yet 5"]) {
    expect(within(bar).getAllByRole("listitem").map(li => li.textContent?.replace(/\s+/g, " "))).toContain(text);
  }
  expect(bar.textContent).toContain("In code 0 of 9");
  expect(bar.textContent).toContain("No plan has run yet");
  expect(within(bar).getByRole("link", { name: /Split into states/ }).getAttribute("href")).toBe("#/infra/split");
});

it("asks for a scan before anything else", async () => {
  api({ status: "none", scan_read_at: null, made_at: null, states: [], no_clear_home: 0, left_out: 0 }, { over: overview({ accounts: [{ ...account, updated_at: null }], code: undefined }) });
  show();
  expect(await screen.findByRole("heading", { name: "Scan first" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Split into states" })).toBeNull();
});

it("says why when nothing can be coded", async () => {
  api({ status: "none", scan_read_at: null, made_at: null, states: [], no_clear_home: 0, left_out: 0 }, { over: overview({ code: { ...code, not_yet: 0, cloud_made: 8, total: 9 } }) });
  show();
  expect(await screen.findByText(/8 made by the cloud, 1 owned elsewhere/)).toBeTruthy();
});

it("starts a proposal", async () => {
  const sent = api({ status: "none", scan_read_at: null, made_at: null, states: [], no_clear_home: 0, left_out: 0 });
  show();
  await press("Split into states");
  await waitFor(() => expect(sent).toEqual([{ method: "POST", path: "split", body: null }]));
});

it("lists the states with why chips and Less sure, and accepts all", async () => {
  const sent = api(ready());
  show();
  const billing = (await screen.findByRole("button", { name: "billing" })).closest("tr")!;
  expect(billing.textContent).toContain("name prefix");
  expect(billing.textContent).toContain("Less sure");
  expect(screen.getByRole("button", { name: "No clear home" }).closest("tr")!.textContent).toContain("1");
  await press("Accept all");
  await press("Press again to accept 3 states");
  await waitFor(() => expect(sent).toEqual([{ method: "POST", path: "split/accept", body: { all: true } }]));
});

it("merges and accepts the selected states", async () => {
  const sent = api(ready());
  show();
  fireEvent.click(await screen.findByRole("checkbox", { name: "Select shop" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "Select billing" }));
  await press("Merge 2 states");
  fireEvent.change(screen.getByRole("textbox", { name: "Name of the merged state" }), { target: { value: "store" } });
  await press("Merge 2 states");
  await waitFor(() => expect(sent[0]).toEqual({ method: "POST", path: "split/merge", body: { state_ids: ["s2", "s1"], name: "store" } }));
  fireEvent.click(screen.getByRole("checkbox", { name: "Select shop" }));
  await waitFor(() => expect((screen.getByRole("button", { name: "Accept 1 selected" }) as HTMLButtonElement).disabled).toBe(false));
  await press("Accept 1 selected");
  await waitFor(() => expect(sent[1]).toEqual({ method: "POST", path: "split/accept", body: { state_ids: ["s1"] } }));
});

it("renames, splits by type and moves only when Move is pressed", async () => {
  const sent = api(ready());
  show();
  await press("shop");
  await press("Rename");
  fireEvent.change(screen.getByRole("textbox", { name: "New name" }), { target: { value: "store" } });
  await press("Save name");
  await waitFor(() => expect(sent[0]).toEqual({ method: "PATCH", path: "split/states/s1", body: { name: "store" } }));
  await waitFor(() => expect((screen.getByRole("button", { name: "Split by type" }) as HTMLButtonElement).disabled).toBe(false));
  await press("Split by type");
  await press("Press again to split by type");
  await waitFor(() => expect(sent[1]).toEqual({ method: "POST", path: "split/states/s1/split", body: { by: "type" } }));
  // The state is gone, so its panel goes before anything asks for its members again.
  await waitFor(() => expect(screen.queryByRole("complementary", { name: "State shop" })).toBeNull());
  await press("shop");

  const select = await screen.findByRole("combobox", { name: "Move queue-1 to" });
  await waitFor(() => expect((select as HTMLButtonElement).disabled).toBe(false));
  fireEvent.change(select, { target: { value: "left_out" } });
  expect(sent).toHaveLength(2);
  await press("Move");
  await waitFor(() => expect(sent[2]).toEqual({ method: "POST", path: "split/move", body: { resource_ids: ["r1"], to: "left_out" } }));

  await waitFor(() => expect(screen.getByRole("checkbox", { name: /Select all 2 shown/ })).toBeTruthy());
  fireEvent.click(screen.getByRole("checkbox", { name: /Select all 2 shown/ }));
  const many = screen.getByRole("combobox", { name: "Move the selected to" });
  await waitFor(() => expect((many as HTMLButtonElement).disabled).toBe(false));
  fireEvent.change(many, { target: { value: "s2" } });
  await press("Move");
  await waitFor(() => expect(sent[3]).toEqual({ method: "POST", path: "split/move", body: { resource_ids: ["r1", "r2"], to: "s2" } }));
});

it("moves from the Inspector and comes back to the state as it was left", async () => {
  const sent = api(ready());
  show();
  await press("shop");
  fireEvent.click(await screen.findByRole("checkbox", { name: "Select queue-2" }));
  await press("queue-1");
  fireEvent.change(await screen.findByRole("combobox", { name: "Move this resource to" }), { target: { value: "s2" } });
  await press("Move");
  await waitFor(() => expect(sent).toEqual([{ method: "POST", path: "split/move", body: { resource_ids: ["r1"], to: "s2" } }]));
  await waitFor(() => expect((screen.getByRole("checkbox", { name: "Select queue-2" }) as HTMLInputElement).checked).toBe(true));
});

it("never offers to move what is in code or into another account", async () => {
  const states = [state("s1", "shop", { account_id: "a1", account: "one" }), state("s2", "billing", { account_id: "a2", account: "two" })];
  api(ready({ states }), { members: [member(1), member(2, { status: "in_code" })] });
  show();
  await press("shop");
  const select = await screen.findByRole("combobox", { name: "Move queue-1 to" });
  expect(within(select).queryByRole("option", { name: "billing" })).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Move queue-2 to" })).toBeNull();
});

it("shows the refusal of an action", async () => {
  api(ready(), { fail: "That name is taken." });
  show();
  await press("Accept all");
  await press("Press again to accept 3 states");
  expect((await screen.findByRole("alert")).textContent).toContain("That name is taken.");
});

it("keeps an accepted state read only and links it to Build", async () => {
  api(ready({ states: [state("s1", "shop", { accepted: true, environment_id: "env1" })] }));
  show();
  await press("shop");
  expect((await screen.findByRole("link", { name: "Open in Build" })).getAttribute("href")).toBe("#/infra/build/env1");
  expect(await screen.findByRole("button", { name: "queue-1" })).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Rename" })).toBeNull();
  expect(screen.queryByRole("combobox", { name: "Move queue-1 to" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Accept all" })).toBeNull();
});

it("locks an out of date proposal and offers to propose again", async () => {
  const sent = api(ready({ status: "out_of_date" }));
  show();
  expect((await screen.findByRole("button", { name: "Accept all" }) as HTMLButtonElement).disabled).toBe(true);
  await press("shop");
  expect(await screen.findByRole("button", { name: "queue-1" })).toBeTruthy();
  expect(screen.queryByRole("combobox", { name: "Move queue-1 to" })).toBeNull();
  await press("Propose again");
  await waitFor(() => expect(sent).toEqual([{ method: "POST", path: "split", body: null }]));
});

it("shows progress while the split is worked out, and why it failed", async () => {
  api({ status: "running", scan_read_at: null, made_at: null, states: [], no_clear_home: 0, left_out: 0, progress: { done: 1, total: 4 } });
  show();
  expect((await screen.findByRole("progressbar", { name: "Split progress" })).getAttribute("aria-valuenow")).toBe("25");
  cleanup();
  api({ status: "failed", scan_read_at: null, made_at: null, states: [], no_clear_home: 0, left_out: 0, error: { code: "x", message: "The scan was removed." } });
  show();
  expect((await screen.findByRole("alert")).textContent).toContain("The scan was removed.");
  expect(screen.getByRole("button", { name: "Propose again" })).toBeTruthy();
});

it("offers more after a full page, and moves the whole group", async () => {
  const sent = api(ready({ states: [state("s1", "shop", { count: 101 })] }), { members: Array.from({ length: 100 }, (_, n) => member(n)) });
  show();
  await press("shop");
  fireEvent.change(await screen.findByRole("combobox", { name: "Move the whole group to" }), { target: { value: "left_out" } });
  await press("Move");
  await waitFor(() => expect(sent).toEqual([{ method: "POST", path: "split/move", body: { group: { state_id: "s1", q: "" }, to: "left_out" } }]));
  await press("Load more");
  await waitFor(() => expect(screen.queryByRole("button", { name: "Load more" })).toBeNull());
});

it("shows a refusal inside the open state, keeps the focus there and drops it on close", async () => {
  api(ready(), { fail: "The name is already used." });
  show();
  await press("shop");
  const panel = await screen.findByRole("complementary", { name: "State shop" });
  fireEvent.click(within(panel).getByRole("button", { name: "Split by type" }));
  fireEvent.click(within(panel).getByRole("button", { name: "Press again to split by type" }));
  expect((await within(panel).findByRole("alert")).textContent).toContain("already used");
  await waitFor(() => expect(panel.contains(document.activeElement)).toBe(true));
  fireEvent.click(within(panel).getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("alert")).toBeNull());
});

it("cancels an armed Press again with Escape before closing the state, and says when it is accepted", async () => {
  const sent = api(ready());
  show();
  await press("shop");
  const panel = await screen.findByRole("complementary", { name: "State shop" });
  fireEvent.click(within(panel).getByRole("button", { name: "Split by type" }));
  fireEvent.keyDown(within(panel).getByRole("button", { name: "Press again to split by type" }), { key: "Escape" });
  expect(within(panel).getByRole("button", { name: "Split by type" })).toBeTruthy();
  expect(screen.getByRole("complementary", { name: "State shop" })).toBeTruthy();
  fireEvent.click(within(panel).getByRole("button", { name: "Accept this state" }));
  await waitFor(() => expect(sent[0].path).toBe("split/accept"));
  expect(await screen.findByText("shop is accepted.")).toBeTruthy();
});

it("takes only a plain state name and clears the search before closing on Escape", async () => {
  api(ready({ states: [state("s1", "Shop DR!")] }));
  show();
  await press("Shop DR!");
  const panel = await screen.findByRole("complementary", { name: "State Shop DR!" });
  expect(await within(panel).findByText(/queue-id-1, eu-west-1/)).toBeTruthy();
  const search = within(panel).getByRole("searchbox");
  fireEvent.change(search, { target: { value: "queue" } });
  fireEvent.keyDown(search, { key: "Escape" });
  expect((search as HTMLInputElement).value).toBe("");
  fireEvent.click(within(panel).getByRole("button", { name: "Rename" }));
  const name = within(panel).getByRole("textbox", { name: "New name" }) as HTMLInputElement;
  expect(name.value).toBe("shop-dr");
  fireEvent.change(name, { target: { value: "../etc" } });
  expect((within(panel).getByRole("button", { name: "Save name" }) as HTMLButtonElement).disabled).toBe(true);
});

it("says where a resource went, and what an accepted state has lost", async () => {
  api(ready({ states: [state("s1", "shop"), state("s2", "old", { accepted: true, count: 0, gone: 1, environment_id: "env1" })] }));
  show();
  expect(await screen.findByText("1 resource no longer exists")).toBeTruthy();
  await press("shop");
  fireEvent.change(await screen.findByRole("combobox", { name: "Move queue-1 to" }), { target: { value: "left_out" } });
  await press("Move");
  expect(await screen.findByText("Moved 1 resource to Leave out.")).toBeTruthy();
});

it("closes the panel on split by type without asking for the removed state's members", async () => {
  api(ready());
  show();
  await press("shop");
  await screen.findByRole("button", { name: "queue-1" });
  const asked = () => vi.mocked(fetch).mock.calls.filter(([u]) => String(u).includes("states/s1/members")).length;
  const before = asked();
  await press("Split by type");
  await press("Press again to split by type");
  await screen.findByText(/^Split shop by type\./);
  expect(asked()).toBe(before);
});

it("says what a merge and a bulk accept did", async () => {
  api(ready());
  show();
  fireEvent.click(await screen.findByRole("checkbox", { name: "Select shop" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "Select billing" }));
  await press("Merge 2 states");
  fireEvent.change(screen.getByRole("textbox", { name: "Name of the merged state" }), { target: { value: "store" } });
  await press("Merge 2 states");
  expect(await screen.findByText("Merged 2 states into store.")).toBeTruthy();
  await press("Accept all");
  await press("Press again to accept 3 states");
  expect(await screen.findByText("3 states are accepted.")).toBeTruthy();
});

it("shows a refused merge next to its name field", async () => {
  api(ready(), { fail: "The name network is already used." });
  show();
  fireEvent.click(await screen.findByRole("checkbox", { name: "Select shop" }));
  fireEvent.click(screen.getByRole("checkbox", { name: "Select billing" }));
  await press("Merge 2 states");
  fireEvent.change(screen.getByRole("textbox", { name: "Name of the merged state" }), { target: { value: "network" } });
  await press("Merge 2 states");
  const alert = await screen.findByRole("alert");
  expect(alert.parentElement!.contains(screen.getByRole("textbox", { name: "Name of the merged state" }))).toBe(true);
});

it("shows where a state goes in Build, the adopt advice, and one resource in the singular", async () => {
  api(ready({ states: [state("s1", "ci-dev-2", { reasons: ["more of ci-dev (accepted)"], environment_name: "ci/dev-2" })] }));
  show();
  await press("ci-dev-2");
  const panel = screen.getByRole("complementary", { name: "State ci-dev-2" });
  expect(panel.textContent).toContain("Becomes ci/dev-2 in Build");
  expect(panel.textContent).toContain("These look like more of ci-dev, which is accepted");
  await press("No clear home");
  expect(screen.getByRole("complementary", { name: "Bucket No clear home" }).textContent).toContain("Nothing says where it belongs.");
});

it("says why an accepted state cannot be undone while out of date", async () => {
  api(ready({ status: "out_of_date", states: [state("s1", "shop", { accepted: true, environment_id: "e1" })] }));
  show();
  await press("shop");
  expect(screen.getByRole("complementary", { name: "State shop" }).textContent).toContain("Propose again before undoing the accept.");
});
