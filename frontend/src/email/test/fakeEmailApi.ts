// A fetch stand-in for the Email app's routes: answers from a plain state object and records calls.
import { vi } from "vitest";
import type { CalendarSaid, Conversation, MailAccount, MailMessage, ScheduledJob, Template } from "../api";

export interface Call { method: string; path: string; body: unknown }
export interface FakeState {
  accounts: MailAccount[]; conversations: Conversation[]; messages: MailMessage[]; templates: Template[]; jobs: ScheduledJob[];
  calendar?: CalendarSaid | null;
  failNext?: { status: number; code: string; message: string };
  hold?: Promise<void>;  // actions wait for it, as a slow server would
  calls: Call[]; draftCount: number;
}

export const account = (over: Partial<MailAccount> = {}): MailAccount => ({
  id: "acc_1", provider: "microsoft", address: "ops@northwind.example.com", name: "ops", state: "connected", needs: [], missing: [],
  folders: [
    { folder_id: "f-inbox", name: "Inbox", role: "inbox", parent: null, unread: 2 },
    { folder_id: "f-trash", name: "Trash", role: "trash", parent: null, unread: 0 },
    { folder_id: "f-archive", name: "Archive", role: "archive", parent: null, unread: 0 },
  ],
  status: { phase: "done", updated_at: new Date().toISOString(), stale: false, problem: null }, ...over,
});

export const conversation = (n: number, over: Partial<Conversation> = {}): Conversation => ({
  account_id: "acc_1", thread_id: `t${n}`, message_ids: [`m${n}`], from_name: `Sender ${n}`, from_addr: `s${n}@x.test`, subject: `Subject ${n}`,
  sent_at: new Date().toISOString(), count: 1, unread: n === 1, flagged: false, has_attachment: false, invite: false, labels: [],
  back_from_snooze: false, back_at: null, ...over,
});

export const message = (id: string, over: Partial<MailMessage> = {}): MailMessage => ({
  message_id: id, from_name: "Sender 1", from_addr: "s1@x.test", to: ["ops@northwind.example.com"], cc: [], sent_at: new Date().toISOString(),
  html: null, text: "Hello there", blocked_images: 0, attachments: [], invite: null, error: null, ...over,
});

export function installFakeEmailApi(over: Partial<FakeState> = {}): FakeState {
  const state: FakeState = { accounts: [account()], conversations: [conversation(1), conversation(2)], messages: [message("m1")], templates: [], jobs: [], calls: [], draftCount: 0, ...over };
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const path = url.pathname.replace("/api/email", "");
    const method = init?.method ?? "GET";
    const body = init?.body instanceof FormData ? Object.fromEntries(init.body.entries()) : init?.body ? JSON.parse(String(init.body)) : undefined;
    state.calls.push({ method, path: path + url.search, body });
    if (state.hold && path === "/messages/actions") await state.hold;
    if (state.failNext && method !== "GET") { const f = state.failNext; state.failNext = undefined; return json({ detail: { code: f.code, message: f.message } }, f.status); }
    if (path === "/accounts") return json({ accounts: state.accounts });
    if (path === "/conversations") return json({ conversations: state.conversations, next: null });
    if (path === "/search") return json({ conversations: state.conversations.slice(0, 2), problems: [] });
    if (path === "/templates") return json({ templates: state.templates });
    if (path === "/scheduled" && method === "GET") return json({ jobs: state.jobs });
    if (path === "/scheduled") return json({ id: 1 });
    if (path === "/threads-read") return json({ done: 1 });
    if (path.startsWith("/threads/")) return json({ subject: "Subject 1", messages: state.messages });
    if (path.startsWith("/signatures/")) return json({ text: "" });
    if (path === "/drafts") return json({ account_id: "acc_1", draft_id: `d${++state.draftCount}`, saved_at: new Date().toISOString() });
    if (path === "/messages/actions") return json({ done: 1 });
    if (path.startsWith("/invites/")) return json({ answer: (body as { answer: string }).answer, calendar: state.calendar ?? null });
    if (path === "/invites-remove") return json({ removed: true });
    if (path === "/send") return new Response(null, { status: 204 });
    return json({ detail: { code: "not_found", message: `no fake for ${method} ${path}` } }, 404);
  }));
  return state;
}
