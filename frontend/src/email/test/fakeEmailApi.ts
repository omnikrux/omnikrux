// A fetch stand-in for the Email app's routes: answers from a plain state object and records calls.
import { vi } from "vitest";
import type { CalendarSaid, Claim, Conversation, MailAccount, MailMessage, ScheduledJob, Template } from "../api";

export interface Call { method: string; path: string; body: unknown }
export interface FakeState {
  accounts: MailAccount[]; conversations: Conversation[]; messages: MailMessage[]; templates: Template[]; jobs: ScheduledJob[];
  calendar?: CalendarSaid | null;
  failNext?: { status: number; code: string; message: string };
  hold?: Promise<void>;  // actions wait for it, as a slow server would
  more?: Conversation[];  // a second page of /conversations
  syncing?: boolean;  // /conversations says the server is still reading the folder
  holdThread?: Promise<void>; holdRead?: Promise<void>; holdList?: Promise<void>; holdSearch?: Promise<void>;  // those answers wait for it
  signature?: string;  // GET /signatures answers it
  sendersPartial?: boolean;  // GET /senders says the list is only the own address because the provider did not answer
  senders?: { address: string; name: string }[];  // GET /senders answers them (own address first)
  claimTakenBy?: Claim;  // PUT /claim is refused: somebody got there first
  sendFails?: boolean;  // POST /send is refused
  down?: boolean;  // accounts and lists answer 502
  sendResult?: "sent" | "gone" | "running"; discardResult?: "discarded" | "gone" | "running";
  signals: { path: string; signal?: AbortSignal | null }[];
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
  message_id: id, from_name: "Sender 1", from_addr: "s1@x.test", to: ["ops@northwind.example.com"], cc: [], bcc: [], sent_at: new Date().toISOString(),
  html: null, text: "Hello there", blocked_images: 0, attachments: [], invite: null, error: null, ...over,
});

export function installFakeEmailApi(over: Partial<FakeState> = {}): FakeState {
  const state: FakeState = { accounts: [account()], conversations: [conversation(1), conversation(2)], messages: [message("m1")], templates: [], jobs: [], calls: [], signals: [], draftCount: 0, ...over };
  const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const url = new URL(String(input), "http://localhost");
    const path = url.pathname.replace("/api/email", "");
    const method = init?.method ?? "GET";
    const body = init?.body instanceof FormData ? Object.fromEntries(init.body.entries()) : init?.body ? JSON.parse(String(init.body)) : undefined;
    state.calls.push({ method, path: path + url.search, body });
    state.signals.push({ path, signal: init?.signal });
    if (state.down && method === "GET" && (path === "/accounts" || path === "/conversations")) return json({ detail: { code: "hub_unreachable", message: "The mail server did not answer." } }, 502);
    if (state.holdThread && path.startsWith("/threads/")) await state.holdThread;
    if (state.holdRead && path === "/threads-read") await state.holdRead;
    if (state.holdList && path === "/conversations") await state.holdList;
    if (state.holdSearch && path === "/search") await state.holdSearch;
    if (state.hold && path === "/messages/actions") await state.hold;
    if (state.failNext && method !== "GET") { const f = state.failNext; state.failNext = undefined; return json({ detail: { code: f.code, message: f.message } }, f.status); }
    if (path === "/accounts") return json({ accounts: state.accounts });
    if (path === "/conversations" && state.more) return url.searchParams.get("before") ? json({ conversations: state.more, next: null }) : json({ conversations: state.conversations, next: "p2" });
    if (path === "/conversations") return json({ conversations: state.conversations, next: null, syncing: !!state.syncing });
    if (path === "/search") return json({ conversations: state.conversations.slice(0, 2), problems: [] });
    if (path === "/templates") return json({ templates: state.templates });
    if (path === "/scheduled" && method === "GET") return json({ jobs: state.jobs });
    if (path.endsWith("/send-now")) return json({ result: state.sendResult ?? "sent" });
    if (path.startsWith("/scheduled/")) return json({ result: state.discardResult ?? (url.searchParams.has("keep_draft") ? "unscheduled" : "discarded") });
    if (path === "/scheduled") return json({ id: 1 });
    if (path.endsWith("/claim")) {
      if (method === "DELETE") return json({ claim: null });
      return state.claimTakenBy ? json({ detail: { code: "claim_taken", message: `${state.claimTakenBy.name} has this now.`, claim: state.claimTakenBy } }, 409) : json({ claim: { person_id: "u-me", name: "Me", at: new Date().toISOString(), mine: true } });
    }
    if (path === "/threads-read") return json({ done: 1 });
    // like the server: a thread the cache does not know (a scheduled draft asked by its own id) has no subject
    if (path.startsWith("/threads/")) return json({ subject: state.jobs?.some((j) => path.endsWith(`/${j.draft_id}`)) ? "" : "Subject 1", messages: state.messages });
    if (path.startsWith("/senders/")) return json({ senders: state.senders ?? [{ address: "ops@northwind.example.com", name: "" }], editable: true, version: "v1", partial: state.sendersPartial });
    if (path.startsWith("/signatures/")) return json({ text: state.signature ?? "" });
    if (method === "DELETE" && path.startsWith("/drafts/")) return new Response(null, { status: 204 });
    if (path === "/drafts") return json({ account_id: "acc_1", draft_id: `d${++state.draftCount}`, saved_at: new Date().toISOString() });
    if (path === "/messages/actions") {
      const { message_ids, action } = body as { message_ids: string[]; action: string };
      // a mail that left the folder is gone from the next answer, as on a real server
      if (["archive", "move", "trash", "delete"].includes(action)) state.conversations = state.conversations.filter((c) => !c.message_ids.some((m) => message_ids.includes(m)));
      return json({ done: 1 });
    }
    if (path.startsWith("/folders")) return json({ folder_id: "f-made", name: (body as { name?: string })?.name ?? "", done: true });
    if (path.startsWith("/invites/")) return json({ answer: (body as { answer: string }).answer, calendar: state.calendar ?? null });
    if (path === "/invites-remove") return json({ removed: true });
    if (path === "/send") return state.sendFails ? json({ detail: { code: "provider_unreachable", message: "The mail server did not answer." } }, 502) : new Response(null, { status: 204 });
    return json({ detail: { code: "not_found", message: `no fake for ${method} ${path}` } }, 404);
  }));
  return state;
}
