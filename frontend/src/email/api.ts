// Every call to the Email app's own routes. The server answers errors as {detail: {code, message}}.
/** Who has taken a conversation of a shared mailbox (I have this). */
export interface Claim { person_id: string; name: string; at: string; mine: boolean }
export interface MailFolder { folder_id: string; name: string; role: string; parent: string | null; unread: number; total?: number }
export interface AccountStatus { phase: "waiting" | "syncing" | "done"; updated_at: string | null; stale: boolean; problem: { code: string; message: string } | null }
export interface MailAccount {
  id: string; provider: "microsoft" | "google" | "imap"; address: string; name: string; state: string;
  needs: string[]; missing: string[]; folders: MailFolder[]; status: AccountStatus;
  shared?: boolean; // other people use this mailbox too: I have this shows
}
export interface Conversation {
  account_id: string; thread_id: string; message_ids: string[]; from_name: string; from_addr: string; to_name?: string; wake_at?: string | null; wake_jobs?: number[]; subject: string;
  sent_at: string; count: number; unread: boolean; flagged: boolean; has_attachment: boolean; invite: boolean;
  labels: string[]; back_from_snooze: boolean; back_at: string | null;
  sending?: boolean; // a mail on its way out, shown before the server has it
  claim?: Claim | null; // who has it, on a shared mailbox
  moving?: boolean; // a moved conversation, shown in its new folder before the server lists it there
}
export interface Invite {
  uid: string; title: string; start: string; end: string; tz: string; location: string;
  organizer_name: string; organizer_addr: string; guests: number; answer: "accepted" | "tentative" | "declined" | null;
  cancelled: boolean; calendar?: boolean; // calendar: Calendar is installed, so a cancellation can be removed there
}
/** What Calendar did with an answered invite; null (nothing to say) when it is not installed. */
export interface CalendarSaid { state: "added" | "choose" | "down" | "failed"; name: string | null }
export interface Attachment { part: number; filename: string; size: number; content_type: string }
export interface MailMessage {
  message_id: string; from_name: string; from_addr: string; to: string[]; cc: string[]; bcc: string[]; sent_at: string | null;
  html: string | null; text: string | null; blocked_images: number; attachments: Attachment[]; invite: Invite | null;
  error: string | null; // set when Email can't read this message safely; the rest is empty
  unread?: boolean; // not read yet on the server: the reader keeps it open
}
export interface Template { id: number; name: string; shortcut: string; body: string; version?: string }
export interface ScheduledJob { id: number; account_id: string; draft_id: string; due_at: string; tz: string; state: "pending" | "missed" | "failed"; reason?: string; unsure?: boolean; subject?: string; to?: string }
export type MailAction = "read" | "unread" | "flag" | "unflag" | "archive" | "move" | "trash" | "delete";

export class EmailError extends Error {
  constructor(readonly status: number, readonly code: string, message: string, readonly claim?: Claim | null) { super(message); }
}

async function call<T>(method: string, path: string, body?: unknown, seen?: (h: Headers) => void, signal?: AbortSignal, keepalive?: boolean): Promise<T> {
  const form = body instanceof FormData;
  let res: Response;
  try {
    res = await fetch(`/api/email${path}`, {
      method, signal, keepalive,
      ...(body === undefined ? {} : form ? { body } : { headers: { "content-type": "application/json" }, body: JSON.stringify(body) }),
    });
  } catch {
    throw new EmailError(0, "unreachable", "Can't reach the console's server. Check that it's running, then try again.");
  }
  if (!res.ok) {
    let code = "failed";
    let message = `${res.status} ${res.statusText}`.trim();
    let claim: Claim | null | undefined;
    try {
      const { detail } = await res.json();
      if (detail && typeof detail === "object") claim = detail.claim;
      if (detail && typeof detail === "object" && typeof detail.message === "string") { code = String(detail.code ?? code); message = detail.message; }
      else if (typeof detail === "string") message = detail;
      else if (Array.isArray(detail) && typeof detail[0]?.msg === "string") message = `That value is not valid: ${detail[0].msg}.`;
    } catch { /* not JSON */ }
    throw new EmailError(res.status, code, message, claim);
  }
  seen?.(res.headers);
  if (res.status === 204 || res.status === 202 && !res.headers.get("content-length")) return undefined as T;
  try { return (await res.json()) as T; }
  catch { throw new EmailError(res.status, "bad_answer", "The server sent an answer that could not be read. Try again."); }
}

/** The words to show for a failure: only an EmailError's own message, never a raw error text. */
export const words = (e: unknown, fallback = "That did not work. Try again.") => (e instanceof EmailError ? e.message : fallback);

const enc = encodeURIComponent;
const query = (params: Record<string, string | string[] | undefined>) => {
  const q = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) for (const one of Array.isArray(v) ? v : [v]) if (one) q.append(k, one);
  const text = q.toString();
  return text ? `?${text}` : "";
};

export interface ListQuery { view: "inbox" | "drafts" | "snoozed" | "flagged"; account?: string; folder?: string; filter: "all" | "unread" | "flagged"; before?: string }
export interface Draft { account_id: string; mode: "new" | "reply" | "reply_all" | "forward"; reply_to?: string; to: string; cc: string; bcc: string; subject: string; body: string; draft_id?: string; files: File[]; keep?: string[]; from_address?: string }

export const api = {
  accounts: () => call<{ accounts: MailAccount[]; attachment_limit?: number }>("GET", "/accounts"),
  createFolder: (account_id: string, name: string) => call<{ folder_id: string; name: string }>("POST", "/folders", { account_id, name }),
  renameFolder: (account_id: string, folder_id: string, name: string) => call<{ folder_id: string; name: string }>("PATCH", `/folders/${enc(account_id)}/${enc(folder_id)}`, { account_id, name }),
  deleteFolder: (account_id: string, folder_id: string) => call<{ done: boolean }>("DELETE", `/folders/${enc(account_id)}/${enc(folder_id)}`),
  refresh: (id: string) => call<void>("POST", `/accounts/${enc(id)}/refresh`),
  conversations: (q: ListQuery, signal?: AbortSignal) => call<{ conversations: Conversation[]; next: string | null; syncing: boolean }>("GET", `/conversations${query({ ...q })}`, undefined, undefined, signal),
  search: (q: string, account?: string, signal?: AbortSignal) => call<{ conversations: Conversation[]; problems: { account_id: string; code: string; message: string }[] }>("GET", `/search${query({ q, account })}`, undefined, undefined, signal),
  thread: (account: string, thread: string, o: { images?: string[]; ids?: string[] } = {}, signal?: AbortSignal) =>
    call<{ subject: string; messages: MailMessage[]; claim?: Claim | null }>("GET", `/threads/${enc(account)}/${enc(thread)}${query({ images: o.images, ids: o.ids })}`, undefined, undefined, signal),
  claim: (account: string, thread: string, instead_of: string | null) => call<{ claim: Claim }>("PUT", `/threads/${enc(account)}/${enc(thread)}/claim`, { instead_of }),
  giveBack: (account: string, thread: string) => call<{ claim: Claim | null }>("DELETE", `/threads/${enc(account)}/${enc(thread)}/claim`),
  markRead: (account_id: string, thread_id: string) => call<{ done: number }>("POST", "/threads-read", { account_id, thread_id }),
  // keepalive lets a change started as the page closes still reach the server
  act: (account_id: string, message_ids: string[], action: MailAction, folder_id?: string, keepalive?: boolean) => call<{ done: number }>("POST", "/messages/actions", { account_id, message_ids, action, folder_id }, undefined, undefined, keepalive),
  answer: (account: string, message: string, answer: "accept" | "tentative" | "decline") => call<{ answer: string; calendar: CalendarSaid | null }>("POST", `/invites/${enc(account)}/${enc(message)}`, { answer }),
  removeFromCalendar: (uid: string, organizer: string) => call<{ removed: boolean }>("POST", "/invites-remove", { uid, organizer }),
  saveDraft: (d: Draft) => {
    const form = new FormData();
    form.set("account_id", d.account_id); form.set("mode", d.mode);
    if (d.reply_to) form.set("reply_to", d.reply_to);
    if (d.draft_id) form.set("draft_id", d.draft_id);
    if (d.from_address) form.set("from_address", d.from_address);
    form.set("tz", Intl.DateTimeFormat().resolvedOptions().timeZone);  // the quote shows the reader's own time
    for (const k of ["to", "cc", "bcc", "subject", "body"] as const) form.set(k, d[k]);
    for (const f of d.files) form.append("files", f);
    for (const k of d.keep ?? []) form.append("keep", k);  // attachments of the saved draft to carry over
    return call<{ account_id: string; draft_id: string; saved_at: string }>("POST", "/drafts", form);
  },
  deleteDraft: (account: string, draft: string) => call<void>("DELETE", `/drafts/${enc(account)}/${enc(draft)}`),
  /** Resolves to false when the mail went out but no copy could be filed in the Sent folder. */
  send: async (account_id: string, draft_id: string, thread_id?: string) => {
    let kept = true;
    await call<void>("POST", "/send", { account_id, draft_id, thread_id }, (h) => { kept = h.get("X-Sent-Copy") !== "missing"; });
    return kept;
  },
  senders: (account: string) => call<{ senders: { address: string; name: string }[]; editable: boolean; version: string; partial?: boolean }>("GET", `/senders/${enc(account)}`),
  setSenders: (account: string, senders: { address: string; name: string }[], version?: string) => call<{ senders: { address: string; name: string }[]; editable: boolean; version: string }>("PUT", `/senders/${enc(account)}`, { senders, version }),
  signature: (account: string) => call<{ text: string; version: string }>("GET", `/signatures/${enc(account)}`),
  setSignature: (account: string, text: string, version?: string) => call<{ text: string; version: string }>("PUT", `/signatures/${enc(account)}`, { text, version }),
  templates: () => call<{ templates: Template[] }>("GET", "/templates"),
  addTemplate: (t: Omit<Template, "id">) => call<unknown>("POST", "/templates", t),
  changeTemplate: (id: number, t: Omit<Template, "id">) => call<unknown>("PUT", `/templates/${id}`, t),
  removeTemplate: (id: number) => call<void>("DELETE", `/templates/${id}`),
  snooze: (account_id: string, message_ids: string[], until: Date, tz: string) => call<{ snoozed: number; jobs: number[] }>("POST", "/snooze", { account_id, message_ids, until: until.toISOString(), tz }),
  unsnooze: (job: number) => call<void>("DELETE", `/snooze/${job}`),
  schedule: (account_id: string, draft_id: string, due: Date, tz: string) => call<{ id: number }>("POST", "/scheduled", { account_id, draft_id, due_at: due.toISOString(), tz }),
  scheduled: () => call<{ jobs: ScheduledJob[] }>("GET", "/scheduled"),
  /** Moves a waiting, missed or failed mail to a new time; "running" once it began sending. */
  changeTime: (id: number, due: Date, tz: string) => call<{ result: "changed" | "gone" | "running" }>("PUT", `/scheduled/${id}`, { due_at: due.toISOString(), tz }),
  sendNow: (id: number) => call<{ result: "sent" | "gone" | "running" }>("POST", `/scheduled/${id}/send-now`),
  unschedule: (id: number) => call<{ result: "unscheduled" | "gone" | "running" }>("DELETE", `/scheduled/${id}?keep_draft=true`),
  discard: (id: number) => call<{ result: "discarded" | "gone" | "running" }>("DELETE", `/scheduled/${id}`),
};
