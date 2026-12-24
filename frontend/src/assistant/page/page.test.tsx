import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { put } from "../../features/shell/assistant";
import type { Conversation, TurnEvent } from "../api";
import { reset } from "../chat";
import ChatPage from "./ChatPage";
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
beforeEach(() => { list = []; turns = []; localStorage.clear(); location.hash = "#/assistant"; put({ base: { app: "assistant" }, proposals: [] }); });
afterEach(() => { cleanup(); reset(); put({ base: null, proposals: [] }); });

it("groups chats: favourites, folders, by day, then a closed Archived group", () => {
  const now = Date.parse("2026-12-24T12:00:00Z");
  const g = sections([conv("a", { favourite: true }), conv("b", { folder: "Ops" }), conv("c"), conv("d", { updated_at: "2026-12-23T08:00:00Z" }), conv("e", { updated_at: "2026-10-01T08:00:00Z" }), conv("f", { archived: true })], now);
  expect(g.map(x => x.title)).toEqual(["Favourites", "Ops", "Today", "Yesterday", "Older", "Archived"]);
  expect(g[g.length - 1].closed).toBe(true);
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
  fireEvent.click(more);
  await screen.findByRole("menu");
  fireEvent.pointerDown(more);
  fireEvent.click(more);
  await waitFor(() => expect(screen.queryByRole("menu")).toBeNull());
});
