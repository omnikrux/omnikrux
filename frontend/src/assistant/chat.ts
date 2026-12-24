// The assistant's chat, held outside React so the page and the small window show one and the same chat and one running answer.
// Leaving the page (or minimizing the window) never stops an answer: only Stop, a new chat or leaving a chat does.
import { useSyncExternalStore } from "react";
import { deleteEmpty, failure, getJson, HttpError, patchJson, postJson, postEmpty } from "../api/http";
import { get, put, type AssistantContext } from "../features/shell/assistant";
import { streamTurn, type Att, type Draft, type Opened, type Room, type Said, type Stored } from "./api";
import { readWords } from "./Card";
import { dashboardHash } from "../route";

type Kind = "user" | "assistant" | "tool" | "prep" | "error" | "stopped" | "next" | "applied" | "reads";
export type Entry = {
  id: number; k: Kind; text: string; href?: string; act?: "usage" | "signin" | "retry" | null; at?: string; turn?: number;
  reads?: { from: string; words: string; href?: string }[]; again?: { words: string; step: string; line: number };
  /** The server's id of a stored message: what edit, try again and a new chat from here point at. */
  mid?: number; files?: Stored[]; sent?: Att[]; apps?: string[]; model?: string;
  /** On an applied line, the change it applied: what Undo names. */
  undo?: string;
};
export interface Queued { text: string; files: Att[]; model: string }
interface State {
  conv: string | null; log: Entry[]; loading: boolean; busy: boolean; announce: string; usesApps: boolean; priv: boolean; gone: boolean;
  room: Room | null; upto: number | null; shortening: boolean; text: string; files: Att[]; queued: Queued | null; chosen: string;
  /** Ask without the page in view (the window's box) and, on the page, the page the person came from. */
  alone: boolean; withPage: boolean; last: AssistantContext | null; next: { conv: string; words: string; step: string } | null;
}

export const KEY_MODEL = "omnikrux.assistant.model", KEY_CONV = "omnikrux.assistant.conversation";
export const MAX_FILES = 5, MAX_FILE = 5_000_000, MAX_ALL = 10_000_000;
const stored = (k: string) => { try { return localStorage.getItem(k); } catch { return null; } };
const blank = (): State => ({ conv: null, log: [], loading: false, busy: false, announce: "", usesApps: true, priv: false, gone: false, room: null, upto: null, shortening: false,
  text: "", files: [], queued: null, chosen: stored(KEY_MODEL) ?? "", alone: false, withPage: false, last: null, next: null });
let S: State = blank();
const subs = new Set<() => void>();
export const chat = () => S;
/** The chat the person had open last time, or null: read when a view first shows. */
export const remembered = () => stored(KEY_CONV);
/** A clean store: the running answer and a chat still opening are let go, so nothing they say lands afterwards. Sign out runs it too. */
export const reset = () => { stop?.abort(); stop = null; answering = 0; load?.abort(); load = null; S = blank(); subs.forEach(f => f()); };
// signOut.ts (in the startup bundle) cannot import this file: it asks by event.
if (typeof window !== "undefined") window.addEventListener("omnikrux:forget", reset);
export function set(patch: Partial<State>) {
  S = { ...S, ...patch };
  subs.forEach(f => f());
}
export const useChat = <K extends keyof State>(k: K): State[K] => useSyncExternalStore(f => { subs.add(f); return () => { subs.delete(f); }; }, () => S[k]);

let seq = 0, stop: AbortController | null = null, answering = 0, load: AbortController | null = null;
export const entry = (k: Kind, text: string, act?: Entry["act"]): Entry => ({ id: ++seq, k, text, act });
export const answeringId = () => answering;
export const stopper = () => stop;
const edit = (f: (l: Entry[]) => Entry[]) => set({ log: f(S.log) });

/** The page the person came from: the last context of any other app, kept in memory only. */
export const remember = (c: AssistantContext | null) => { if (c && c.app !== "assistant" && c !== S.last) set({ last: c }); };
export const choose = (v: string) => { try { localStorage.setItem(KEY_MODEL, v); } catch { /* not saved */ } set({ chosen: v }); };

const madeLink = (app: string, kind: string, id?: string | null) => app !== "monitoring" || !id ? undefined
  : /^dashboard_(create|save|copy|restore)$/.test(kind) ? dashboardHash({ id })
  : /^alert_rule_(create|save|pause|resume)$/.test(kind) ? `#/monitoring/alerts/${encodeURIComponent(id)}` : undefined;
export const appliedLine = (title: string, app: string, kind: string, id: string | null | undefined, at?: string, undo?: string): Entry => ({ ...entry("applied", title), href: madeLink(app, kind, id), at, undo });
export const fromServer = (m: Said): Entry[] => {
  if (m.role === "applied") return [appliedLine(m.text, m.meta?.app ?? "", m.meta?.kind ?? "", m.meta?.made?.id, m.at, m.meta?.draft)];
  if (m.meta?.next) return [{ ...entry("next", `Planned next: ${m.meta.next}`), mid: m.id }];
  return [
    ...(m.text ? [{ ...entry(m.role, m.text), mid: m.id, files: m.files, at: m.at, model: m.meta?.model }, ...(m.meta?.stopped ? [entry("stopped", "This answer was stopped.")] : [])] : []),
    ...(m.meta?.error ? [entry("error", m.meta.error)] : []),
  ];
};

/** What the model gets as the page in view. On the page there is none, unless the person asks for the one they came from. */
function contextNow(): AssistantContext {
  const b = get("base"), d = get("detail");
  if (b?.app === "assistant") return S.withPage && S.last ? { app: S.last.app, page: S.last.page } : { app: "hub" };
  const c = b && d?.app === b.app ? { ...b, ...d, page: d.page ?? b.page, selection: d.selection?.slice(0, 20) } : b ?? { app: "hub" };
  return S.alone ? { app: c.app } : { ...c, selection: c.selection?.slice(0, 20) };
}

/** The open chat comes from the server; one a turn has just made already holds its log. */
export function openChat(id: string | null) {
  if (id === S.conv && !S.gone) return;
  leave();
  try { if (id) localStorage.setItem(KEY_CONV, id); else localStorage.removeItem(KEY_CONV); } catch { /* not saved */ }
  set({ conv: id, log: [], loading: !!id, gone: false, announce: "", room: null, upto: null, priv: false, text: "", files: [], queued: null });
  if (id) void read(id);
}
export function newChat(priv = false) {
  leave();
  try { localStorage.removeItem(KEY_CONV); } catch { /* not saved */ }
  set({ conv: null, log: [], loading: false, gone: false, announce: "", room: null, upto: null, priv, usesApps: true, text: "", files: [], queued: null });
}
async function read(id: string, idle = false) {
  load?.abort();
  const gone = load = new AbortController();
  try {
    const c = await getJson<Opened>(`/api/assistant/conversations/${encodeURIComponent(id)}`, gone.signal);
    if (S.conv !== id || (idle && S.busy)) return;
    set({ log: c.messages.flatMap(fromServer), loading: false, room: c.room, upto: c.summary_upto, usesApps: c.uses_apps ?? true });
  } catch (e) {
    if (gone.signal.aborted || S.conv !== id) return;
    try { localStorage.removeItem(KEY_CONV); } catch { /* not saved */ }
    if (e instanceof HttpError && e.status === 404) set({ log: [], loading: false, gone: true, conv: null });
    else set({ log: [entry("error", failure(e))], loading: false, conv: null });
  }
}
/** The running turn is let go, so what it still has to say cannot land in the chat opened next. */
export function leave() { stop?.abort(); stop = null; answering = 0; set({ busy: false, queued: null }); }
export const stopAnswer = () => stop?.abort();

export const setUsesApps = (on: boolean) => {
  set({ usesApps: on });
  if (S.conv && !S.priv) void patchJson(`/api/assistant/conversations/${encodeURIComponent(S.conv)}`, { uses_apps: on }).catch(() => { /* the next turn saves it */ });
};

const wordsOf = (e: unknown) => e instanceof HttpError && e.status === 413 ? "This message is too long for this model. Shorten it." : failure(e);

export interface SendOpts { step?: string; /** The applied change to reverse: the server hands the model its old values. */ undo?: string; model: string; files?: Att[]; replaceFrom?: number; keepFiles?: string[]; /** Try again: a refusal shows only the error line, nothing goes back to the box. */ retry?: boolean; qc?: { invalidateQueries: (o: { queryKey: unknown[] }) => unknown } }
/** Asks. `step`: the window sends this turn by itself; the person sees the step, not the words. `replaceFrom`: edit and ask again, or try again. */
export async function send(words: string, o: SendOpts): Promise<boolean> {
  const files = o.files ?? [];
  if (!words.trim() || S.busy || !o.model) return false;
  const priv = S.priv, conv = S.conv, replacing = o.replaceFrom !== undefined;
  const mine = entry("assistant", "");
  const line: Entry = o.step ? entry("next", `Planned next: ${o.step}`) : { ...entry("user", words), files: files.map(f => ({ id: "", name: f.name, type: f.type, size: f.size })), sent: priv ? files : undefined };
  const body = {
    conversation_id: priv ? undefined : conv ?? undefined, text: words, context: contextNow(), model_id: o.model, next: o.step, undo: o.undo, uses_apps: S.usesApps,
    files: files.map(({ name, type, data }) => ({ name, type, data })), replace_from: o.replaceFrom, keep_files: o.keepFiles?.length ? o.keepFiles : undefined,
    ...(priv ? { private: true, earlier: S.log.filter(e => e.k === "user" || (e.k === "assistant" && e.text)).slice(-40).map(e => ({ role: e.k, text: e.text, apps: e.apps ?? [], files: (e.sent ?? []).map(({ name, type, data }) => ({ name, type, data })) })) } : {}),
  };
  let begun = false;
  // A replacement waits for the server's first word: a refused question deletes nothing, here or there.
  const begin = () => {
    if (begun) return; begun = true;
    const at = replacing ? S.log.findIndex(e => e.mid === o.replaceFrom) : -1;
    const keep = replacing ? (at < 0 ? S.log : S.log.slice(0, at)).concat(S.log.slice(at < 0 ? S.log.length : at).filter(e => e.k === "applied")) : S.log;
    set({ log: [...keep, line, mine], text: S.text === words ? "" : S.text, files: S.files.filter(f => !o.files?.includes(f)), upto: replacing && S.upto !== null && at >= 0 && S.log[at].mid !== undefined && S.log[at].mid! <= S.upto ? null : S.upto });
  };
  if (!replacing) begin();
  answering = mine.id;
  const ctl = stop = new AbortController();
  set({ busy: true, announce: "", gone: false });
  const upd = (f: (e: Entry) => Entry) => edit(l => l.map(e => e.id === mine.id ? f(e) : e));
  let sawDone = false, cut = false, failed = false, said = false, refused = false;
  const giveBack = () => { if (!o.step && !o.retry && !o.undo) set({ text: S.text || words, files: S.files.length ? S.files : files }); };
  const problem = (text: string, act?: Entry["act"]): Entry => ({ ...entry("error", text, act), again: o.step ? { words, step: o.step, line: line.id } : undefined });
  try {
    for await (const ev of streamTurn(body, ctl.signal)) {
      if (ctl.signal.aborted) break;
      if (ev.event === "id") { begin(); set({ conv: ev.data }); try { localStorage.setItem(KEY_CONV, ev.data); } catch { /* not saved */ } continue; }
      begin();
      if (ev.event === "text" || ev.event === "tool" || ev.event === "proposal" || ev.event === "error") said = true;
      if (ev.event === "text") upd(e => ({ ...e, text: e.text + ev.data.text }));
      else if (ev.event === "tool") edit(l => { // lines about the work sit above the answer they belong to
        const at = l.findIndex(e => e.id === mine.id), add = (e: Entry) => at < 0 ? [...l, e] : [...l.slice(0, at), e, ...l.slice(at)];
        if (ev.data.not_prepared) { const k = l.filter(e => e.k !== "prep"), i = k.findIndex(e => e.id === mine.id), w = entry("tool", `Nothing prepared: ${ev.data.not_prepared}`); return i < 0 ? [...k, w] : [...k.slice(0, i), w, ...k.slice(i)]; }
        if (ev.data.name.includes("prepare_")) return l.some(e => e.k === "prep") ? l : add(entry("prep", "Preparing a change…"));
        if (ev.data.failed) return add({ ...entry("tool", `Couldn't read ${ev.data.read_from}`), href: ev.data.link });
        const one = { from: ev.data.read_from, words: readWords(`${ev.data.read_from}: ${ev.data.name.split("__").pop()}`), href: ev.data.link };
        return l.some(e => e.turn === mine.id) ? l.map(e => e.turn === mine.id ? { ...e, reads: [...e.reads!, one] } : e) : add({ ...entry("reads", ""), turn: mine.id, reads: [one] });
      });
      else if (ev.event === "proposal") { edit(l => l.filter(e => e.k !== "prep")); put({ proposals: [...get("proposals").filter(p => p.id !== ev.data.id), ev.data] }); }
      else if (ev.event === "error") { refused = !said || refused; edit(l => [...l, problem(ev.data.message, ev.data.action)]); giveBack(); }
      else if (ev.event === "usage") void o.qc?.invalidateQueries({ queryKey: ["assistant", "providers"] });
      else if (ev.event === "done") {
        sawDone = true; cut = !!ev.data.stopped;
        const d = ev.data;
        edit(l => [...l.map(e => e.id === line.id && d.user_message_id ? { ...e, mid: d.user_message_id } : e.id === mine.id ? { ...e, mid: d.message_id, apps: d.apps } : e),
          ...(d.notes ?? []).map(n => entry("tool", n))]);
        if (d.room) set({ room: d.room });
      }
    }
  } catch (e) {
    failed = true;
    if (!ctl.signal.aborted) { if (!replacing) begin(); edit(l => [...l.filter(x => x.id !== mine.id || x.text), problem(wordsOf(e))]); giveBack(); }
  }
  if (ctl.signal.aborted) { if (stop === ctl) edit(l => [...l, entry("stopped", "You stopped this answer.")]); }
  else if (!failed && (!sawDone || cut)) edit(l => [...l, entry("error", "This answer is incomplete.")]);
  else if (!failed && !said) { edit(l => [...l, problem("The model sent no answer. Ask again, or pick another model.")]); giveBack(); }
  if (stop !== ctl) { void refresh(o.qc); return false; }
  answering = 0;
  edit(l => l.filter(e => e.k !== "prep" && (e.id !== mine.id || e.text)));
  const q = S.queued, good = !failed && !refused && sawDone && !cut && !ctl.signal.aborted;
  set({ busy: false, queued: null });
  void refresh(o.qc);
  // A stopped or cut turn is stored without an id here: read the chat again so the last question can be edited.
  if ((ctl.signal.aborted || (!good && !failed)) && S.conv && !S.priv) void read(S.conv, true);
  if (q) { if (good) void send(q.text, { model: q.model, files: q.files, qc: o.qc }); else set({ text: [S.text, q.text].filter(Boolean).join("\n\n"), files: [...S.files, ...q.files].slice(0, MAX_FILES) }); }
  return replacing && !begun;
}

export async function refresh(qc?: SendOpts["qc"]) {
  try { const d = await getJson<Draft[] | { proposals: Draft[] }>("/api/assistant/proposals"); put({ proposals: Array.isArray(d) ? d : d.proposals }); } catch { /* the pill polls again */ }
  void qc?.invalidateQueries({ queryKey: ["assistant", "conversations"] });
  void qc?.invalidateQueries({ queryKey: ["assistant", "providers"] });
}

/** One message waits its turn; Stop or an error gives it back to the box. */
export const queue = (q: Queued | null) => set({ queued: q });

/** The box is sent with its files, or queued while an answer runs. True when a replaced message was refused (see `send`). */
export async function submit(model: string, qc?: SendOpts["qc"], more: Pick<SendOpts, "replaceFrom" | "keepFiles"> = {}): Promise<boolean> {
  const { text, files, queued, busy } = S;
  if (!text.trim()) return false;
  if (busy) { if (!queued) { queue({ text, files, model }); set({ text: "", files: [] }); } return false; }
  return send(text, { model, files, qc, ...more });
}

export async function shorten(model: string, qc?: SendOpts["qc"]): Promise<string | null> {
  if (!S.conv || S.shortening) return null;
  set({ shortening: true });
  try {
    await postJson(`/api/assistant/conversations/${encodeURIComponent(S.conv)}/shorten`, { model_id: model });
    await read(S.conv);
    void qc?.invalidateQueries({ queryKey: ["assistant", "providers"] });
    return null;
  } catch (e) { return e instanceof HttpError && e.code === "nothing_to_shorten" ? "There is not enough to shorten yet." : failure(e); }
  finally { set({ shortening: false }); }
}
/** A new chat with the messages up to this one; the person lands in it. */
export async function branchFrom(mid: number): Promise<string | null> {
  if (!S.conv) return null;
  const c = await postJson<{ id: string }>(`/api/assistant/conversations/${encodeURIComponent(S.conv)}/branch`, { message_id: mid });
  return c.id;
}
export async function change(id: string, patch: Record<string, unknown>) { return patchJson(`/api/assistant/conversations/${encodeURIComponent(id)}`, patch); }
export async function drop(id: string) { await deleteEmpty(`/api/assistant/conversations/${encodeURIComponent(id)}`); if (id === S.conv) newChat(); }
export { postEmpty };

/** The chat says the same thing to the window and the page: the log, then the line where the summary ends. */
export const summaryAt = (log: Entry[], upto: number | null) => upto === null ? -1 : log.reduce((at, e, i) => e.mid !== undefined && e.mid <= upto ? i : at, -1);

/** A file or picture, read in the browser: the type from its name only decides what the box shows; the server decides what it is. */
export async function attach(list: File[], have: Att[]): Promise<{ files: Att[]; problem: string | null }> {
  let files = [...have], problem: string | null = null;
  for (const f of list) {
    if (files.length >= MAX_FILES) { problem = `Up to ${MAX_FILES} files go with one message.`; break; }
    if (f.size > MAX_FILE) { problem = `${f.name} is over 5 MB.`; continue; }
    if (files.reduce((n, x) => n + x.size, 0) + f.size > MAX_ALL) { problem = "The files together are over 10 MB."; break; }
    let data: string;
    try { data = await new Promise<string>((ok, no) => { const r = new FileReader(); r.onload = () => ok(String(r.result).split(",")[1] ?? ""); r.onerror = () => no(r.error); r.readAsDataURL(f); }); }
    catch { problem = `${f.name || "A file"} could not be read.`; continue; }
    files = [...files, { name: f.name || "pasted", type: f.type || "application/octet-stream", size: f.size, data }];
  }
  return { files, problem };
}
