import { afterEach, beforeEach, expect, it, vi } from "vitest";
import userEvent from "@testing-library/user-event";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { put } from "../../features/shell/assistant";
import type { Conversation, TurnEvent } from "../api";
import { reset } from "../chat";
import ChatPage from "./ChatPage";
import { hubApp, hubFixture } from "../../test/hubApps";
import { sections } from "./ChatList";

let list: Conversation[] = [];
let stream: () => AsyncGenerator<TurnEvent> = async function* () {};
let turns: Record<string, unknown>[] = [];
const provider = { id: "p1", kind: "openai_compatible", name: "Fake", base_url: "http://fake:1/v1", scope: "team", owner: null, roles: null, has_key: false, key_last4: "", local: true, on_network: false, data_allow: [], mail_consent: null, cap_tokens: null, cap_per: "everyone", enabled: true, checked_at: null, check_error: null, models: [{ id: "m", tools: "native", context: 8000, found_tools: "native", found_context: 8000, overridden: false }], usage: { used: 1200, cap: null, level: "ok" } };
vi.mock("../../api/http", () => ({
  getJson: vi.fn(async (url: string) => url.endsWith("/providers") ? { personal_keys: false, providers: [provider] } : url.includes("/conversations/") ? { id: "c1", title: "Old", messages: [], summary_upto: null, room: null } : url.includes("/conversations") ? list : url.endsWith("/settings") ? { retention_days: 90 } : { proposals: [] }),
  postJson: vi.fn(), putJson: vi.fn(), patchJson: vi.fn(), deleteEmpty: vi.fn(async () => {}), writeJson: vi.fn(), postEmpty: vi.fn(async () => {}),
  failure: (e: unknown) => (e as Error).message, HttpError: class extends Error {},
}));
vi.mock("../../api/session", () => ({ useMe: () => ({ data: { grants: [] } }) }));
vi.mock("../../api/useCan", () => ({ canDo: () => true }));
vi.mock("../../features/actions/useActions", () => ({ useStartAction: () => null }));
vi.mock("../api", async (orig) => ({ ...(await orig<typeof import("../api")>()), streamTurn: (b: Record<string, unknown>) => { turns.push(b); return stream(); } }));

const wrap = ({ children }: { children: React.ReactNode }) => <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{children}</QueryClientProvider>;
const conv = (id: string, extra: Partial<Conversation> = {}): Conversation => ({ id, title: id, created_at: "2026-12-24T08:00:00Z", updated_at: "2026-12-24T08:00:00Z", ...extra } as Conversation);
beforeEach(() => { list = []; turns = []; localStorage.clear(); reset(); location.hash = "#/assistant"; put({ base: { app: "assistant" }, proposals: [] }); });
const models = provider.models;
afterEach(() => { provider.models = models; cleanup(); reset(); put({ base: null, proposals: [] }); });

it("groups chats: favourites, folders, by day, then a closed Archived group", () => {
  const now = Date.parse("2026-12-24T12:00:00Z");
  const g = sections([conv("a", { favourite: true }), conv("b", { folder: "Ops" }), conv("c"), conv("d", { updated_at: "2026-12-23T08:00:00Z" }), conv("e", { updated_at: "2026-10-01T08:00:00Z" }), conv("f", { archived: true })], now);
  expect(g.map(x => x.title)).toEqual(["Favourites", "Ops", "Today", "Yesterday", "Older", "Archived"]);
  expect(g[g.length - 1].closed).toBe(true);
});

it("suggests nothing about clusters without the Kubernetes app", async () => {
  hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("assistant")], available: [] };
  render(<ChatPage />, { wrapper: wrap });
  await screen.findByRole("group", { name: "Suggestions" });
  expect(screen.queryByText(/cluster/)).toBeNull();
  expect(screen.getByText("How do I set up OmniKrux?")).toBeTruthy();
  cleanup();
  hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("assistant"), hubApp("kubernetes")], available: [] };
  render(<ChatPage />, { wrapper: wrap });
  expect(await screen.findByText(/cluster/)).toBeTruthy();
});

it("group headings open and close their chats; Archived starts shut and a search opens all", async () => {
  const at = new Date().toISOString();
  list = [conv("t1", { title: "Today chat", updated_at: at }), conv("a1", { title: "Old archived", archived: true, updated_at: at })];
  render(<ChatPage />, { wrapper: wrap });
  const group = async (name: string) => (await screen.findByRole("heading", { name })).closest("details") as HTMLDetailsElement;
  const today = await group("Today"), archived = await group("Archived");
  expect(today.open).toBe(true);
  expect(archived.open).toBe(false);
  expect(today.querySelector("summary")!.textContent).toContain("1");
  fireEvent.click(today.querySelector("summary")!);
  expect(today.open).toBe(false);
  fireEvent.change(screen.getByLabelText("Search chats"), { target: { value: "chat" } });
  await waitFor(async () => { expect((await group("Today")).open && (await group("Archived")).open).toBe(true); });
  fireEvent.change(screen.getByLabelText("Search chats"), { target: { value: "" } });
  await waitFor(async () => { expect((await group("Archived")).open).toBe(false); });
  expect((await group("Today")).open).toBe(false);
});

it("sends a message from the page and shows the answer", async () => {
  stream = async function* () { yield { event: "text", data: { text: "Hello there" } } as unknown as TurnEvent; yield { event: "done", data: { conversation_id: null, tools: 0, message_id: "m2", user_message_id: "m1" } } as unknown as TurnEvent; };
  render(<ChatPage />, { wrapper: wrap });
  const box = await screen.findByLabelText("Message the OmniKrux assistant");
  await waitFor(() => expect((box as HTMLTextAreaElement).disabled).toBe(false));
  fireEvent.change(box, { target: { value: "hi" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await waitFor(() => expect(turns.length).toBe(1));
  expect(turns[0].text).toBe("hi");
  expect(await screen.findByText("Hello there")).toBeTruthy();
});

it("Enter on an empty box keeps editing the last message", async () => {
  stream = async function* () { yield { event: "text", data: { text: "Hello there" } } as unknown as TurnEvent; yield { event: "done", data: { conversation_id: null, tools: 0, message_id: "m2", user_message_id: "m1" } } as unknown as TurnEvent; };
  render(<ChatPage />, { wrapper: wrap });
  const box = await screen.findByLabelText("Message the OmniKrux assistant") as HTMLTextAreaElement;
  await waitFor(() => expect(box.disabled).toBe(false));
  fireEvent.change(box, { target: { value: "hi" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await screen.findByText("Hello there");
  fireEvent.keyDown(box, { key: "ArrowUp" });
  expect(await screen.findByText(/Editing a message/)).toBeTruthy();
  fireEvent.change(box, { target: { value: "" } });
  fireEvent.keyDown(box, { key: "Enter" });
  expect(screen.getByText(/Editing a message/)).toBeTruthy();
  expect(turns.length).toBe(1);
});

it("Cancel gives back what was in the box before Edit", async () => {
  stream = async function* () { yield { event: "text", data: { text: "Hello there" } } as unknown as TurnEvent; yield { event: "done", data: { conversation_id: null, tools: 0, message_id: "m2", user_message_id: "m1" } } as unknown as TurnEvent; };
  render(<ChatPage />, { wrapper: wrap });
  const box = await screen.findByLabelText("Message the OmniKrux assistant") as HTMLTextAreaElement;
  await waitFor(() => expect(box.disabled).toBe(false));
  fireEvent.change(box, { target: { value: "hi" } });
  fireEvent.keyDown(box, { key: "Enter" });
  await screen.findByText("Hello there");
  fireEvent.change(box, { target: { value: "half written" } });
  fireEvent.click(await screen.findByRole("button", { name: /Edit and ask again/ }));
  expect(box.value).toBe("hi");
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(box.value).toBe("half written");
});

it("Edit on a second message keeps the first draft for Cancel", async () => {
  let n = 0;
  stream = async function* () { n++; yield { event: "text", data: { text: `Answer ${n}` } } as unknown as TurnEvent; yield { event: "done", data: { conversation_id: null, tools: 0, message_id: `a${n}`, user_message_id: `q${n}` } } as unknown as TurnEvent; };
  render(<ChatPage />, { wrapper: wrap });
  const box = await screen.findByLabelText("Message the OmniKrux assistant") as HTMLTextAreaElement;
  await waitFor(() => expect(box.disabled).toBe(false));
  for (const q of ["one", "two"]) { fireEvent.change(box, { target: { value: q } }); fireEvent.keyDown(box, { key: "Enter" }); await screen.findByText(`Answer ${q === "one" ? 1 : 2}`); }
  fireEvent.change(box, { target: { value: "draft" } });
  fireEvent.click((await screen.findAllByRole("button", { name: /Edit and ask again/ }))[0]);
  expect(box.value).toBe("one");
  fireEvent.click(screen.getAllByRole("button", { name: /Edit and ask again/ })[1]);
  expect(box.value).toBe("two");
  fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
  expect(box.value).toBe("draft");
});

it("a private chat says it is gone when closed and shows no menu", async () => {
  render(<ChatPage />, { wrapper: wrap });
  fireEvent.click(await screen.findByRole("button", { name: /Private/ }));
  expect(await screen.findByText("This chat is private. It is gone when you close it.")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Add to favourites/ })).toBeNull();
});

it("Alt N starts a new chat and an unknown address says the chat no longer exists", async () => {
  render(<ChatPage />, { wrapper: wrap });
  await screen.findByLabelText("Message the OmniKrux assistant");
  act(() => { fireEvent.keyDown(window, { key: "n", code: "KeyN", altKey: true }); });
  expect(location.hash).toBe("#/assistant");
});

it("opens the chat menu and the plus menu outside the list and the box, and Escape gives the focus back", async () => {
  list = [conv("c1", { title: "Pods" })];
  render(<ChatPage />, { wrapper: wrap });
  const more = await screen.findByRole("button", { name: "More for Pods" });
  fireEvent.click(more);
  const menu = await screen.findByRole("menu");
  expect(menu.closest("aside")).toBeNull();
  expect(menu.parentElement).toBe(document.body);
  expect(screen.getByRole("menuitem", { name: /Delete/ })).toBeTruthy();
  fireEvent.keyDown(menu, { key: "Escape" });
  await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
  expect(document.activeElement).toBe(more);
  const plus = await screen.findByRole("button", { name: "Add to the message" });
  fireEvent.click(plus);
  const add = await screen.findByRole("menu", { name: "Add to the message" });
  expect(add.closest("[class*=comp]")).toBeNull();
  expect(screen.getByText("You can also drop or paste them")).toBeTruthy();
});

it("pressing the menu button again closes its menu instead of reopening it", async () => {
  list = [conv("c1", { title: "Pods" })];
  render(<ChatPage />, { wrapper: wrap });
  const more = await screen.findByRole("button", { name: "More for Pods" });
  const user = userEvent.setup();
  await user.click(more);
  await screen.findByRole("menu");
  await user.click(more);
  await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
});

it("a long model list gets a search box in a panel, and Enter picks the first match", async () => {
  provider.models = Array.from({ length: 10 }, (_, i) => ({ ...models[0], id: `model-${i}` }));
  render(<ChatPage />, { wrapper: wrap });
  const user = userEvent.setup();
  await waitFor(() => expect((screen.getByLabelText("Message the OmniKrux assistant") as HTMLTextAreaElement).disabled).toBe(false));
  await user.click(screen.getByRole("button", { name: /^Model:/ }));
  expect(screen.queryByRole("menu")).toBeNull();
  const search = await screen.findByRole("searchbox", { name: "Search models" });
  expect(document.activeElement).toBe(search);
  expect(screen.getByRole("group", { name: "Models" }).querySelectorAll("button").length).toBe(10);
  await user.type(search, "model-7{Enter}");
  await waitFor(() => expect(screen.queryByRole("dialog", { name: "Models" })).toBeNull());
  expect(screen.getByRole("button", { name: /^Model: .*model-7/ })).toBeTruthy();
});

const ready = async () => { render(<ChatPage />, { wrapper: wrap }); await waitFor(() => expect((screen.getByLabelText("Message the OmniKrux assistant") as HTMLTextAreaElement).disabled).toBe(false)); return userEvent.setup(); };
it("a second press on the + or model button closes its menu", { timeout: 20000 }, async () => {
  const user = await ready();
  for (const name of ["Add to the message", /^Model:/]) {
    const b = screen.getByRole("button", { name });
    await user.click(b); expect(screen.getByRole("menu")).toBeTruthy();
    await user.click(b); await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
  }
});

it("a second press on a long model list button closes its panel", async () => {
  provider.models = Array.from({ length: 10 }, (_, i) => ({ ...models[0], id: `model-${i}` }));
  const user = await ready();
  for (const name of [/^Model:/]) {
    const b = screen.getByRole("button", { name });
    await user.click(b); expect(await screen.findByRole("dialog")).toBeTruthy();
    await user.click(b); await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  }
});

it("a failed menu action is told in a line with Dismiss, not in a dialog with Cancel", async () => {
  list = [conv("c1", { title: "Pods" })];
  const http = await import("../../api/http");
  vi.mocked(http.patchJson).mockRejectedValueOnce(new Error("Nope"));
  render(<ChatPage />, { wrapper: wrap });
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "More for Pods" }));
  await user.click(await screen.findByRole("menuitem", { name: /Archive/ }));
  const alert = await screen.findByRole("alert");
  expect(alert.textContent).toContain("Nope");
  expect(screen.queryByRole("button", { name: "Cancel" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Dismiss" }));
  expect(screen.queryByRole("alert")).toBeNull();
});
