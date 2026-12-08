import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import InfraApp from "../InfraApp";

const overview = { accounts: [], has_logins: true, totals: { resources: 9, services: 0, environments: 0, by_provider: { aws: 9 } }, grid: { environments: [], protected: [], services: [] }, not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [] };
const state = (id: string, name: string, over: object = {}) => ({ id, name, kind: "service", regions: ["eu-west-1"], count: 2, sure: "sure", reasons: [], accepted: true, environment_id: `e-${id}`, ...over });
const split = (states = [state("s1", "shop"), state("s2", "billing", { code: { in_code: 2, exceptions: 0, needs_you: 0, not_yet: 0 } }), state("s3", "draft", { accepted: false })]) =>
  ({ status: "ready", scan_read_at: null, made_at: "2026-12-08T08:05:00Z", no_clear_home: 0, left_out: 0, states });
const run = (over: object = {}) => ({
  id: "run1", status: "running", started_at: "2026-12-08T09:00:00Z", finished_at: null, error: null,
  states: [
    { state_id: "s1", name: "shop", step: "planning", changes_left: 3, error: null },
    { state_id: "s2", name: "billing", step: "needs_you", changes_left: null, error: { code: "denied", message: "The login may not read rds:DescribeDBInstances." } },
  ], ...over,
});
const question = {
  id: "q1", state_id: "s1", state_name: "shop", resource_id: "r1", resource_name: "shop-db", type: "aws_db_instance",
  title: "The database password", text: "AWS never returns it.", suggested: "later", secrets: [{ id: "k1", name: "shop / db" }],
  choices: [{ id: "later", label: "Make a new one at the next change" }, { id: "secret", label: "Read it from a secret", needs: "secret" }, { id: "ignore", label: "Ignore it", needs: "reason" }],
};

interface Sent { path: string; body: unknown }
const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;
function api({ latest = null as unknown, questions = [] as unknown[], states = split(), fail = "", members = [] as unknown[] } = {}) {
  const sent: Sent[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.split("?")[0].replace("/api/infra/", "");
    if (init?.method && init.method !== "GET") {
      sent.push({ path, body: init.body ? JSON.parse(init.body as string) : null });
      return fail ? answer({ detail: { code: "busy", message: fail } }, 409) : answer({});
    }
    if (path.endsWith("/members")) return answer(members);
    const found = { overview, split: states, codify: latest, questions }[path as "overview"];
    return found === undefined ? answer({ detail: { code: "not_found", message: "Not found." } }, 404) : answer(found);
  }));
  return sent;
}
function show(hash = "#/infra/code") {
  location.hash = hash;
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><InfraApp /></QueryClientProvider>);
}
const press = async (name: string | RegExp) => fireEvent.click(await screen.findByRole("button", { name }));

afterEach(() => { cleanup(); vi.unstubAllGlobals(); location.hash = ""; });

it("writes only the accepted states that have work left", async () => {
  const sent = api();
  show();
  await press("Write the code for 1 state");
  await waitFor(() => expect(sent).toEqual([{ path: "codify", body: { state_ids: ["s1"] } }]));
});

it("asks to accept a state first", async () => {
  api({ states: split([state("s3", "draft", { accepted: false })]) });
  show();
  expect(await screen.findByRole("heading", { name: "Accept a state first" })).toBeTruthy();
});

it("shows each state's step, the changes left and the plain cause, and cancels", async () => {
  const sent = api({ latest: run() });
  show();
  const region = await screen.findByRole("region", { name: "Run" });
  expect(region.textContent).toContain("Planning, 3 changes left");
  expect(region.textContent).toContain("may not read rds:DescribeDBInstances");
  expect(region.textContent).toContain("0 of 2 states done, 1 needs you");
  await press("Cancel");
  await waitFor(() => expect(sent).toEqual([{ path: "codify/run1/cancel", body: null }]));
});

it("never shows a step as still working once the run is over", async () => {
  api({ latest: run({ status: "cancelled", finished_at: "2026-12-08T09:10:00Z" }) });
  show();
  const region = await screen.findByRole("region", { name: "Run" });
  expect(region.textContent).toContain("Not written");
  expect(region.textContent).not.toContain("Planning");
  expect(region.textContent).not.toContain("changes left");
  expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
});

it("sends the suggested answer, and a secret or a reason only when the choice needs one", async () => {
  const sent = api({ latest: run({ status: "done" }), questions: [question], fail: "A run is busy with this state." });
  show();
  const form = within(await screen.findByRole("form", { name: "The database password, shop-db" }));
  const submit = () => form.getByRole("button", { name: "Answer and plan again" }) as HTMLButtonElement;
  fireEvent.click(submit());
  await waitFor(() => expect(sent).toEqual([{ path: "questions/q1", body: { choice: "later" } }]));
  // The refusal shows on the question, and the answer is still there.
  expect((await form.findByRole("alert")).textContent).toContain("A run is busy");

  fireEvent.click(form.getByLabelText("Read it from a secret"));
  expect(submit().disabled).toBe(true);
  fireEvent.change(form.getByLabelText("Secret to read from"), { target: { value: "k1" } });
  fireEvent.click(submit());
  await waitFor(() => expect(sent[1]).toEqual({ path: "questions/q1", body: { choice: "secret", secret_id: "k1" } }));

  await waitFor(() => expect(form.getByLabelText("Ignore it").closest("fieldset")!.disabled).toBe(false));
  fireEvent.click(form.getByLabelText("Ignore it"));
  fireEvent.change(form.getByLabelText("Reason"), { target: { value: "  " } });
  expect(submit().disabled).toBe(true);
  fireEvent.change(form.getByLabelText("Reason"), { target: { value: "Rotated outside" } });
  fireEvent.click(submit());
  await waitFor(() => expect(sent[2]).toEqual({ path: "questions/q1", body: { choice: "ignore", reason: "Rotated outside" } }));
});

it("shows each member's code status and exception reason", async () => {
  const row = (id: string, status: string, exception_reason: string | null = null) => ({ resource_id: id, name: id, type: "aws_sqs_queue", category: "integration", why: null, sure: "sure", status, exception_reason });
  api({ members: [row("done", "in_code"), row("gap", "exceptions", "The password is ignored."), row("stuck", "needs_you"), row("left", "not_yet")] });
  show("#/infra/split");
  await press("shop");
  const text = async (name: string) => (await screen.findByRole("button", { name })).closest("li")!.textContent;
  expect(await text("done")).toContain("In code");
  expect(await text("gap")).toContain("Exception: The password is ignored.");
  expect(await text("stuck")).toContain("Needs you");
  expect(await text("left")).toContain("Not in code yet");
});

it("reads the statuses again when a run ends while another view is open", async () => {
  let latest = run();
  const asked: string[] = [];
  api();
  const fake = fetch;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    asked.push(url.split("?")[0].replace("/api/infra/", ""));
    return url.endsWith("/codify") ? answer(latest) : fake(url, init);
  }));
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  location.hash = "#/infra/split";
  render(<QueryClientProvider client={client}><InfraApp /></QueryClientProvider>);
  await screen.findByRole("link", { name: "Code is being written" });
  const before = asked.filter(p => p === "split").length;
  latest = run({ status: "done" });
  await client.invalidateQueries({ queryKey: ["infra", "codify"] });
  await waitFor(() => expect(asked.filter(p => p === "split").length).toBeGreaterThan(before));
});
