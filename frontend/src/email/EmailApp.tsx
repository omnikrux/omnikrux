import { useAssistantContext } from "../features/shell/assistant";
import { useEffect, useRef, useState, type CSSProperties } from "react";
import { useInfiniteQuery, useQuery, useQueryClient, type InfiniteData } from "@tanstack/react-query";
import { api, EmailError, words, type Conversation, type MailAccount, type MailAction, type MailMessage, type ScheduledJob } from "./api";
import { AccountAlerts, accountsEvery, isExpired, notGranted } from "./AccountAlerts";
import { Confirm } from "./Confirm";
import { Compose, type ComposeInit, type Outgoing } from "./Compose";
import { ConversationList, keyOf } from "./ConversationList";
import { FolderPane, sameView, type View } from "./FolderPane";
import { ListResizer, useListWidth } from "./ListResizer";
import { ReadingPane, type ReplyMode } from "./ReadingPane";
import { ScheduledMail } from "./ScheduledMail";
import { dueIn, ScheduledList } from "./ScheduledList";
import { hashView, viewHash } from "./viewAddress";
import { WhenPicker } from "./WhenPicker";
import { clock, localZone, whenText } from "./when";
import { useNow } from "../hooks/useNow";
import { useNeeds } from "../api/useNeeds";
import { plainKey } from "./keys";
import s from "./EmailApp.module.css";

export interface EmailAppProps { onOpenSettings(section?: "mail-accounts" | "channels"): void; onOpenAppSettings?(): void }
type Toast = { text: string; bad?: boolean; undo?: () => void; action?: { label: string; run(): void }; stay?: boolean };
const UNDO_MS = 5000;
type Tab = "all" | "unread" | "flagged";
type Marks = Record<string, Partial<Pick<Conversation, "unread" | "flagged">>>;
// the actions shown at once, before the server answers: which field each one sets
const FIELD: Partial<Record<MailAction, ["unread" | "flagged", boolean]>> = { read: ["unread", false], unread: ["unread", true], flag: ["flagged", true], unflag: ["flagged", false] };

// a moved conversation shows in its new folder for this long if the server has not listed it there by then
const ARRIVE_MS = 120000;
type Arrival = { c: Conversation; folder: string; at: number };
const prefix = (p: string, subject: string) => `${p} ${subject.replace(/^((re|fwd?):\s*)+/i, "").trim()}`.trim();
const chips = (q: string) => [...q.matchAll(/\b(from|to|subject|has):("[^"]+"|\S+)/gi)].map((m) => ({ raw: m[0], label: `${m[1].toLowerCase()}: ${m[2].replace(/"/g, "")}` }));
type Page = { conversations: Conversation[]; next: string | null; syncing?: boolean; problems: { account_id: string; code: string; message: string }[] };
type ListData = InfiniteData<Page, string | undefined>;

const dueText = dueIn;

export default function EmailApp({ onOpenSettings, onOpenAppSettings }: EmailAppProps) {
  const client = useQueryClient();
  const now = useNow(60000);  // the list and the alerts only need the minute; FolderPane keeps its own second clock
  const [view, setView] = useState<View>(() => hashView(window.location.hash).view);
  // a folder in the address waits for the accounts before it is known to exist
  const [checked, setChecked] = useState(view.kind !== "folder");
  const viewRef = useRef(view);
  viewRef.current = view;
  const [arrived, setArrived] = useState<Arrival[]>([]);
  const [peek, setPeek] = useState<ScheduledJob | null>(null);
  const [tab, setTab] = useState<Tab>("all");
  const [typed, setTyped] = useState("");
  const [search, setSearch] = useState("");
  useAssistantContext({ app: "email", page: view.kind, filters: { search } });
  const [selected, setSelected] = useState<Conversation | null>(null);
  const selectedRef = useRef(selected);
  selectedRef.current = selected;
  const opened = useRef(new Map<string, Conversation>());  // mails opened since the page loaded, for Forward
  const [want, setWant] = useState<string | null>(() => hashView(window.location.hash).open);  // a mail the address names, not shown yet
  const [compose, setCompose] = useState<ComposeInit | null>(null);
  const composeRef = useRef(compose);
  composeRef.current = compose;
  const [editing, setEditing] = useState(false);  // a scheduled mail is being taken off: one at a time, no new box meanwhile
  const [dragging, setDragging] = useState<Conversation | null>(null);
  const [snoozing, setSnoozing] = useState<Conversation | null>(null);
  const [drawer, setDrawer] = useState(false);
  const drawerBtn = useRef<HTMLButtonElement>(null);
  const closeDrawer = () => { setDrawer(false); drawerBtn.current?.focus(); };
  useEffect(() => {
    if (!drawer) return;
    const onEsc = (e: KeyboardEvent) => { if (e.key === "Escape") { setDrawer(false); drawerBtn.current?.focus(); } };
    document.addEventListener("keydown", onEsc);
    return () => document.removeEventListener("keydown", onEsc);
  }, [drawer]);
  // a drag that ends outside any folder (or is cancelled) must not leave the folders marked
  useEffect(() => {
    if (!dragging) return;
    const stop = () => setDragging(null);
    document.addEventListener("dragend", stop); document.addEventListener("drop", stop);
    return () => { document.removeEventListener("dragend", stop); document.removeEventListener("drop", stop); };
  }, [dragging]);
  const [toast, setToast] = useState<Toast | null>(null);
  const [hold, setHold] = useState(false);  // the toast has focus or the pointer: it stays
  useEffect(() => setHold(false), [toast]);
  const [hidden, setHidden] = useState<string[]>([]);
  // Archive and Move are held for a few seconds so Undo needs no new ids from the provider
  const pending = useRef<{ key: string; timer: number; run: () => Promise<void>; c: Conversation; action: MailAction; folder?: string } | null>(null);
  // every change goes to the provider one after another, in the order it was clicked
  const work = useRef<Promise<unknown>>(Promise.resolve());
  const queue = (job: () => Promise<unknown>) => { const run = work.current.then(job); work.current = run.catch(() => {}); return run; };
  const [marks, setMarks] = useState<Marks>({});
  const markSeq = useRef<Record<string, number>>({});
  const reading = useRef(new Map<string, (ok: boolean) => Promise<void>>());  // open conversations still to be marked read, by key
  const [outgoing, setOutgoing] = useState<Outgoing[]>([]);
  const outSeq = useRef(0);
  const [discarding, setDiscarding] = useState<ScheduledJob | null>(null);
  const [changing, setChanging] = useState<ScheduledJob | null>(null);
  const [noTrash, setNoTrash] = useState<Conversation | null>(null);
  const box = useRef<HTMLInputElement>(null);
  const [searchFocus, setSearchFocus] = useState(false);
  const needs = useNeeds("email", "operator", "Email");  // why a Viewer cannot change mail, or null
  const goSearch = useRef<() => void>(() => {});
  const isSearching = useRef(false);
  const middle = useRef<HTMLElement>(null);
  const [listWidth, setListWidth] = useListWidth();

  useEffect(() => {
    const onHash = () => {
      if (!/^#\/email(\/|$)/.test(window.location.hash)) return;
      const r = hashView(window.location.hash, accountsRef.current.length ? accountsRef.current : undefined);
      if (!sameView(viewRef.current, r.view)) change(r.view);
      // Back and Forward close and reopen the reader
      const known = r.open ? opened.current.get(r.open) ?? null : null;
      if (selectedRef.current && !r.open) focusRow(keyOf(selectedRef.current));
      setSelected(known);
      setWant(known ? null : r.open);
      if (r.missing) say("That folder was not found. Showing All inboxes.");
    };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  const accountsRef = useRef<MailAccount[]>([]);
  const step = useRef<(by: 1 | -1) => void>(() => {});
  const undo = useRef<(() => void) | undefined>(undefined);
  undo.current = toast?.undo;
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (!plainKey(e)) return;
      if (e.key === "/") { e.preventDefault(); goSearch.current(); }
      else if (e.key === "z") { if (undo.current) { e.preventDefault(); undo.current(); } }  // z undoes an Archive or Move, as in Gmail
      else if (e.key === "j" || e.key === "k") { e.preventDefault(); step.current(e.key === "j" ? 1 : -1); }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    if (!toast || toast.stay || hold) return;
    const id = window.setTimeout(() => setToast(null), toast.undo ? UNDO_MS : toast.action ? 10000 : 4000);
    return () => window.clearTimeout(id);
  }, [toast, hold]);
  // an Archive or Move waits for Undo, and keeps waiting while the toast is held
  useEffect(() => {
    const p = pending.current;
    if (!p || (hold && toast?.undo)) return;
    p.timer = window.setTimeout(() => { void flush(); }, UNDO_MS);
    return () => window.clearTimeout(p.timer);
  }, [toast, hold]);  // eslint-disable-line react-hooks/exhaustive-deps
  // closing the tab inside the Undo window still sends the change
  useEffect(() => {
    const onHide = () => {
      const p = pending.current; if (!p) return;
      pending.current = null; window.clearTimeout(p.timer);
      void api.act(p.c.account_id, p.c.message_ids, p.action, p.folder, true);
    };
    window.addEventListener("pagehide", onHide);
    return () => window.removeEventListener("pagehide", onHide);
  }, []);

  const accountsQ = useQuery({ queryKey: ["email", "accounts"], queryFn: () => api.accounts(), refetchInterval: (q) => accountsEvery(q.state.data?.accounts), retry: false });
  // a page load asks each account for new mail now, not at the next minute tick
  const asked = useRef(false);
  useEffect(() => {
    if (asked.current || !accountsQ.data) return;
    asked.current = true;
    for (const a of accountsQ.data.accounts) if (!isExpired(a) && !notGranted(a)) void api.refresh(a.id).catch(() => undefined);
  }, [accountsQ.data]);
  const templatesQ = useQuery({ queryKey: ["email", "templates"], queryFn: () => api.templates(), retry: false });
  const accounts = accountsQ.data?.accounts ?? [];
  const has = accounts.length > 0 || !accountsQ.isSuccess;  // no accounts is only said once the answer is in
  accountsRef.current = accounts;
  // the address names a folder: find it once the accounts are known, and fall back with a notice when it is not there
  useEffect(() => {
    if (checked || !accountsQ.data) return;
    setChecked(true);
    const r = hashView(window.location.hash, accountsQ.data.accounts);
    setView(r.view);
    setWant(r.open);  // a reload or a link opens its mail once the list has it
    if (r.missing) say("That folder was not found. Showing All inboxes.");
  }, [accountsQ.data, checked]);  // eslint-disable-line react-hooks/exhaustive-deps
  // the address follows the view and the open mail: a folder and a first opened mail each get a
  // history entry, so Back closes the reader and then returns to the folder before
  const openKey = selected ? keyOf(selected) : null;
  useEffect(() => {
    if (!checked || want || !window.location.hash.startsWith("#/email")) return;
    const there = hashView(window.location.hash, accounts);
    const same = !there.missing && sameView(there.view, view);
    if (same && there.open === openKey) return;
    const hash = viewHash(view, accounts, openKey), state = window.history.state;
    // a missing folder's address is rewritten to the view shown; one mail to the next keeps the entry
    if (there.missing || (same && there.open && (openKey || !state?.mail))) window.history.replaceState(state, "", hash);
    else if (same && !openKey) window.history.back();  // the reader closed: leave its entry
    else window.history.pushState({ ...state, mail: !!openKey }, "", hash);
  }, [view, checked, accounts, openKey, want]);
  const searching = search.trim() !== "" && view.kind !== "scheduled";
  isSearching.current = searching;
  // a search ignores the tabs on the server (they filter its answer below), so they stay out of its key
  const listKey = ["email", "list", view, searching ? "search" : tab, search];
  const page = async (before: string | undefined, signal?: AbortSignal): Promise<Page> => {
    if (searching) return { ...(await api.search(search, view.account, signal)), next: null };
    const kind = view.kind === "folder" ? "inbox" : view.kind;
    return { problems: [], ...(await api.conversations({ view: kind as "inbox", account: view.account, folder: view.folder, filter: tab, before }, signal)) };
  };
  const list = useInfiniteQuery({
    queryKey: listKey,
    enabled: accountsQ.isSuccess && checked && view.kind !== "scheduled",
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last: Page) => last.next ?? undefined,
    queryFn: ({ pageParam, signal }) => page(pageParam, signal),
    // the poll below refreshes the first page only; focus and reconnect never repeat a search or every loaded page
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    retry: false,
  });
  const [pollError, setPollError] = useState(false);
  const keyText = JSON.stringify(listKey);
  useEffect(() => setPollError(false), [keyText]);
  // shortcut: only the first page is polled; a shifted cursor (new mail) falls back to refetching every loaded page
  const acted = useRef(0);  // counts the actions, so a poll that raced one drops its answer
  const pollFirst = async () => {
    if (searching || view.kind === "scheduled" || !accountsQ.isSuccess || client.isFetching({ queryKey: listKey, exact: true }) > 0) return;
    const old = client.getQueryData<ListData>(listKey);
    if (!old) { await list.refetch(); return; }
    const started = acted.current;
    try {
      const fresh = await page(undefined);
      if (acted.current !== started) return;  // an action ran meanwhile: this answer may predate it
      setPollError(false);
      if (old.pages.length > 1 && old.pages[0].next !== fresh.next) await client.invalidateQueries({ queryKey: listKey, exact: true, refetchType: "active" });
      else client.setQueryData<ListData>(listKey, (cur) => cur && { ...cur, pages: [fresh, ...cur.pages.slice(1)] });
      // new or gone mail moves the folder counts too, so they follow the list instead of a fast poll of their own
      if (fresh.conversations.map(keyOf).join() !== old.pages[0].conversations.map(keyOf).join()) void refreshAccounts();
    } catch { setPollError(true); }
  };
  const poll = useRef(pollFirst);
  poll.current = pollFirst;
  // the server says when a folder or Flagged is still being read: polled fast until it is done
  const syncing = !searching && !!list.data?.pages[0]?.syncing;
  const delay = !syncing ? 15000 : list.data?.pages[0]?.conversations.length ? 3000 : 1000; // a first open polls fast
  const polling = accountsQ.isSuccess && view.kind !== "scheduled" && !searching;
  useEffect(() => {
    if (!polling) return;
    const id = window.setInterval(() => { void poll.current(); }, delay);
    return () => window.clearInterval(id);
  }, [polling, delay, keyText]);
  const scheduled = useQuery({ queryKey: ["email", "scheduled"], queryFn: () => api.scheduled(), enabled: view.kind === "scheduled", refetchInterval: 10000, retry: false });
  const marked = (c: Conversation): Conversation => (marks[keyOf(c)] ? { ...c, ...marks[keyOf(c)] } : c);
  const folderRole = view.kind === "folder" ? accounts.find((a) => a.id === view.account)?.folders.find((f) => f.folder_id === view.folder)?.role : undefined;
  // a mail on its way out tops its Sent folder until the server has the copy
  const leaving: Conversation[] = folderRole === "sent" && !searching ? outgoing.filter((m) => m.account_id === view.account).map((m) => ({
    account_id: m.account_id, thread_id: `sending:${m.id}`, message_ids: [], from_name: "", from_addr: "", to_name: m.to || "no one", subject: m.subject,
    sent_at: m.at, count: 1, unread: false, flagged: false, has_attachment: false, invite: false, labels: [], back_from_snooze: false, back_at: null, sending: true,
  })) : [];
  const seen = new Set<string>();  // a page boundary can repeat a conversation after a first-page refresh
  const fromServer = (list.data?.pages.flatMap((p) => p.conversations) ?? []).filter((c) => !hidden.includes(keyOf(c)) && !seen.has(keyOf(c)) && !!seen.add(keyOf(c))).map(marked);
  // moved here a moment ago and not yet listed by the server: shown at once, read only until the server has it
  const here = (a: Arrival) => view.kind === "folder" ? view.account === a.c.account_id && view.folder === a.folder
    : view.kind === "inbox" && (!view.account || view.account === a.c.account_id) && accounts.find((x) => x.id === a.c.account_id)?.folders.find((f) => f.folder_id === a.folder)?.role === "inbox";
  const landed = searching ? [] : arrived.filter((a) => here(a) && !seen.has(keyOf(a.c)) && Date.now() - a.at < ARRIVE_MS).map((a) => marked(a.c))
    .filter((c) => tab === "all" || (tab === "unread" ? c.unread : c.flagged));
  const rows = [...leaving, ...landed, ...(searching && tab !== "all" ? fromServer.filter((c) => (tab === "unread" ? c.unread : c.flagged)) : fromServer)];
  const failedSearch = list.data?.pages.flatMap((p) => p.problems ?? []) ?? [];

  // only what is on screen is fetched again, and the open list only for its first page
  const patchLists = (fn: (c: Conversation) => Conversation | null) =>
    client.setQueriesData<ListData>({ queryKey: ["email", "list"] }, (old) => old && { ...old, pages: old.pages.map((p) => ({ ...p, conversations: p.conversations.flatMap((c) => fn(c) ?? []) })) });
  const refreshAccounts = () => client.invalidateQueries({ queryKey: ["email", "accounts"], exact: true, refetchType: "active" });
  const refreshLists = () => { void client.invalidateQueries({ queryKey: ["email", "list"], refetchType: "none" }); return poll.current(); };
  const refreshAll = () => Promise.all([refreshAccounts(), refreshLists(), client.invalidateQueries({ queryKey: ["email", "thread"], refetchType: "active" }), client.invalidateQueries({ queryKey: ["email", "scheduled"], exact: true, refetchType: "active" })]);
  const say = (text: string, bad = false) => setToast({ text, bad });
  // a search stays when the folder changes: it runs in the new one, with its own searching state
  const change = (v: View) => { setDrawer(false); setView(v); setSelected(null); setWant(null); setTab("all"); };
  goSearch.current = () => {
    if (view.kind !== "scheduled") { box.current?.focus(); return; }
    change({ kind: "inbox" }); window.setTimeout(() => box.current?.focus(), 50);  // Scheduled has no search box
  };

  // a read or flag change shows at once; settle(ok) hands the field back to the list once the server has it, or undoes it
  const mark = (c: Conversation, field: "unread" | "flagged", value: boolean) => {
    const key = keyOf(c), id = `${key}|${field}`, n = (markSeq.current[id] ?? 0) + 1;
    markSeq.current[id] = n;
    setMarks((m) => ({ ...m, [key]: { ...m[key], [field]: value } }));
    return async (ok: boolean) => {
      if (ok) { patchLists((x) => (keyOf(x) === key ? { ...x, [field]: value } : x)); void refreshAccounts(); void refreshLists(); }
      if (markSeq.current[id] !== n) return;  // a later click owns this field now
      setMarks((m) => {
        const { [key]: one, ...others } = m;
        const rest = { ...one }; delete rest[field];
        return Object.keys(rest).length ? { ...others, [key]: rest } : others;
      });
      if (!ok) void refreshLists();
    };
  };
  // opening an unread conversation shows it read at once; the reader says when the server has it
  const select = (c: Conversation) => {
    if (selected && keyOf(selected) === keyOf(c)) { if (c.unread) void act(c, "read", ""); return; }  // the open one: no new fetch marks it
    // the row of the one left behind stays read until the server's own answer to its mark-read comes (readDone)
    if (c.unread && !reading.current.has(keyOf(c))) reading.current.set(keyOf(c), mark(c, "unread", false));
    opened.current.set(keyOf(c), c);
    setWant(null);
    setSelected(c);
  };
  // the list does not hold the mail the address names: the server's copy of that one conversation opens it, or the address stays and says so
  const tried = useRef(new Set<string>());
  const openByAddress = async (key: string) => {
    if (tried.current.has(key)) return;
    tried.current.add(key);
    const at = key.indexOf("|"), account = key.slice(0, at), thread = key.slice(at + 1);
    try {
      const t = await api.thread(account, thread);
      const last = t.messages.at(-1);
      if (!last) throw new Error("empty");
      select({ account_id: account, thread_id: thread, message_ids: t.messages.map((m) => m.message_id), from_name: last.from_name, from_addr: last.from_addr, subject: t.subject, sent_at: last.sent_at ?? new Date().toISOString(), count: t.messages.length, unread: false, flagged: false, has_attachment: t.messages.some((m) => m.attachments.length > 0), invite: false, labels: [], back_from_snooze: false, back_at: null });
    } catch { say("That mail is not in your mailboxes, or it is gone. Its address is kept."); }
  };
  useEffect(() => {
    if (!want || (view.kind !== "scheduled" && !list.data)) return;
    const found = rows.find((r) => keyOf(r) === want);
    if (found) select(found);
    else if (view.kind === "scheduled") setWant(null);
    else if (!list.data?.pages[0]?.syncing) void openByAddress(want);  // a syncing folder may not hold it yet
  }, [want, list.data]);  // eslint-disable-line react-hooks/exhaustive-deps
  // j and k open the next or the previous conversation of the list (not in Drafts, where a row opens the editor)
  step.current = (by) => {
    if (view.kind === "drafts" || view.kind === "scheduled") return;
    const at = selected ? rows.findIndex((r) => keyOf(r) === keyOf(selected)) : -1;
    const next = rows[at < 0 ? (by > 0 ? 0 : rows.length - 1) : at + by];
    if (!next || next.sending || next.moving) return;
    select(next);
    window.setTimeout(() => middle.current?.querySelector(`[data-row="${CSS.escape(keyOf(next))}"]`)?.scrollIntoView?.({ block: "nearest" }), 0);
  };
  const readDone = (c: Conversation, ok: boolean) => {
    const settle = reading.current.get(keyOf(c));
    if (settle) { reading.current.delete(keyOf(c)); void settle(ok); }
  };
  // a pass that changed anything moves an account's time: the list follows without waiting for its own poll
  const passes = accounts.map((a) => a.status.updated_at ?? "").join();
  const lastPasses = useRef<string | null>(null);
  useEffect(() => {
    if (lastPasses.current !== null && lastPasses.current !== passes && !searching) void refreshLists();
    lastPasses.current = passes;
  }, [passes, client, searching]);  // eslint-disable-line react-hooks/exhaustive-deps

  const flush = async () => {
    const p = pending.current; if (!p) return;
    pending.current = null; window.clearTimeout(p.timer); await p.run();
  };
  useEffect(() => () => { void flush(); }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  // the list gets the focus back after a row went away (or on Back), on the given row when it is there
  const focusRow = (key?: string) => window.setTimeout(() => {
    const all = [...(middle.current?.querySelectorAll<HTMLElement>("button[data-row]") ?? [])];
    (all.find((b) => b.dataset.row === key) ?? all.find((b) => b.tabIndex === 0) ?? all[0])?.focus();
  }, 30);
  const act = async (c: Conversation, action: MailAction, done: string, folder?: string): Promise<void> => {
    const field = FIELD[action];
    acted.current++;
    if (field) {
      const settle = mark(c, ...field);
      if (done) say(done);
      try { await queue(() => api.act(c.account_id, c.message_ids, action, folder)); }
      catch (e) { say(words(e), true); return settle(false); }
      return settle(true);
    }
    void flush();  // the earlier undo window ends now, but this one never waits for its server answer
    const key = keyOf(c);
    const unhide = () => setHidden((h) => h.filter((k) => k !== key));
    // out of every cached list at once, so a view opened next never shows it while its refetch is on the way
    const gone = () => { patchLists((x) => (keyOf(x) === key ? null : x)); void refreshAccounts(); void refreshLists(); };
    const role = action === "archive" ? "archive" : "trash";
    const target = action === "move" ? folder : accounts.find((a) => a.id === c.account_id)?.folders.find((f) => f.role === role)?.folder_id;
    // a Trash with no folder asks first (below); every other move waits for Undo
    if (action === "archive" || action === "move" || (action === "trash" && target)) {
      const land = () => setArrived((a) => a.filter((x) => keyOf(x.c) !== key));
      const run = async () => {
        try { await queue(() => api.act(c.account_id, c.message_ids, action, folder)); setArrived((a) => a.map((x) => (keyOf(x.c) === key ? { ...x, c: { ...x.c, moving: false } } : x))); gone(); }
        catch (e) { land(); say(words(e), true); }
        unhide();
      };
      if (target) setArrived((a) => [...a.filter((x) => keyOf(x.c) !== key && Date.now() - x.at < ARRIVE_MS), { c: { ...c, moving: true }, folder: target, at: Date.now() }]);
      opened.current.delete(key); setHidden((h) => [...h, key]); setSelected(null); focusRow();
      pending.current = { key, run, timer: 0, c, action, folder };
      setToast({ text: done, undo: () => {
        const p = pending.current; if (!p) return;
        pending.current = null; window.clearTimeout(p.timer);
        land(); setHidden((h) => h.filter((k) => k !== key)); setToast(null); focusRow(key);
      } });
      return;
    }
    // Delete for good (and a Trash with no folder): gone at once, back with a notice if the server says no
    setArrived((a) => a.filter((x) => keyOf(x.c) !== key));
    opened.current.delete(key); setHidden((h) => [...h, key]); setSelected(null); focusRow(); say(done);
    try {
      await queue(() => api.act(c.account_id, c.message_ids, action, folder));
      gone();
    } catch (e) {
      unhide();
      if (e instanceof EmailError && e.code === "no_trash_folder") { setNoTrash(c); return; }
      say(words(e), true); setSelected((cur) => cur ?? c);
      return;
    }
    unhide();
  };
  const unsnooze = async (c: Conversation) => {
    const done = await Promise.allSettled((c.wake_jobs ?? []).map((j) => api.unsnooze(j)));
    const bad = done.find((r): r is PromiseRejectedResult => r.status === "rejected");
    if (bad) { say(words(bad.reason), true); void refreshAll(); return; }
    opened.current.delete(keyOf(c)); patchLists((x) => (keyOf(x) === keyOf(c) ? null : x)); setSelected(null); say("Back in your inbox"); void refreshAll();
  };
  const open = (mode: ReplyMode, message: MailMessage, subject: string, c: Conversation) => {
    const own = accounts.find((a) => a.id === c.account_id)?.address.toLowerCase();
    // the last message may be the user's own (Sent folder): then the answer goes to who it was sent to
    const mine = message.from_addr.toLowerCase() === own;
    const others = mine ? message.cc.filter((a) => a.toLowerCase() !== own) : [...message.to, ...message.cc].filter((a) => a.toLowerCase() !== own && a.toLowerCase() !== message.from_addr.toLowerCase());
    setCompose({
      // shortcut: Reply goes to the From address, not Reply-To; return reply_to from read_message and use it here.
      account_id: c.account_id, mode, reply_to: message.message_id, replyName: mine ? message.to[0] ?? message.from_addr : message.from_name || message.from_addr, thread_id: mode === "forward" ? undefined : c.thread_id,
      to: mode === "forward" ? "" : mine ? message.to.join(", ") : message.from_addr, cc: mode === "reply_all" ? others.join(", ") : "",
      sentTo: mode === "forward" || mine ? undefined : [...message.to, ...message.cc],
      subject: prefix(mode === "forward" ? "Fwd:" : "Re:", subject),
      forwarded: mode === "forward" ? message.attachments.map((f) => f.filename) : undefined,
      quote: { who: mine ? message.to[0] ?? message.from_addr : message.from_name || message.from_addr, at: message.sent_at, text: message.text ?? "" },
    });
  };
  const openDraft = async (c: Pick<Conversation, "account_id" | "thread_id" | "message_ids" | "subject">, take?: () => Promise<string | undefined>, extra?: Partial<ComposeInit>) => {
    try {
      const [{ messages, subject }, signature] = await Promise.all([api.thread(c.account_id, c.thread_id, { ids: c.message_ids }), api.signature(c.account_id)]);
      const m = messages.at(-1)!;
      // the saved text ends with a line break after the signature: compare both without it, so the signature is cut once
      let body = (m.text ?? "").trimEnd();
      const sig = signature.text.trimEnd();
      // saved mail is: text, a "-- " line, the signature, then the quote (reply or forward) if any
      const q = body.search(/^(On .* wrote:|-{5,} Forwarded message -{5,})$/m);
      const head = "\n" + (q >= 0 ? body.slice(0, q) : body);
      const cut = head.lastIndexOf("\n-- \n");
      if (cut >= 0 && (!sig || head.slice(cut + 5).trim() === sig)) body = head.slice(1, cut).trimEnd() + (q >= 0 ? "\n\n" + body.slice(q) : "");
      else if (sig && body.endsWith(sig)) body = body.slice(0, -sig.length).replace(/\n-- \n$/, "");  // signature after a quote: its line goes too
      body = body.trimEnd();
      const note = await take?.();  // read first: a mail that cannot be opened stays scheduled
      setCompose({ note, account_id: c.account_id, mode: "new", draft_id: m.message_id, from: m.from_addr || undefined, to: m.to.join(", "), cc: m.cc.join(", "), bcc: m.bcc.join(", "), subject: subject || c.subject, body, kept: m.attachments.map((a) => a.filename), ...extra });
    } catch (e) { say(words(e), true); }
  };
  const newMail = () => {
    const first = accounts.find((a) => !isExpired(a) && !notGranted(a) && !a.missing.includes("mail.send"));
    if (first) setCompose({ account_id: first.id, mode: "new" });
    else say("Sign in again in Settings to let Email send from an account.", true);
  };

  // the open conversation follows the list, so its Flag and unread state never go stale
  const current = selected ? rows.find((r) => keyOf(r) === keyOf(selected)) ?? selected : null;
  const selectedAccount = selected ? accounts.find((a) => a.id === selected.account_id) : undefined;
  const working = accounts.filter((a) => !isExpired(a) && !notGranted(a));
  // an account before its first pass ends is "fetching" only while the list is empty: cached rows show at once
  const fetching = working.filter((a) => !a.status.updated_at && !a.status.problem);
  const loading = fetching.length > 0 && rows.length === 0 && fetching.some((a) => a.status.phase !== "done");

  const listTitle = view.kind === "folder" ? accounts.find((a) => a.id === view.account)?.folders.find((f) => f.folder_id === view.folder)?.name ?? "Folder" : view.kind === "inbox" ? (view.account ? "Inbox" : "All inboxes") : view.kind === "drafts" ? "Drafts" : view.kind === "flagged" ? "Flagged" : view.kind === "snoozed" ? "Snoozed" : "Scheduled";
  // the count belongs to the view: a folder's own unread, nothing for Flagged, Snoozed, Drafts and Scheduled
  const unreadTotal = view.kind === "folder" ? accounts.find((a) => a.id === view.account)?.folders.find((f) => f.folder_id === view.folder)?.unread ?? 0
    : view.kind !== "inbox" ? 0
    : accounts.filter((a) => !view.account || a.id === view.account).reduce((n, a) => n + (a.folders.find((f) => f.role === "inbox")?.unread ?? 0), 0);

  // a refresh that failed while an older copy is on screen: say so, with the time of that copy
  const stale = [
    accountsQ.isError && accountsQ.data ? accountsQ.dataUpdatedAt : 0,
    ((list.isRefetchError && !list.isFetchNextPageError) || pollError) && list.data && view.kind !== "scheduled" ? list.dataUpdatedAt : 0,
  ].filter(Boolean);
  const since = stale.length ? Math.min(...stale) : 0;
  
  const [jobsBusy, setJobsBusy] = useState<number[]>([]);
  // the toast says what the server did, not what was asked: a mail may have gone out already
  const settleJob = async (id: number, run: () => Promise<{ result: string } | undefined>, text: Record<string, string>) => {
    setJobsBusy((w) => [...w, id]);
    try { const out = await run(); say(text[out?.result ?? ""] ?? "Done"); }
    catch (e) { say(words(e), true); }
    setJobsBusy((w) => w.filter((x) => x !== id));
    void refreshAll();
  };

  const editJob = async (j: ScheduledJob) => {
    setJobsBusy((w) => [...w, j.id]);
    setEditing(true);
    await openDraft({ account_id: j.account_id, thread_id: j.draft_id, message_ids: [j.draft_id], subject: j.subject ?? "" }, async () => {
      if (composeRef.current) throw new EmailError(409, "busy", "Close the writing box first, then press Edit again");
      const { result } = await api.unschedule(j.id);
      if (result !== "unscheduled") throw new EmailError(409, "gone", "Already sent or being sent");
      return `Taken off the schedule (it was due ${dueText(j)}). Use Send later to schedule it again. Closing it saves it to Drafts, unscheduled.`;
    }, { wasScheduled: true });
    setEditing(false);
    setJobsBusy((w) => w.filter((x) => x !== j.id));
    void refreshAll();
  };

  const empty = () => {
    if (accountsQ.isSuccess && accounts.length === 0) return (
      <div className={s.empty}><h2>No mail accounts yet</h2>
        {needs
          ? <p>No mail account is shared with you yet. Ask an Email administrator to connect one or share one with you.</p>
          : <><p>Connect an account in Settings to read your mail here.</p>
            <button type="button" className={s.primary} onClick={() => onOpenSettings("mail-accounts")}>Connect an account</button></>}</div>
    );
    if (loading) return (
      <div className={s.empty} role="status"><h2>Fetching mail from {fetching.length} {fetching.length === 1 ? "account" : "accounts"}</h2>
        <ul className={s.plain_list}>{fetching.map((a) => <li key={a.id}>{a.address}: {a.status.phase === "done" ? "done" : a.status.phase}</li>)}</ul></div>
    );
    if (accountsQ.isError) return <p className={s.error} role="alert">{accountsQ.error.message}</p>;
    if (list.isError) return <p className={s.error} role="alert">{list.error.message}</p>;
    if (list.isPending) return searching
      ? <p className={`${s.empty} ${s.searchingNote}`} role="status"><i className={s.spinner} aria-hidden="true" />Searching your folders…</p>
      : <p className={s.empty} role="status">Loading…</p>;
    if (view.kind === "snoozed" && !searching) return (
      <div className={s.empty}><h2>Nothing is snoozed</h2><p>Snooze a conversation and it waits here until it comes back to the top of your inbox.</p></div>
    );
    const name = view.kind === "folder" ? accounts.find((a) => a.id === view.account)?.folders.find((f) => f.folder_id === view.folder)?.name ?? "this folder" : view.kind === "inbox" ? "your inbox" : view.kind === "drafts" ? "Drafts" : view.kind === "flagged" ? "Flagged" : view.kind;
    if (syncing) return <div className={s.empty} role="status"><p>Syncing {name}…</p></div>;
    if (searching && failedSearch.length) return <div className={s.empty}><p>Nothing found in the mailboxes that could be searched.</p></div>;
    return <div className={s.empty}><p>{searching ? "No conversation matches." : `No mail in ${name}`}</p></div>;
  };

  return (
    <div className={s.app} data-testid="email-app" data-pane={selected ? "message" : "list"} data-drawer={drawer || undefined} style={{ "--list": `${listWidth}px` } as CSSProperties}>
      <FolderPane accounts={accounts} view={view} dragging={dragging} needs={needs}
        onDrop={(c, f) => { setDragging(null); if (!(view.kind === "folder" && view.account === c.account_id && view.folder === f.folder_id) && !(f.role === "inbox" && view.kind === "inbox")) void act(c, "move", `Moved to ${f.name}`, f.folder_id); }}
        onFolderChanged={(account, oldId, newId, message) => { if (message) say(message); if (oldId && view.kind === "folder" && view.account === account && view.folder === oldId) change(newId ? { ...view, folder: newId } : { kind: "inbox", account: view.account }); void refreshAccounts(); }} templates={templatesQ.isError ? undefined : templatesQ.data?.templates.length ?? 0}
        onView={change} onCompose={newMail} onTemplates={() => onOpenAppSettings?.()} onSettings={() => onOpenSettings("mail-accounts")} />
      {drawer && <button type="button" className={s.drawerScrim} aria-label="Close folders" tabIndex={-1} onClick={closeDrawer} />}
      <section ref={middle} className={s.middle} aria-label="Mail">
        <AccountAlerts accounts={accounts} now={now} onTry={(id) => { void api.refresh(id).then(() => refreshAll(), (e) => say(words(e), true)); }} onSettings={() => onOpenSettings("mail-accounts")} />
        {since > 0 && <p className={s.error} role="alert">Mail could not be refreshed since {clock(new Date(since))}. This is the last copy.</p>}
        {view.kind === "scheduled" ? (
          <div className={s.scheduled}>
            <button type="button" ref={drawerBtn} className={`${s.ghost} ${s.drawerBtn}`} aria-expanded={drawer} onClick={() => setDrawer(!drawer)}>Folders</button>
            <h2 className={s.heading}>Scheduled</h2>
            {scheduled.isError && <p className={s.error} role="alert">{scheduled.error.message}</p>}
            {scheduled.data && <ScheduledList jobs={scheduled.data.jobs} accounts={accounts} busy={jobsBusy} editing={editing} needs={needs} onRead={setPeek} onWrite={newMail}
              onSendNow={(j) => void settleJob(j.id, () => api.sendNow(j.id), { sent: "Sent", gone: "Already sent or being sent", running: "Already sent or being sent" })}
              onChange={setChanging} onEdit={(j) => void editJob(j)} onDiscard={setDiscarding} />}
          </div>
        ) : (
          <>
            <div className={s.listTitle}>
              <button type="button" ref={drawerBtn} className={`${s.ghost} ${s.drawerBtn}`} aria-expanded={drawer} onClick={() => setDrawer(!drawer)}>Folders</button>
              <h2>{listTitle}</h2>{unreadTotal > 0 && <small>{unreadTotal} unread</small>}
              {syncing && rows.length > 0 && <small className={s.refreshing} role="status">Refreshing</small>}
            </div>
            {has && <div className={s.bar}>
              <div role="group" aria-label="Filter" className={s.tabs}>
                {(["all", "unread", "flagged"] as const).filter((t) => view.kind !== "flagged" || t === "all").map((t) => {
                  const n = t === "unread" ? unreadTotal : 0;
                  return <button key={t} type="button" aria-pressed={tab === t} onClick={() => setTab(t)}>{t === "all" ? "All" : t === "unread" ? `Unread${n ? ` ${n}` : ""}` : "Flagged"}</button>;
                })}
              </div>
              <form role="search" className={searchFocus ? `${s.search} ${s.searchWide}` : s.search} onSubmit={(e) => { e.preventDefault(); setSearch(typed.trim()); setSelected(null); }}>
                <input ref={box} onFocus={() => setSearchFocus(true)} onBlur={() => setSearchFocus(false)} type="search" aria-label="Search mail" placeholder="Search mail" value={typed} onChange={(e) => { setTyped(e.target.value); if (!e.target.value) setSearch(""); }} />
                <kbd>/</kbd>
              </form>
            </div>}
            {searching && (
              <div className={s.chips}>
                {chips(search).map((c) => (
                  <span key={c.raw} className={s.chip}>{c.label}
                    <button type="button" className={s.chipX} aria-label={`Remove ${c.label}`} onClick={() => { const q = search.replace(c.raw, " ").replace(/\s+/g, " ").trim(); setTyped(q); setSearch(q); }}>×</button>
                  </span>
                ))}
                <span className={s.chip}>Account: {view.account ? accounts.find((a) => a.id === view.account)?.address : "all"}</span>
                {rows.length > 0 && <span className={s.dim} role="status">{rows.length} {rows.length === 1 ? "conversation matches" : "conversations match"}</span>}
              </div>
            )}
            {searchFocus && !searching && typed === "" && <p className={s.hint}>Try from:, to:, subject:, has:attachment</p>}
            {failedSearch.map((p) => (
              <p key={p.account_id} className={s.error} role="alert">
                {searching ? `${accounts.find((a) => a.id === p.account_id)?.address ?? "A mailbox"} could not be searched. ` : ""}{p.message}{" "}
                <button type="button" className={s.link} onClick={() => void list.refetch()}>Try again</button>
              </p>
            ))}
            {rows.length === 0 ? empty() : (
              <ConversationList accounts={accounts} snoozed={view.kind === "snoozed" && !searching} toColumn={view.kind === "drafts" || folderRole === "sent"} rows={rows} now={now} selected={selected ? keyOf(selected) : null}
                mixed={!view.account && accounts.length > 1} onDrag={view.kind === "drafts" || needs ? undefined : setDragging}
                onSelect={(c) => (view.kind === "drafts" ? void openDraft(c) : select(c))}
                onMore={list.hasNextPage ? () => void list.fetchNextPage() : undefined} moreLoading={list.isFetchingNextPage} moreError={list.isFetchNextPageError ? words(list.error) : null} />
            )}
          </>
        )}
      </section>
      {has ? <ListResizer list={middle} width={listWidth} onWidth={setListWidth} /> : <span />}
      <section className={s.right} aria-label="Reading pane">
        {current && selectedAccount ? (
          <ReadingPane key={keyOf(current)} accounts={accounts} conversation={current} account={selectedAccount} inTrash={folderRole === "trash"} inFolder={view.kind === "folder" ? view.folder : view.kind === "inbox" ? selectedAccount.folders.find((f) => f.role === "inbox")?.folder_id : undefined} onBack={() => { const k = keyOf(current); setSelected(null); focusRow(k); }}
            onAct={(a, d, f) => void act(current, a, d, f)} onSnooze={() => setSnoozing(current)} onUnsnooze={() => void unsnooze(current)} onError={(t) => say(t, true)}
            onOpened={(ok) => readDone(current, ok)} markRead={() => queue(() => api.markRead(current.account_id, current.thread_id))} sending={outgoing.filter((m) => m.account_id === current.account_id && m.thread_id === current.thread_id)}
            onReply={(mode, m, subject) => open(mode, m, subject, current)} />
        ) : <p className={`${s.empty} ${s.emptyPane}`}>{has ? "Select a conversation to read it here." : "Your mail shows here once an account is connected."}</p>}
      </section>
      {accounts.length > 0 && <button type="button" className={`${s.primary} ${s.fab}`} disabled={editing} onClick={newMail}>Write</button>}
      {toast && <div className={s.toast} role={toast.bad ? "alert" : "status"} onMouseEnter={() => setHold(true)} onMouseLeave={() => setHold(false)} onFocus={() => setHold(true)} onBlur={() => setHold(false)}>{toast.text}{toast.undo && <> <button type="button" className={s.link} onClick={toast.undo}>Undo</button></>}{toast.action && <> <button type="button" className={s.link} onClick={toast.action.run}>{toast.action.label}</button></>}</div>}
      {peek && <ScheduledMail job={peek} due={dueText(peek)} onClose={() => setPeek(null)} />}
      {compose && <Compose init={compose} accounts={accounts} templates={templatesQ.data?.templates ?? []} limit={accountsQ.data?.attachment_limit} onManage={() => onOpenAppSettings?.()}
        onClose={() => { setCompose(null); void refreshAll(); }}
        onDone={(t, then) => {
          setCompose(null); void refreshAll();
          if (then?.again && then.account) {
            const id = then.again, account_id = then.account;
            setToast({ text: t, action: { label: "Schedule again", run: () => { setToast(null); void openDraft({ account_id, thread_id: id, message_ids: [id], subject: "" }, undefined, { askWhen: true, wasScheduled: true }); } } });
          } else if (then?.scheduled) setToast({ text: t, action: { label: "Open Scheduled", run: () => { setToast(null); change({ kind: "scheduled" }); } } });
          else say(t);
        }}
        onSaved={() => { void refreshAccounts(); if (viewRef.current.kind === "drafts") void refreshLists(); }}
        onSending={(work, mail) => {
          const id = ++outSeq.current;
          setCompose(null); setToast({ text: "Sending…", stay: true }); void refreshAll();
          setOutgoing((o) => [...o, { ...mail, id, at: new Date().toISOString() }]);
          // the mail stays shown until the list and the conversation have the server's copy, so it never blinks out
          work.then(async (t) => { say(t); await refreshAll(); if (isSearching.current) void client.invalidateQueries({ queryKey: ["email", "list"], refetchType: "active" }); }, (e: Error & { reopen?: ComposeInit }) => {
            say(e.message, true); void refreshAll();
            // shortcut: a box opened since then keeps its place and this text stays only in Drafts if it was saved, rare enough for now
            if (e.reopen) setCompose((cur) => cur ?? { ...e.reopen!, error: e.message });
          })
            .finally(() => setOutgoing((o) => o.filter((m) => m.id !== id)));
        }} />}
      {snoozing && <WhenPicker kind="snooze" onCancel={() => setSnoozing(null)} onPick={async (at) => {
        let out: { jobs: number[] };
        try { out = await api.snooze(snoozing.account_id, snoozing.message_ids, at, localZone()); }
        catch (e) { throw new Error(words(e)); }
        opened.current.delete(keyOf(snoozing)); setSnoozing(null); setSelected(null); void refreshAll();
        if (out.jobs.length === 0) { say("Nothing to snooze", true); return; }
        setToast({ text: `Snoozed until ${whenText(at)}`, undo: () => {
          setToast(null);
          Promise.allSettled(out.jobs.map((j) => api.unsnooze(j))).then((all) => {
            const bad = all.find((r): r is PromiseRejectedResult => r.status === "rejected");
            if (bad) say(words(bad.reason), true);
            void refreshAll();
          });
        } });
      }} />}
      {changing && <WhenPicker kind="later" move initial={new Date(changing.due_at)} address={accounts.find((a) => a.id === changing.account_id)?.address} onCancel={() => setChanging(null)} onPick={async (at) => {
        let out: { result: string };
        try { out = await api.changeTime(changing.id, at, localZone()); }
        catch (e) { throw new Error(words(e)); }
        setChanging(null); void refreshAll();
        if (out.result === "changed") say(`Moved to ${whenText(at)}. It is sent once, at that time.`);
        else say(out.result === "running" ? "This mail already went out or is going out now, so its time was not changed. Check Sent before sending it again." : "That mail is gone: it was sent or discarded. Check Sent.", true);
      }} />}
      {discarding && <Confirm title="Discard this scheduled mail?" text={`“${discarding.subject || "(no subject)"}” will not be sent. This cannot be undone.`} action="Discard mail"
        onNo={() => setDiscarding(null)} onYes={() => { const j = discarding; setDiscarding(null); void settleJob(j.id, () => api.discard(j.id), { discarded: "Discarded", gone: "That mail is gone", running: "Already sent or being sent" }); }} />}
      {noTrash && <Confirm title="Delete for good?" text="This account has no Trash folder, so the conversation would be deleted permanently. This cannot be undone." action="Delete for good"
        onNo={() => setNoTrash(null)} onYes={() => { const c = noTrash; setNoTrash(null); void act(c, "delete", "Deleted for good"); }} />}
    </div>
  );
}
