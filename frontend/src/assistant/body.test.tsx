import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { put } from "../features/shell/assistant";
import type { Draft, TurnEvent } from "./api";
import Body from "./Body";
import { chat, reset, send as sendTurn, set as setChat } from "./chat";
import { fill, query } from "./review";

let operator = true;
let served: unknown[] = [];
let history: unknown[] = [];
let convList: unknown[] = [];
let stream: (signal?: AbortSignal) => AsyncGenerator<TurnEvent | { event: "id"; data: string }> = async function* () {};
const post = vi.fn(), write = vi.fn(), marked = vi.fn();
let turns: { text: string; conversation_id?: string }[] = [];
const provider = { id: "p1", kind: "openai_compatible", name: "Fake", base_url: "http://fake:1/v1", scope: "team", owner: null, roles: null, has_key: false, key_last4: "", local: true, on_network: false, data_allow: [], mail_consent: null, cap_tokens: null, cap_per: "everyone", enabled: true, checked_at: null, check_error: null, models: [{ id: "m", tools: "native", context: 8000, found_tools: "native", found_context: 8000, overridden: false }], usage: { used: 1200, cap: null, level: "ok" } };
let shownProvider: typeof provider = provider;
vi.mock("../api/http", () => ({
  getJson: vi.fn(async (url: string) => url.endsWith("/providers") ? { personal_keys: false, providers: [shownProvider] } : url.endsWith("/conversations") ? convList : url.includes("/conversations/") ? { messages: history } : { proposals: served }),
  postJson: (...a: unknown[]) => post(...a), putJson: vi.fn(), patchJson: vi.fn(), deleteEmpty: vi.fn(async () => {}),
  writeJson: (...a: unknown[]) => write(...a), postEmpty: async (...a: unknown[]) => marked(...a),
  failure: (e: unknown) => (e as Error).message, HttpError: class extends Error {},
}));
vi.mock("../api/session", () => ({ useMe: () => ({ data: { grants: [] } }) }));
vi.mock("../api/useCan", () => ({ canDo: () => operator }));
vi.mock("../features/shell/apps", async (orig) => ({ ...(await orig<typeof import("../features/shell/apps")>()), appName: (id: string) => id }));
vi.mock("../features/actions/useActions", () => ({ useStartAction: () => null }));
vi.mock("./api", async (orig) => ({ ...(await orig<typeof import("./api")>()), streamTurn: (b: { text: string }, signal: AbortSignal) => { turns.push(b); return stream(signal); } }));

const draft = (id: string, extra: Partial<Draft> = {}): Draft => ({ id, app: "monitoring", kind: "dashboard_save", title: `Change ${id}`, args: { id: "d1", title: "x" }, destructive: false, production: false, confirm: null, prepared_after: [{ source: "monitoring__dashboards", at: new Date().toISOString() }], conversation_id: "c1", created_at: `2026-12-20T10:0${id}:00Z`, expires_at: "2026-12-21T10:00:00Z", changes: [{ path: "title", before: "a", after: "b" }], route: { plan: "/api/monitoring/dashboards/{id}/plan", method: "PUT", path: "/api/monitoring/dashboards/{id}" }, ...extra });
const wrap = ({ children }: { children: React.ReactNode }) => <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>;
const body = () => render(<Body />, { wrapper: wrap });
beforeEach(() => { convList = []; shownProvider = provider; operator = true; served = []; history = []; localStorage.clear(); localStorage.setItem("omnikrux.assistant.conversation", "c1"); post.mockReset(); write.mockReset(); marked.mockReset(); turns = []; put({ base: { app: "monitoring" }, detail: null, proposals: [], win: { mode: "normal" }, hold: false }); });
afterEach(() => { cleanup(); reset(); put({ base: null, proposals: [] }); });

it("starts with the cursor in the message box", async () => {
  body();
  const box = await screen.findByLabelText("Message the OmniKrux assistant");
  await waitFor(() => expect(document.activeElement).toBe(box));
});

it("says a viewer can ask but not prepare changes", async () => {
  operator = false;
  body();
  expect(await screen.findByText("You can view only, so I can explain but not prepare changes.")).toBeTruthy();
});

it("shows the Changes mode from two prepared changes, oldest first, and goes back to Chat", async () => {
  put({ proposals: [draft("2"), draft("1")] });
  body();
  fireEvent.click(await screen.findByRole("tab", { name: /Changes \(2\)/ }));
  const list = screen.getByRole("list", { name: "Prepared changes, in order" });
  expect(list.querySelectorAll("article")[0].getAttribute("aria-label")).toBe("Change 1");
  fireEvent.click(screen.getByRole("tab", { name: "Chat" }));
  expect(screen.queryByRole("list", { name: "Prepared changes, in order" })).toBeNull();
});

it("offers Before and after for a Monitoring dashboard change", async () => {
  put({ proposals: [draft("1", { before: { panels: [{ title: "CPU" }] }, after: { panels: [{ title: "CPU" }, { title: "Memory" }] } })] });
  body();
  fireEvent.click(await screen.findByRole("tab", { name: "Before and after" }));
  expect(screen.getByText("Memory").hasAttribute("data-new")).toBe(true);
});

it("shows a card as 'Preparing a change' while it streams and as a card when it is ready", async () => {
  served = [draft("1")]; // what the server lists once the turn is over
  let release!: () => void;
  const gate = new Promise<void>(r => { release = r; });
  stream = async function* () {
    yield { event: "id", data: "c1" };
    yield { event: "tool", data: { name: "monitoring__prepare_dashboard_save", read_from: "x", at: "" } };
    await gate;
    yield { event: "proposal", data: draft("1") };
    yield { event: "done", data: { conversation_id: "c1", tools: 1 } };
  };
  body();
  const box = await screen.findByLabelText("Message the OmniKrux assistant");
  fireEvent.change(box, { target: { value: "rename it" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("Preparing a change…")).toBeTruthy();
  expect(screen.queryByRole("article")).toBeNull();
  await act(async () => { release(); });
  expect(await screen.findByRole("article", { name: "Change 1" })).toBeTruthy();
  expect(screen.queryByText("Preparing a change…")).toBeNull();
  expect(screen.getByText(/Prepared after reading/)).toBeTruthy();
});

it("says when the plan made now differs from the one that was prepared", async () => {
  put({ proposals: [draft("1")] });
  post.mockImplementation(async (u: string) => u.endsWith("/changed") ? { changed: ["title"] } : { title: "Change 1", changes: [{ path: "title", before: "a", after: "OTHER" }] });
  body();
  fireEvent.click(await screen.findByRole("button", { name: "Review change" }));
  expect(await screen.findByText(/This changed since it was prepared/)).toBeTruthy();
  expect(post).toHaveBeenCalledWith("/api/monitoring/dashboards/d1/plan", { title: "x" });
  expect(post).toHaveBeenCalledWith("/api/assistant/proposals/1/changed", { changes: [{ path: "title", before: "a", after: "OTHER" }] });
});

it("does not say it changed when the plan is the same", async () => {
  put({ proposals: [draft("1")] });
  post.mockImplementation(async (u: string) => u.endsWith("/changed") ? { changed: [] } : { title: "Change 1", changes: [{ path: "title", before: "a", after: "b" }] });
  body();
  fireEvent.click(await screen.findByRole("button", { name: "Review change" }));
  await waitFor(() => expect(screen.getByText("Why the OmniKrux assistant prepared it")).toBeTruthy());
  expect(screen.queryByText(/This changed since it was prepared/)).toBeNull();
});

const file = { name: "a.txt", type: "text/plain", size: 3, data: "YWJj" };

it("queues what is typed when Enter is pressed while an answer streams, files with it", async () => {
  let release: () => void = () => {};
  stream = async function* () { await new Promise<void>(r => { release = r; }); yield { event: "done", data: { conversation_id: null, tools: 0 } }; };
  body();
  const box = await screen.findByLabelText("Message the OmniKrux assistant");
  fireEvent.change(box, { target: { value: "first" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await screen.findByRole("button", { name: "Stop" });
  setChat({ files: [file] });
  fireEvent.change(box, { target: { value: "second" } });
  fireEvent.keyDown(box, { key: "Enter" });
  expect(await screen.findByText("second")).toBeTruthy();
  expect(screen.getByRole("button", { name: "Remove the waiting message" })).toBeTruthy();
  expect((box as HTMLTextAreaElement).value).toBe("");
  expect(chat().queued?.files).toEqual([file]);
  await act(async () => { release(); });
});

it("sends a file attached in the window with the question", async () => {
  stream = async function* () { yield { event: "text", data: { text: "ok" } }; yield { event: "done", data: { conversation_id: null, tools: 0 } }; };
  body();
  const box = await screen.findByLabelText("Message the OmniKrux assistant");
  setChat({ files: [file] });
  fireEvent.change(box, { target: { value: "read this" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect(turns.length).toBe(1));
  expect((turns[0] as { files?: { name: string }[] }).files?.map(f => f.name)).toEqual(["a.txt"]);
  await waitFor(() => expect(chat().files).toEqual([]));
});

it("a planned next step that starts by itself leaves the files just attached in the box", async () => {
  stream = async function* () { yield { event: "done", data: { conversation_id: null, tools: 0 } }; };
  body();
  await screen.findByLabelText("Message the OmniKrux assistant");
  setChat({ files: [file] });
  await act(async () => { await sendTurn("go on", { step: "Open the alert", model: "m1" }); });
  expect(chat().files).toEqual([file]);
});

it("marks a stream that ends without done as incomplete", async () => {
  stream = async function* () { yield { event: "text", data: { text: "half an answ" } }; };
  body();
  const box = await screen.findByLabelText("Message the OmniKrux assistant");
  fireEvent.change(box, { target: { value: "hi" } });
  fireEvent.keyDown(box, { key: "Enter" });
  expect(await screen.findByText("This answer is incomplete.")).toBeTruthy();
});

it("says which provider is not reachable and checks it again", async () => {
  shownProvider = { ...provider, name: "Local Ollama", check_error: "Connection refused" as never, models: [] };
  post.mockResolvedValue({});
  body();
  expect(await screen.findByText(/Provider Local Ollama is not reachable: Connection refused/)).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Check again" }));
  await waitFor(() => expect(post).toHaveBeenCalledWith("/api/assistant/providers/p1/check"));
});

it("draws a hostile answer as inert text", async () => {
  stream = async function* () { yield { event: "text", data: { text: "**ok** <script>x()</script> [a](javascript:x()) [b](https://evil.example)" } }; yield { event: "done", data: { conversation_id: "c1", tools: 0 } }; };
  const { container } = body();
  fireEvent.change(await screen.findByLabelText("Message the OmniKrux assistant"), { target: { value: "hi" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("ok");
  expect(container.querySelector("script, a[href^='javascript'], a[href^='http']")).toBeNull();
});

it("marks an answer the person stopped", async () => {
  stream = async function* (signal) { yield { event: "text", data: { text: "part" } }; await new Promise((_, no) => signal?.addEventListener("abort", () => no(new Error("aborted")))); };
  body();
  fireEvent.change(await screen.findByLabelText("Message the OmniKrux assistant"), { target: { value: "hi" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await screen.findByText("part");
  fireEvent.click(screen.getByRole("button", { name: "Stop" }));
  expect(await screen.findByText("You stopped this answer.")).toBeTruthy();
});

it("keeps the typed question when the turn fails, and puts tool lines above the answer", async () => {
  localStorage.removeItem("omnikrux.assistant.conversation");
  stream = async function* () {
    yield { event: "tool", data: { name: "monitoring__list", read_from: "Monitoring", at: "" } };
    yield { event: "error", data: { message: "Fake is busy." } };
    yield { event: "done", data: { conversation_id: "c1", tools: 1 } };
  };
  body();
  const box = await screen.findByLabelText("Message the OmniKrux assistant") as HTMLTextAreaElement;
  fireEvent.change(box, { target: { value: "How are the dashboards?" } });
  await waitFor(() => expect(box.disabled).toBe(false));
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("Fake is busy.")).toBeTruthy();
  await waitFor(() => expect(box.value).toBe("How are the dashboards?"));
  const kinds = [...screen.getByRole("list", { name: "Conversation" }).children].map(li => li.textContent);
  expect(kinds.indexOf("Read Monitoring")).toBeLessThan(kinds.indexOf("Fake is busy."));
});

it("says a failed read could not be read, and a good one was read", async () => {
  localStorage.removeItem("omnikrux.assistant.conversation");
  stream = async function* () {
    yield { event: "tool", data: { name: "kubernetes__list_resources", read_from: "Kubernetes", at: "", failed: true } };
    yield { event: "tool", data: { name: "monitoring__list", read_from: "Monitoring", at: "" } };
    yield { event: "done", data: { conversation_id: "c1", tools: 2 } };
  };
  body();
  const box = await screen.findByLabelText("Message the OmniKrux assistant") as HTMLTextAreaElement;
  fireEvent.change(box, { target: { value: "Anything unusual?" } });
  await waitFor(() => expect(box.disabled).toBe(false));
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("Couldn't read Kubernetes")).toBeTruthy();
  expect(screen.getByText("Read Monitoring")).toBeTruthy();
});

it("offers suggestions on an empty start and sends one when pressed", async () => {
  localStorage.removeItem("omnikrux.assistant.conversation");
  let asked = "";
  stream = async function* () { yield { event: "done", data: { conversation_id: "c1", tools: 0 } }; };
  const real = stream;
  stream = async function* (s) { asked = "sent"; yield* real(s); };
  body();
  fireEvent.click(await screen.findByRole("button", { name: /Is anything here unhealthy/ }));
  await waitFor(() => expect(asked).toBe("sent"));
});

it("opens the start screen, not an error, when the remembered conversation is gone", async () => {
  const http = await import("../api/http");
  const real = vi.mocked(http.getJson).getMockImplementation()!;
  vi.mocked(http.getJson).mockImplementation(async (url: string) => {
    if (url.includes("/conversations/c1")) throw Object.assign(new http.HttpError(404, "No such conversation."), { status: 404 });
    return real(url);
  });
  body();
  await screen.findByLabelText("Message the OmniKrux assistant");
  await waitFor(() => expect(localStorage.getItem("omnikrux.assistant.conversation")).toBeNull());
  expect(screen.queryByText("No such conversation.")).toBeNull();
  vi.mocked(http.getJson).mockImplementation(real);
});

it("says so when the model ends without any answer, and keeps the question", async () => {
  localStorage.removeItem("omnikrux.assistant.conversation");
  stream = async function* () { yield { event: "done", data: { conversation_id: "c1", tools: 0 } }; };
  body();
  const box = await screen.findByLabelText("Message the OmniKrux assistant") as HTMLTextAreaElement;
  fireEvent.change(box, { target: { value: "Hello?" } });
  await waitFor(() => expect(box.disabled).toBe(false));
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  expect(await screen.findByText("The model sent no answer. Ask again, or pick another model.")).toBeTruthy();
  await waitFor(() => expect(box.value).toBe("Hello?"));
});

const planned = (extra: Record<string, unknown> = {}) => post.mockImplementation(async (u: string) => u.endsWith("/changed") ? { changed: [] } : { title: "Plan", changes: [{ path: "name", before: "Old", after: "New" }], ...extra });
const via = (method: "POST" | "PATCH" | "DELETE", path: string) => ({ route: { plan: `${path}/plan`, method, path } });
const apply = async (name = "Review change") => { fireEvent.click(await screen.findByRole("button", { name })); fireEvent.click(await screen.findByRole("button", { name: "Apply" })); };

it("fills a route only inside the draft's own app, each value one quoted segment", () => {
  expect(fill("calendar", "/api/calendar/t/{id}", { id: "a b", name: "n" })).toEqual({ path: "/api/calendar/t/a%20b", rest: { name: "n" } });
  for (const id of ["a/b", "..", ".", "", "a\\b"]) expect(fill("calendar", "/api/calendar/t/{id}", { id })).toBeNull();
  expect(fill("calendar", "/api/calendar/t/{id}", { id: { x: 1 } })).toBeNull();
  expect(fill("calendar", "/api/monitoring/dashboards", {})).toBeNull();
  expect(fill("calendar", "/api/calendarx/y", {})).toBeNull();
  expect(fill("calendar", "/api/calendar/../hub/x", {})).toBeNull();
  expect(fill("kubernetes", "/api/kubernetes/x", {})).toBeNull();
  expect(() => query({ nested: { a: 1 } })).toThrow();
  expect(() => query(["a"])).toThrow();
  expect(query({})).toBe("");
});

it("applies a third app's POST, PATCH and DELETE through the routes its pack named", async () => {
  planned({ changes: [{ path: "notes", before: null, after: "first line\nsecond line" }, { path: "labels", before: [], after: ["a", "b"] }], affects: { tasks: 3 } });
  write.mockResolvedValue({ id: "t9", title: "New", secret: "never relayed" });
  put({ proposals: [draft("1", { app: "calendar", kind: "board_create", args: { name: "New" }, ...via("POST", "/api/calendar/boards") })] });
  body();
  fireEvent.click(await screen.findByRole("button", { name: "Review change" }));
  expect(post).toHaveBeenCalledWith("/api/calendar/boards/plan", { name: "New" });
  const sheet = await screen.findByRole("list", { name: "What changes" });
  expect(screen.getByText("What it affects")).toBeTruthy();
  const blocks = [...sheet.querySelectorAll("pre")].map(p => p.textContent);
  expect(blocks).toContain("first line\nsecond line");
  expect(blocks).toContain("a, b");
  fireEvent.click(screen.getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(marked).toHaveBeenCalledWith("/api/assistant/proposals/1/applied", { id: "t9", name: "New" }));
  expect(write).toHaveBeenCalledWith("POST", "/api/calendar/boards", { name: "New" });
  cleanup();

  planned();
  put({ proposals: [draft("2", { app: "calendar", kind: "task_rename", args: { board: "b 1", task: "t1", name: "Renamed" }, ...via("PATCH", "/api/calendar/boards/{board}/tasks/{task}") })] });
  body();
  await apply();
  expect(post).toHaveBeenCalledWith("/api/calendar/boards/b%201/tasks/t1/plan", { name: "Renamed" });
  await waitFor(() => expect(write).toHaveBeenCalledWith("PATCH", "/api/calendar/boards/b%201/tasks/t1", { name: "Renamed" }));
  cleanup();

  planned({ apply: { version: 4, source_id: "s 1&x", force: false } });
  put({ proposals: [draft("3", { app: "calendar", kind: "task_delete", destructive: true, confirm: "Old", args: { board: "b1", task: "t1" }, ...via("DELETE", "/api/calendar/boards/{board}/tasks/{task}") })] });
  body();
  fireEvent.click(await screen.findByRole("button", { name: "Review change" }));
  const go = await screen.findByRole("button", { name: "Apply" }) as HTMLButtonElement;
  expect(go.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Type Old to confirm"), { target: { value: "Ol" } });
  expect(go.disabled).toBe(true);
  fireEvent.change(screen.getByLabelText("Type Old to confirm"), { target: { value: "Old" } });
  fireEvent.click(go);
  await waitFor(() => expect(write).toHaveBeenCalledWith("DELETE", "/api/calendar/boards/b1/tasks/t1?version=4&source_id=s+1%26x&force=false"));
  cleanup();

  planned();
  put({ proposals: [draft("4", { app: "calendar", kind: "task_delete", args: { board: "b1", task: "t2" }, ...via("DELETE", "/api/calendar/boards/{board}/tasks/{task}") })] });
  body();
  await apply();
  await waitFor(() => expect(write).toHaveBeenCalledWith("DELETE", "/api/calendar/boards/b1/tasks/t2"));
});

it("offers no apply for another app's path, a value that leaves its segment, or no route", async () => {
  put({ proposals: [
    draft("1", { app: "calendar", ...via("POST", "/api/monitoring/dashboards") }),
    draft("2", { app: "calendar", args: { id: "../x" }, ...via("DELETE", "/api/calendar/t/{id}") }),
    draft("3", { app: "calendar", route: null }),
  ] });
  body();
  expect(await screen.findAllByRole("article")).toHaveLength(3);
  expect(screen.queryByRole("button", { name: "Review change" })).toBeNull();
});

it("shows the error a saved turn ended with", async () => {
  const http = await import("../api/http");
  const real = vi.mocked(http.getJson).getMockImplementation()!;
  vi.mocked(http.getJson).mockImplementation(async (url: string) => url.includes("/conversations/c1") ? { messages: [{ role: "user", text: "hi" }, { role: "assistant", text: "", meta: { error: "Fake stopped with an error." } }] } : real(url));
  body();
  expect((await screen.findByRole("alert")).textContent).toContain("Fake stopped with an error.");
  vi.mocked(http.getJson).mockImplementation(real);
});

it("leaves the new conversation empty when an answer is still streaming", async () => {
  stream = async function* (signal) { await new Promise<void>(r => signal?.addEventListener("abort", () => r())); };
  body();
  const box = await screen.findByLabelText("Message the OmniKrux assistant");
  fireEvent.change(box, { target: { value: "hi" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await screen.findByRole("button", { name: "Stop" });
  const asked = vi.mocked((await import("../api/http")).getJson);
  asked.mockClear();
  await act(async () => { fireEvent.change(screen.getByRole("combobox", { name: "Conversation" }), { target: { value: "" } }); });
  expect(asked.mock.calls.map(c => c[0])).toContain("/api/assistant/proposals"); // the lists are read again
  expect(screen.queryByText("You stopped this answer.")).toBeNull();
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
});

it("carries on once after an applied draft with a next step", async () => {
  stream = async function* () { yield { event: "text", data: { text: "On it." } }; yield { event: "done", data: { conversation_id: "c1", tools: 0 } }; };
  planned({ changes: [] });
  write.mockResolvedValue({ id: "b7", name: "Launch" });
  put({ proposals: [draft("1", { app: "calendar", title: "Make the board", then: "Add the first task to it.", args: { name: "Launch" }, ...via("POST", "/api/calendar/boards") })] });
  body();
  expect(await screen.findByText("After this: Add the first task to it.")).toBeTruthy();
  await apply();
  await waitFor(() => expect(turns).toHaveLength(1));
  expect(turns[0].text).toBe('The change "Make the board" was applied. It made "Launch", id b7. The next step you planned, in your words: "Add the first task to it." Prepare only that step, and only if it still fits what I asked for.');
  expect((await screen.findAllByText("On it.")).length).toBeGreaterThan(0);
  expect(turns).toHaveLength(1);
});

it("never carries on after a dismiss, a failed apply, or for another conversation", async () => {
  planned();
  write.mockRejectedValue(new Error("The board name is taken."));
  const next = { app: "calendar", then: "Go on.", ...via("POST", "/api/calendar/boards") };
  put({ proposals: [draft("1", { ...next, title: "A" }), draft("2", { ...next, title: "B" }), draft("3", { ...next, title: "C", conversation_id: "c2" })] });
  body();
  fireEvent.click(within(await screen.findByRole("article", { name: "A" })).getByRole("button", { name: "Dismiss" }));
  fireEvent.click(within(screen.getByRole("article", { name: "B" })).getByRole("button", { name: "Review change" }));
  fireEvent.click(await screen.findByRole("button", { name: "Apply" }));
  expect(await screen.findByText("The board name is taken.")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  write.mockResolvedValue({ id: "x" });
  fireEvent.click(await screen.findByRole("tab", { name: /Changes/ }));
  fireEvent.click(within(screen.getByRole("article", { name: "C" })).getByRole("button", { name: "Review change" }));
  fireEvent.click(await screen.findByRole("button", { name: "Apply" }));
  await waitFor(() => expect(marked).toHaveBeenCalledWith("/api/assistant/proposals/3/applied", { id: "x" }));
  expect(marked).toHaveBeenCalledTimes(1);
  expect(turns).toHaveLength(0);
});

it("applies a Monitoring dashboard save as before, through PUT", async () => {
  put({ proposals: [draft("1")] });
  planned({ title: "Change 1", affects: { alerts: 2, rules: [1] } });
  write.mockResolvedValue({ id: "d1", title: "x" });
  body();
  fireEvent.click(await screen.findByRole("button", { name: "Review change" }));
  expect(await screen.findByText("2 firing alerts, 1 rules")).toBeTruthy();
  fireEvent.click(screen.getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(write).toHaveBeenCalledWith("PUT", "/api/monitoring/dashboards/d1", { title: "x" }));
  await waitFor(() => expect(lines()).toContain("Applied: Change 1"));
});

const reviewed = async (plan: Record<string, unknown>) => {
  post.mockImplementation(async (u: string) => u.endsWith("/changed") ? { changed: [] } : { title: "Plan", ...plan });
  put({ proposals: [draft("1")] });
  body();
  fireEvent.click(await screen.findByRole("button", { name: "Review change" }));
  return screen.findByRole("list", { name: "What changes" });
};

it("shows only the new side of something new, with readable names and times", async () => {
  const list = await reviewed({ before: null, changes: [{ path: "starts_at", before: null, after: "2026-12-23T14:00:00Z" }, { path: "schemaVersion", before: null, after: 1 }, { path: "time.from", before: null, after: "now-1h" }] });
  expect(within(list).queryByLabelText("Before")).toBeNull();
  expect(within(list).getByText("Starts at").getAttribute("title")).toBe("starts_at");
  expect(within(list).getByText("Schema version")).toBeTruthy();
  expect(within(list).getByText("Time from")).toBeTruthy();
  expect(within(list).getByText("23 Dec 2026, 14:00 UTC")).toBeTruthy();
});

it("shows a dashboard's panels by title and query, and keeps both sides of an edit", async () => {
  const panel = (id: string, title: string, expr: string, unit = "none") => ({ id, title, unit, queries: [{ ref: "A", expr }] });
  const list = await reviewed({
    before: { panels: [panel("p1", "CPU", "up")] }, after: { panels: [panel("p1", "CPU", "up", "s"), panel("p2", "Memory", "mem_bytes")] },
    changes: [{ path: "panels[p1].unit", before: "none", after: "s" }, { path: "panels[p2].id", before: null, after: "p2" }, { path: "panels[p2].title", before: null, after: "Memory" }, { path: "panels[p2].grid.x", before: null, after: 0 }],
  });
  expect(list.querySelectorAll("li")).toHaveLength(2);
  expect(within(list).getByText("Panel unit")).toBeTruthy();
  expect(within(list).getByText("Memory")).toBeTruthy();
  expect(within(list).getByText("mem_bytes")).toBeTruthy();
  expect(within(list).getAllByLabelText("Before")).toHaveLength(2);
  expect(screen.getByText("Show the whole dashboard")).toBeTruthy();
});

it("shows a new project's sources by name, kind and address, never as JSON", async () => {
  const sources = [{ source: "Metrics", type: "prometheus", address: "prometheus.monitoring:9090", new: true, filter: "namespace=shop", filter_note: null }, { source: "Logs", type: "loki", address: "http://loki:3100", new: false, filter: null, filter_note: null }];
  const changes = [{ path: "name", before: null, after: "Shop" }, { path: "sources", before: null, after: sources }, { path: "variables", before: null, after: [] }, { path: "panels[p1].id", before: null, after: "p1" }];
  planned({ before: null, changes });
  put({ proposals: [draft("1", { changes })] });
  body();
  const card = await screen.findByLabelText("Changes");
  const said = "Metrics (Prometheus, prometheus.monitoring:9090). filter namespace=shop\nLogs (Loki, http://loki:3100)";
  expect(card.textContent).toBe(`Name: Shop\nSources: ${said}`);
  fireEvent.click(screen.getByRole("button", { name: "Review change" }));
  const list = await screen.findByRole("list", { name: "What changes" });
  expect(list.querySelectorAll("li")).toHaveLength(2);
  expect(list.querySelector("pre")?.textContent).toBe(said);
});

const lines = () => [...screen.getByRole("list", { name: "Conversation" }).children].map(li => li.querySelector("[data-line]")?.textContent ?? li.textContent);

it("offers Undo on an applied line only when a model is set up", async () => {
  stream = async function* () { yield { event: "text", data: { text: "On it." } }; yield { event: "done", data: { conversation_id: "c1", tools: 0 } }; };
  planned();
  write.mockResolvedValue({ id: "d1" });
  put({ proposals: [draft("1")] });
  body();
  await screen.findByLabelText("Message the OmniKrux assistant");
  await apply();
  fireEvent.click(await screen.findByRole("button", { name: "Undo Change 1" }));
  await waitFor(() => expect(turns[0]?.text).toBe("Prepare the reverse of the applied change: Change 1."));
  expect((turns[0] as { undo?: string }).undo).toBe("1"); // the server reads the old values from that change
  cleanup();
  shownProvider = { ...provider, models: [] };
  put({ proposals: [draft("2")] });
  body();
  await apply();
  await waitFor(() => expect(lines()).toContain("Applied: Change 2"));
  expect(screen.queryByRole("button", { name: /^Undo/ })).toBeNull();
});

it("puts the applied line where it happened, before what comes next, and keeps a waiting card at the bottom", async () => {
  history = [{ role: "user", text: "make a board" }, { role: "assistant", text: "Prepared." }];
  stream = async function* () { yield { event: "text", data: { text: "On it." } }; yield { event: "done", data: { conversation_id: "c1", tools: 0 } }; };
  planned({ changes: [] });
  write.mockResolvedValue({ id: "d7" });
  served = [draft("1", { kind: "dashboard_create", title: "Make the board", then: "Add a panel.", ...via("POST", "/api/monitoring/dashboards") }), draft("2")];
  put({ proposals: served as ReturnType<typeof draft>[] });
  body();
  await waitFor(() => expect(lines()).toContain("Prepared."));
  fireEvent.click(within(await screen.findByRole("article", { name: "Make the board" })).getByRole("button", { name: "Review change" }));
  fireEvent.click(await screen.findByRole("button", { name: "Apply" }));
  await waitFor(() => expect(lines()).toContain("On it."));
  expect(lines()).toEqual(["make a board", "Prepared.", "Applied: Make the board", "Planned next: Add a panel.", "On it."]);
  expect(screen.getByRole("link", { name: "Make the board" }).getAttribute("href")).toBe("#/monitoring/dashboard/d7");
  expect(screen.getByRole("article", { name: "Change 2" })).toBeTruthy();
  expect(screen.queryByRole("article", { name: /Make the board/ })).toBeNull();
});

it("shows a reopened conversation with its applied line and the follow-up as one quiet line", async () => {
  history = [
    { role: "user", text: "make a board" }, { role: "assistant", text: "Prepared." },
    { role: "applied", text: "Make the board", meta: { app: "monitoring", kind: "dashboard_create", made: { id: "d7" } }, at: "2026-12-20T10:00:00Z" },
    { role: "user", text: 'The change "Make the board" was applied. LONG', meta: { next: "Add a panel." } },
    { role: "user", text: 'The change "Old" was applied.' }, // saved before the mark: its text stays
  ];
  body();
  expect(await screen.findByText("Planned next: Add a panel.")).toBeTruthy();
  expect(screen.queryByText(/LONG/)).toBeNull();
  expect(screen.getByRole("link", { name: "Make the board" })).toBeTruthy();
  expect(lines().slice(2)).toEqual(["Applied: Make the board", "Planned next: Add a panel.", 'The change "Old" was applied.']);
});

it("groups an answer's reads into one line that opens to the list, and keeps a failed one on its own", async () => {
  localStorage.removeItem("omnikrux.assistant.conversation");
  const read = (name: string, read_from: string, failed?: boolean) => ({ event: "tool" as const, data: { name, read_from, at: "", failed } });
  stream = async function* () {
    yield read("monitoring__list_dashboards", "Monitoring");
    yield read("monitoring__query", "Monitoring");
    yield read("kubernetes__describe_pod", "Kubernetes", true);
    yield read("kubernetes__list_clusters", "Kubernetes");
    yield { event: "text", data: { text: "Fine." } };
    yield { event: "done", data: { conversation_id: "c1", tools: 4 } };
  };
  body();
  fireEvent.change(await screen.findByLabelText("Message the OmniKrux assistant"), { target: { value: "ok?" } });
  await waitFor(() => expect((screen.getByRole("button", { name: "Send" }) as HTMLButtonElement).disabled).toBe(false));
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(lines()).toContain("Fine."));
  expect(screen.getByText("Read Monitoring 2 times, Kubernetes once")).toBeTruthy();
  expect(screen.getByText("list dashboards (Monitoring)")).toBeTruthy();
  expect(screen.getByText("Couldn't read Kubernetes")).toBeTruthy();
  expect(screen.getByText("Read Monitoring 2 times, Kubernetes once").closest("details")!.open).toBe(false);
});

it("sends a refused follow-up again from its error line", async () => {
  history = [{ role: "assistant", text: "Prepared." }];
  let tries = 0;
  stream = async function* () {
    if (++tries === 1) { yield { event: "error", data: { message: "Two answers are running." } }; yield { event: "done", data: { conversation_id: "c1", tools: 0 } }; return; }
    yield { event: "text", data: { text: "On it." } }; yield { event: "done", data: { conversation_id: "c1", tools: 0 } };
  };
  planned({ changes: [] });
  write.mockResolvedValue({ id: "d7" });
  served = [draft("1", { kind: "dashboard_create", title: "Make the board", then: "Add a panel.", ...via("POST", "/api/monitoring/dashboards") })];
  put({ proposals: served as ReturnType<typeof draft>[] });
  body();
  await apply();
  fireEvent.click(await screen.findByRole("button", { name: "Try again" }));
  await waitFor(() => expect(lines()).toContain("On it."));
  expect(lines()).toEqual(["Prepared.", "Applied: Make the board", "Planned next: Add a panel.", "On it."]);
  expect(turns.length).toBe(2);
});

it("sends only the app, not the page, after Ask without this page is chosen", async () => {
  body();
  fireEvent.click(await screen.findByRole("button", { name: "Add to the message" }));
  fireEvent.click(await screen.findByText("Ask without this page"));
  fireEvent.change(await screen.findByLabelText("Message the OmniKrux assistant"), { target: { value: "hello" } });
  fireEvent.click(screen.getByRole("button", { name: "Send" }));
  await waitFor(() => expect(turns.length).toBe(1));
  expect((turns[0] as { context?: unknown }).context).toEqual({ app: "monitoring" });
});

const mine = { id: "c1", title: "Pods", updated_at: "2026-12-24T10:00:00Z", created_at: "2026-12-24T10:00:00Z", answered: true };
it("renames the open chat from its menu", async () => {
  convList = [mine];
  body();
  fireEvent.click(await screen.findByRole("button", { name: "More for Pods" }));
  fireEvent.click(await screen.findByText("Rename"));
  expect(await screen.findByLabelText("Conversation name")).toBeTruthy();
});

it("deletes the open chat from its menu and starts a new one with the cursor in the box", async () => {
  convList = [mine];
  body();
  fireEvent.click(await screen.findByRole("button", { name: "More for Pods" }));
  fireEvent.click(await screen.findByText("Delete"));
  fireEvent.click(await screen.findByRole("button", { name: "Delete" }));
  const box = await screen.findByLabelText("Message the OmniKrux assistant");
  await waitFor(() => expect(document.activeElement).toBe(box));
  expect((screen.getByRole("combobox", { name: "Conversation" }) as HTMLSelectElement).value).toBe("");
});
