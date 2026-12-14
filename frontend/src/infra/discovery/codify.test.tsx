import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import InfraApp from "../InfraApp";

const overview = { accounts: [], has_logins: true, totals: { resources: 9, services: 0, environments: 0, by_provider: { aws: 9 } }, grid: { environments: [], protected: [], services: [] }, not_grouped: { resources: 0, providers: 0 }, needs_look: [], changes: [] };
const state = (id: string, name: string, over: object = {}) => ({ id, name, kind: "service", regions: ["eu-west-1"], count: 2, sure: "sure", reasons: [], accepted: true, environment_id: `e-${id}`, ...over });
const split = (states = [state("s1", "shop"), state("s2", "billing"), state("s3", "draft", { accepted: false })]) =>
  ({ status: "ready", scan_read_at: null, made_at: "2026-12-08T08:05:00Z", no_clear_home: 0, left_out: 0, states });
const run = (over: object = {}) => ({
  id: "run1", status: "running", cancel: false, created_at: "2026-12-08T09:00:00Z", finished_at: null,
  states: [
    { state_id: "s1", name: "shop", step: "planning", changes_left: 3, message: null },
    { state_id: "s2", name: "billing", step: "needs_you", changes_left: null, message: "The login may not read rds:DescribeDBInstances." },
  ], ...over,
});
const question = {
  id: "q1", state_id: "s1", resource_id: "r1", name: "shop-db", type: "aws_db_instance",
  label: "password", message: "AWS never returns it.", suggested: "generate", secrets: [{ id: "k1", name: "shop / db" }],
  choices: [{ id: "generate", label: "Make a new one at the next change", needs: null }, { id: "secret", label: "Read it from a secret", needs: "secret" }, { id: "ignore", label: "Ignore it", needs: "reason" }],
};
const environments = (byHand: string[] = []) => ({ environments: byHand.map(id => ({ id, status: "ready", definitions: [{}] })), suggested: [] });

interface Sent { path: string; body: unknown }
const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value }) as Response;
function api({ latest = null as unknown, questions = [] as unknown[], states = split(), fail = "", members = [] as unknown[], byHand = [] as string[], resource = null as unknown } = {}) {
  const sent: Sent[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const path = url.split("?")[0].replace("/api/infra/", "");
    if (init?.method && init.method !== "GET") {
      sent.push({ path, body: init.body ? JSON.parse(init.body as string) : null });
      return fail ? answer({ detail: { code: "busy", message: fail } }, 409) : answer(path.startsWith("codify") ? run() : {});
    }
    if (path.endsWith("/members")) return answer(members);
    if (resource && path === "resources/r9") return answer(resource);
    const found = { overview, split: states, codify: { run: latest }, questions, environments: environments(byHand) }[path as "overview"];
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

it("writes the accepted states, leaving out one built from definitions", async () => {
  const sent = api({ byHand: ["e-s2"] });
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

it("shows a stopped run with what failed and no Cancel", async () => {
  const states = [
    { state_id: "s1", name: "shop", step: "cancelled", changes_left: null, message: "Writing the code was cancelled." },
    { state_id: "s2", name: "billing", step: "failed", changes_left: null, message: "The plan would delete aws_vpc.old, so nothing was imported." },
  ];
  api({ latest: run({ status: "cancelled", finished_at: "2026-12-08T09:10:00Z", states }) });
  show();
  const region = await screen.findByRole("region", { name: "Run" });
  expect(region.textContent).toContain("0 of 2 states done, 1 failed");
  expect(region.textContent).toContain("Not written");
  expect(region.textContent).toContain("would delete aws_vpc.old");
  expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
});

it("sends the suggested answer, and a secret or a reason only when the choice needs one", async () => {
  const sent = api({ latest: run({ status: "done" }), questions: [question], fail: "A run is busy with this state." });
  show();
  const form = within(await screen.findByRole("form", { name: "password, shop-db" }));
  await waitFor(() => expect(screen.getByRole("form", { name: "password, shop-db" }).textContent).toContain("in shop"));
  const submit = () => form.getByRole("button", { name: "Answer and plan again" }) as HTMLButtonElement;
  fireEvent.click(submit());
  await waitFor(() => expect(sent).toEqual([{ path: "questions/q1", body: { choice: "generate" } }]));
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
  const row = (id: string, status: string, exception_reason: string | null = null) => ({ resource_id: id, name: id, native_id: id, region: null, type: "aws_sqs_queue", category: "integration", why: null, sure: "sure", status, exception_reason });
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
    return url.endsWith("/codify") ? answer({ run: latest }) : fake(url, init);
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

it("adopts one resource into an accepted state of its account and opens the run", async () => {
  const resource = { resource: { id: "r9", name: "queue", native_id: "q-1", type: "aws_sqs_queue", kind: null, account_id: "a1", account: "dev", provider: "aws", region: "eu-west-1", current: true, tags: {}, ips: [], related: [], looks: [], cells: {}, status: "not_yet", ownership: { status: "codable", reason: null, parent_id: null } } };
  const sent = api({ resource, states: split([state("s1", "shop", { account_id: "a1" }), state("s2", "other", { account_id: "a2" })]), latest: run({ status: "done" }), questions: [{ ...question, resource_id: "r9" }] });
  show();
  await press("shop-db");
  const pick = await screen.findByRole("combobox", { name: "State to adopt it into" });
  expect(within(pick).queryByRole("option", { name: "other" })).toBeNull();
  fireEvent.change(pick, { target: { value: "s1" } });
  await press("Adopt");
  await waitFor(() => expect(sent).toEqual([{ path: "codify/adopt", body: { resource_id: "r9", state_id: "s1" } }]));
  // The panel closes, so it never sits over the new run with the old status.
  await waitFor(() => expect(screen.queryByRole("complementary", { name: "Resource queue" })).toBeNull());
});

it("puts what holds the code back before the homes to pick, 20 at a time", async () => {
  const home = (i: number) => ({ ...question, id: `h${i}`, kind: "two_states", label: "State", name: `loose-${i}`, choices: [{ id: `s${i}`, label: `Home ${i}`, needs: null }] });
  api({ latest: run({ status: "done" }), questions: [...Array.from({ length: 25 }, (_, i) => home(i)), question] });
  show();
  const cards = await screen.findAllByRole("form");
  expect(cards).toHaveLength(20);
  expect(cards[0].getAttribute("aria-label")).toBe("password, shop-db");
  await press("Show more (6 left)");
  expect(screen.getAllByRole("form")).toHaveLength(26);
});

it("lists what will be written and sends only the ticked states", async () => {
  const sent = api();
  show();
  fireEvent.click(await screen.findByRole("checkbox", { name: /billing/ }));
  expect(screen.getByText(/1 state is not accepted yet\./)).toBeTruthy();
  await press("Write the code for 1 state");
  await waitFor(() => expect(sent).toEqual([{ path: "codify", body: { state_ids: ["s1"] } }]));
});

it("keeps the raw log behind a toggle and retries one state", async () => {
  const states = [{ state_id: "s1", name: "shop", step: "failed", changes_left: null, message: "The provider could not be downloaded.", log: "Client.Timeout exceeded" }];
  const sent = api({ latest: run({ status: "done", states }) });
  show();
  const region = await screen.findByRole("region", { name: "Run" });
  expect(within(region).getByText("Show the log").closest("details")!.open).toBe(false);
  expect(screen.getByRole("checkbox", { name: "shop, 2 resources" })).toBeTruthy();
  await press("Retry shop");
  await waitFor(() => expect(sent).toEqual([{ path: "codify", body: { state_ids: ["s1"] } }]));
});

it("says a finished state is out of date, links it and counts what is in it", async () => {
  const states = [{ state_id: "s1", name: "shop", step: "done", changes_left: 0, message: null, environment_id: "e-s1", gone: 2, in_code: 12, exceptions: 1, needs_you: 1 }];
  api({ latest: run({ status: "done", states }), questions: [question] });
  show();
  const region = await screen.findByRole("region", { name: "Run" });
  expect(region.textContent).toContain("Out of date: 2 resources no longer exist.");
  expect(region.textContent).not.toContain("0 changes");
  expect(region.textContent).toContain("12 in code, 1 exception, 1 needs you");
  expect(within(region).getByRole("link", { name: "shop" }).getAttribute("href")).toBe("#/infra/build/e-s1");
  await press("1 needs you");
  await waitFor(() => expect(document.activeElement?.textContent).toBe("password"));
});

it("counts the questions at the top, names a home question and the secret answers", async () => {
  const home = { ...question, id: "h1", kind: "two_states", label: "State", name: "system", cluster: "shop-eks", region: "eu-west-1", secrets: [] };
  api({ latest: run({ status: "done" }), questions: [home] });
  show();
  await press("1 question needs you");
  await waitFor(() => expect(document.activeElement?.id).toBe("infra-questions"));
  expect(screen.getByRole("heading", { name: "Which state does system belong to?" })).toBeTruthy();
  const text = screen.getByRole("form").textContent;
  expect(text).toContain("node group of cluster shop-eks, eu-west-1");
  expect(text).toContain("Read it from a secret");
});

it("says what was saved and moves to the next question", async () => {
  api({ latest: run({ status: "done" }), questions: [question, { ...question, id: "q2", kind: "failed", label: "token", name: "shop-api" }] });
  show();
  const first = within(await screen.findByRole("form", { name: "password, shop-db" }));
  fireEvent.click(first.getByRole("button", { name: "Answer and plan again" }));
  expect(await screen.findByText("Saved: shop-db, Make a new one at the next change.")).toBeTruthy();
  await waitFor(() => expect(document.activeElement?.textContent).toBe("token"));
});

it("says how many resources are left out and opens that list", async () => {
  api({ latest: run({ status: "done" }), states: { ...split(), left_out: 3 } });
  show();
  expect((await screen.findByRole("link", { name: "See them" })).getAttribute("href")).toBe("#/infra/split/left_out");
  expect(screen.getByText(/3 resources are left out\./)).toBeTruthy();
});

it("drops the run's old count of questions for the one of now", async () => {
  const states = [{ state_id: "s1", name: "shop", step: "needs_you", changes_left: null, message: "2 resources need you.", in_code: 3, needs_you: 1 }];
  api({ latest: run({ status: "done", states }) });
  show();
  const region = await screen.findByRole("region", { name: "Run" });
  expect(region.textContent).toContain("3 in code, 1 needs you");
  expect(region.textContent).not.toContain("2 resources need you");
});

const many = (n: number) => Array.from({ length: n }, (_, i) => ({ ...question, id: `m${i}`, resource_id: `r${i}`, name: `db-${i}`, kind: "never_returned", suggested: null }));

it("answers many identical questions at once, with a typed secret that is sent once and cleared", async () => {
  const sent = api({ latest: run({ status: "done" }), questions: many(12) });
  show();
  const group = within(await screen.findByRole("form", { name: "12 resources ask: password" }));
  fireEvent.click(group.getByRole("checkbox", { name: /db-3/ }));
  fireEvent.click(group.getByLabelText("Read it from a secret"));
  fireEvent.click(group.getByLabelText("Add a new secret"));
  expect((group.getByRole("button", { name: "Answer 11" }) as HTMLButtonElement).disabled).toBe(true);
  fireEvent.change(group.getByLabelText("Secret name"), { target: { value: "db_pass" } });
  const value = group.getByLabelText("Secret value") as HTMLInputElement;
  expect(value.type).toBe("password");
  fireEvent.change(value, { target: { value: "s3cret-value" } });
  fireEvent.click(group.getByRole("button", { name: "Answer 11" }));
  await waitFor(() => expect(sent).toHaveLength(1));
  const body = sent[0].body as { question_ids: string[]; answer: unknown };
  expect(sent[0].path).toBe("questions-many");
  expect(body.question_ids).toHaveLength(11);
  expect(body.question_ids).not.toContain("m3");
  expect(body.answer).toEqual({ choice: "secret", new_secret: { name: "db_pass", value: "s3cret-value" } });
  expect(document.body.textContent).not.toContain("s3cret-value");
});

it("lists the answered questions folded, shows a secret by name and changes an answer", async () => {
  const done = { ...many(1)[0], answer: { choice: "secret", label: "Read it from a secret", secret_id: "k1", secret_name: "shop / db", reason: null }, answered_at: "2026-12-08T09:30:00Z", changeable: true, write_again: false };
  const sent = api({ latest: run({ status: "done" }) });
  const base = globalThis.fetch;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => (String(url).includes("questions-answered") ? answer([done]) : base(url, init))));
  show();
  const summary = await screen.findByText(/Answered \(1\) in shop/);
  expect(summary.closest("details")?.open).toBe(false);
  expect(summary.closest("details")?.textContent).toContain("secret shop / db");
  await press("Change the answer for db-0");
  const form = within(await screen.findByRole("form", { name: "Change the answer for db-0" }));
  expect((form.getByLabelText("Read it from a secret") as HTMLInputElement).checked).toBe(true);
  expect((form.getByLabelText("Secret to read from") as HTMLSelectElement).value).toBe("k1");
  fireEvent.click(form.getByLabelText("Make a new one at the next change"));
  fireEvent.click(form.getByRole("button", { name: "Save the new answer" }));
  await waitFor(() => expect(sent).toEqual([{ path: "questions/m0/change", body: { choice: "generate" } }]));
});

const resourceR9 = { resource: { id: "r9", name: "queue", native_id: "q-1", type: "aws_sqs_queue", kind: null, account_id: "a1", account: "dev", provider: "aws", region: "eu-west-1", current: true, tags: {}, ips: [], related: [], looks: [], cells: {}, status: "not_yet", ownership: { status: "codable", reason: null, parent_id: null } } };
const answered = (secret_id: string) => ({ ...many(1)[0], answer: { choice: "secret", label: "Read it from a secret", secret_id, secret_name: "shop / db", reason: null }, answered_at: "2026-12-08T09:30:00Z", changeable: true, write_again: false });
function withAnswered(list: unknown[]) {
  const sent = api({ latest: run({ status: "done" }) });
  const base = globalThis.fetch;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => (String(url).includes("questions-answered") ? answer(list) : base(url, init))));
  return sent;
}

it("still lists the states to write after a cancelled run, and leaves out the unticked one", async () => {
  const sent = api({ latest: run({ status: "cancelled", finished_at: "2026-12-08T09:10:00Z" }) });
  show();
  fireEvent.click(await screen.findByRole("checkbox", { name: /billing/ }));
  expect(screen.getByRole("checkbox", { name: /shop/ })).toBeTruthy();
  await press("Write the code for 1 state");
  await waitFor(() => expect(sent).toEqual([{ path: "codify", body: { state_ids: ["s1"] } }]));
});

it.each([["done", "queue added to shop."], ["failed", "queue is not in code yet: writing shop did not finish."]])("says what Adopt did once the run for that state ends (%s)", async (step, said) => {
  api({ resource: resourceR9, states: split([state("s1", "shop", { account_id: "a1" })]), latest: run({ status: "done", states: [{ state_id: "s1", name: "shop", step, changes_left: 0, message: null }] }), questions: [{ ...question, resource_id: "r9" }] });
  show();
  await press("shop-db");
  fireEvent.change(await screen.findByRole("combobox", { name: "State to adopt it into" }), { target: { value: "s1" } });
  await press("Adopt");
  expect(await screen.findByText(said)).toBeTruthy();
});

it("drops a removed secret from an answer and says so", async () => {
  withAnswered([answered("gone")]);
  show();
  expect((await screen.findByText(/Answered \(1\) in shop/)).closest("details")?.textContent).toContain("secret removed");
  await press("Change the answer for db-0");
  const form = within(await screen.findByRole("form", { name: "Change the answer for db-0" }));
  expect((form.getByLabelText("Secret to read from") as HTMLSelectElement).value).toBe("");
  expect((form.getByRole("button", { name: "Save the new answer" }) as HTMLButtonElement).disabled).toBe(true);
});

it("focuses the form to change an answer and gives the focus back on Cancel or Escape", async () => {
  withAnswered([answered("k1")]);
  show();
  const name = "Change the answer for db-0";
  for (const leave of ["cancel", "escape"]) {
    await press(name);
    const form = await screen.findByRole("form", { name });
    expect(form.contains(document.activeElement)).toBe(true);
    if (leave === "cancel") fireEvent.click(within(form).getByRole("button", { name: "Cancel" }));
    else fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name })));
  }
});

it("gives the focus back to the resource name when its panel closes", async () => {
  api({ resource: resourceR9, latest: run({ status: "done" }), questions: [{ ...question, resource_id: "r9" }] });
  show();
  const opener = await screen.findByRole("button", { name: "shop-db" });
  opener.focus();
  fireEvent.click(opener);
  fireEvent.keyDown(await screen.findByRole("complementary"), { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("complementary")).toBeNull());
  await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "shop-db" })));
});
