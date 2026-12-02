import { useEffect, useRef, useState } from "react";
import { useInfiniteQuery, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, EmailError, type Conversation, type MailAction, type MailMessage, type ScheduledJob } from "./api";
import { AccountAlerts, isExpired, notGranted } from "./AccountAlerts";
import { Compose, type ComposeInit } from "./Compose";
import { ConversationList, keyOf } from "./ConversationList";
import { EmailSettings } from "./EmailSettings";
import { FolderPane, type View } from "./FolderPane";
import { ReadingPane, type ReplyMode } from "./ReadingPane";
import { WhenPicker } from "./WhenPicker";
import { localZone, whenText } from "./when";
import { useNow } from "../hooks/useNow";
import s from "./EmailApp.module.css";

export interface EmailAppProps { onOpenSettings(section?: "mail-accounts" | "channels"): void }
type Toast = { text: string; bad?: boolean };
type Tab = "all" | "unread" | "flagged";

const initialView = (): View => {
  const part = window.location.hash.split("/")[2];
  return part === "scheduled" ? { kind: "scheduled" } : part === "snoozed" ? { kind: "snoozed" } : { kind: "inbox" };
};
const prefix = (p: string, subject: string) => `${p} ${subject.replace(/^((re|fwd?):\s*)+/i, "").trim()}`.trim();
const chips = (q: string) => [...q.matchAll(/\b(from|to|subject|has):("[^"]+"|\S+)/gi)].map((m) => `${m[1].toLowerCase()}: ${m[2].replace(/"/g, "")}`);
const problem = (e: unknown) => (e instanceof EmailError || e instanceof Error ? e.message : "That did not work. Try again.");

function dueText(job: ScheduledJob): string {
  try {
    return new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: job.tz }).format(new Date(job.due_at));
  } catch {
    return `${new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "UTC" }).format(new Date(job.due_at))} UTC`;
  }
}

export default function EmailApp({ onOpenSettings }: EmailAppProps) {
  const client = useQueryClient();
  const now = useNow(1000);
  const [view, setView] = useState<View>(initialView);
  const [tab, setTab] = useState<Tab>("all");
  const [typed, setTyped] = useState("");
  const [search, setSearch] = useState("");
  const [selected, setSelected] = useState<Conversation | null>(null);
  const [compose, setCompose] = useState<ComposeInit | null>(null);
  const [snoozing, setSnoozing] = useState<Conversation | null>(null);
  const [settings, setSettings] = useState(false);
  const [toast, setToast] = useState<Toast | null>(null);
  const box = useRef<HTMLInputElement>(null);

  useEffect(() => {
    const onHash = () => { if (window.location.hash.startsWith("#/email/")) setView(initialView()); };
    window.addEventListener("hashchange", onHash);
    return () => window.removeEventListener("hashchange", onHash);
  }, []);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key === "/" && !e.ctrlKey && !e.metaKey && !e.altKey && !/^(INPUT|TEXTAREA|SELECT)$/.test(t?.tagName ?? "") && !t?.isContentEditable && !document.querySelector('[aria-modal="true"]')) {
        e.preventDefault(); box.current?.focus();
      }
    };
    document.addEventListener("keydown", onKey);
    return () => document.removeEventListener("keydown", onKey);
  }, []);
  useEffect(() => {
    if (!toast) return;
    const id = window.setTimeout(() => setToast(null), 4000);
    return () => window.clearTimeout(id);
  }, [toast]);

  const accountsQ = useQuery({ queryKey: ["email", "accounts"], queryFn: () => api.accounts(), refetchInterval: 5000, retry: false });
  const templatesQ = useQuery({ queryKey: ["email", "templates"], queryFn: () => api.templates(), retry: false });
  const accounts = accountsQ.data?.accounts ?? [];
  const searching = search.trim() !== "" && view.kind !== "scheduled";
  const listKey = ["email", "list", view, tab, search];
  const list = useInfiniteQuery({
    queryKey: listKey,
    enabled: accountsQ.isSuccess && view.kind !== "scheduled",
    initialPageParam: undefined as string | undefined,
    getNextPageParam: (last: { next: string | null }) => last.next ?? undefined,
    queryFn: async ({ pageParam }) => {
      if (searching) return { ...(await api.search(search, view.account)), next: null };
      if (view.kind === "flagged") return { ...(await api.flagged(view.account)), next: null };
      const kind = view.kind === "folder" ? "inbox" : view.kind;
      return { problems: [], ...(await api.conversations({ view: kind as "inbox", account: view.account, folder: view.folder, filter: tab, before: pageParam })) };
    },
    refetchInterval: 15000,
    retry: false,
  });
  const scheduled = useQuery({ queryKey: ["email", "scheduled"], queryFn: () => api.scheduled(), enabled: view.kind === "scheduled", retry: false });
  const rows = list.data?.pages.flatMap((p) => p.conversations) ?? [];
  const failedSearch = list.data?.pages.flatMap((p) => p.problems ?? []) ?? [];

  const refreshAll = () => { void client.invalidateQueries({ queryKey: ["email"] }); };
  const say = (text: string, bad = false) => setToast({ text, bad });
  const change = (v: View) => { setView(v); setSelected(null); setSearch(""); setTyped(""); setTab("all"); };

  const act = async (c: Conversation, action: MailAction, done: string, folder?: string) => {
    try {
      await api.act(c.account_id, c.message_ids, action, folder);
      say(done);
      if (action !== "read" && action !== "unread" && action !== "flag" && action !== "unflag") setSelected(null);
      refreshAll();
    } catch (e) { say(problem(e), true); }
  };
  const open = (mode: ReplyMode, message: MailMessage, subject: string, c: Conversation) => {
    const own = accounts.find((a) => a.id === c.account_id)?.address.toLowerCase();
    const others = [...message.to, ...message.cc].filter((a) => a.toLowerCase() !== own && a.toLowerCase() !== message.from_addr.toLowerCase());
    setCompose({
      // shortcut: Reply goes to the From address, not Reply-To; return reply_to from read_message and use it here.
      account_id: c.account_id, mode, reply_to: message.message_id, replyName: message.from_name || message.from_addr,
      to: mode === "forward" ? "" : message.from_addr, cc: mode === "reply_all" ? others.join(", ") : "",
      subject: prefix(mode === "forward" ? "Fwd:" : "Re:", subject),
    });
  };
  // shortcut: a reopened draft is rebuilt without its attachments and thread headers; carry them over when drafts matter more.
  const openDraft = async (c: Conversation) => {
    try {
      const [{ messages, subject }, signature] = await Promise.all([api.thread(c.account_id, c.thread_id, { ids: c.message_ids }), api.signature(c.account_id)]);
      const m = messages.at(-1)!;
      let body = m.text ?? "";
      if (signature.text && body.endsWith(signature.text)) body = body.slice(0, -signature.text.length).trimEnd();
      setCompose({ account_id: c.account_id, mode: "new", draft_id: m.message_id, to: m.to.join(", "), cc: m.cc.join(", "), subject, body });
    } catch (e) { say(problem(e), true); }
  };
  const newMail = () => {
    const first = accounts.find((a) => !isExpired(a) && !notGranted(a) && !a.missing.includes("mail.send"));
    if (first) setCompose({ account_id: first.id, mode: "new" });
    else say("Sign in again in Settings to let Email send from an account.", true);
  };

  const selectedAccount = selected ? accounts.find((a) => a.id === selected.account_id) : undefined;
  const folderRole = view.kind === "folder" ? selectedAccount?.folders.find((f) => f.folder_id === view.folder)?.role : undefined;
  const working = accounts.filter((a) => !isExpired(a) && !notGranted(a));
  const loading = working.length > 0 && rows.length === 0 && working.some((a) => a.status.phase !== "done");

  const empty = () => {
    if (accountsQ.isSuccess && accounts.length === 0) return (
      <div className={s.empty}><h2>No mail accounts yet</h2><p>Connect an account in Settings to read your mail here.</p>
        <button type="button" className={s.primary} onClick={() => onOpenSettings("mail-accounts")}>Manage accounts in Settings</button></div>
    );
    if (loading) return (
      <div className={s.empty} role="status"><h2>Fetching mail from {working.length} {working.length === 1 ? "account" : "accounts"}</h2>
        <ul className={s.plain_list}>{working.map((a) => <li key={a.id}>{a.address}: {a.status.phase === "done" ? "done" : a.status.phase}</li>)}</ul></div>
    );
    if (accountsQ.isError) return <p className={s.error} role="alert">{accountsQ.error.message}</p>;
    if (list.isError) return <p className={s.error} role="alert">{list.error.message}</p>;
    if (list.isPending) return <p className={s.empty} role="status">Loading…</p>;
    if (view.kind === "snoozed" && !searching) return (
      <div className={s.empty}><h2>Nothing is snoozed</h2><p>Snooze a conversation and it waits here until it comes back to the top of your inbox.</p></div>
    );
    const name = view.kind === "folder" ? selectedAccount?.folders.find((f) => f.folder_id === view.folder)?.name ?? accounts.find((a) => a.id === view.account)?.folders.find((f) => f.folder_id === view.folder)?.name ?? "this folder" : view.kind === "inbox" ? "your inbox" : view.kind;
    return <div className={s.empty}><p>{searching ? "No conversation matches." : `No mail in ${name}`}</p></div>;
  };

  return (
    <div className={s.app} data-testid="email-app">
      <FolderPane accounts={accounts} view={view} now={now} templates={templatesQ.data?.templates.length ?? 0}
        onView={change} onCompose={newMail} onTemplates={() => setSettings(true)} onSettings={() => onOpenSettings("mail-accounts")} />
      <section className={s.middle} aria-label="Mail">
        <AccountAlerts accounts={accounts} now={now} onTry={(id) => { void api.refresh(id).then(refreshAll, (e) => say(problem(e), true)); }} onSettings={() => onOpenSettings("mail-accounts")} />
        {view.kind === "scheduled" ? (
          <div className={s.scheduled}>
            <h2 className={s.heading}>Scheduled</h2>
            {scheduled.isError && <p className={s.error} role="alert">{scheduled.error.message}</p>}
            {scheduled.data?.jobs.length === 0 && <div className={s.empty}><p>Nothing is scheduled.</p></div>}
            <ul className={s.plain_list}>
              {scheduled.data?.jobs.map((j) => (
                <li key={j.id} className={s.job}>
                  <div><strong>{j.subject || "(no subject)"}</strong><div className={s.dim}>{j.state === "missed" ? `Not sent: it was due at ${dueText(j)}` : `Due at ${dueText(j)}`}</div></div>
                  <button type="button" className={s.ghost} onClick={() => api.sendNow(j.id).then(() => { say("Sent"); refreshAll(); }, (e) => say(problem(e), true))}>Send now</button>
                  <button type="button" className={s.ghost} onClick={() => api.discard(j.id).then(() => { say("Discarded"); refreshAll(); }, (e) => say(problem(e), true))}>Discard</button>
                </li>
              ))}
            </ul>
          </div>
        ) : (
          <>
            <div className={s.bar}>
              <div role="tablist" aria-label="Filter" className={s.tabs}>
                {(["all", "unread", "flagged"] as const).map((t) => {
                  const n = t === "unread" ? accounts.reduce((c, a) => c + (a.folders.find((f) => f.role === "inbox")?.unread ?? 0), 0) : 0;
                  return <button key={t} role="tab" type="button" aria-selected={tab === t} onClick={() => setTab(t)}>{t === "all" ? "All" : t === "unread" ? `Unread${n ? ` ${n}` : ""}` : "Flagged"}</button>;
                })}
              </div>
              <form role="search" className={s.search} onSubmit={(e) => { e.preventDefault(); setSearch(typed.trim()); setSelected(null); }}>
                <input ref={box} type="search" aria-label="Search mail" placeholder="Search mail" value={typed} onChange={(e) => { setTyped(e.target.value); if (!e.target.value) setSearch(""); }} />
                <kbd>/</kbd>
              </form>
            </div>
            {searching && (
              <div className={s.chips}>
                {chips(search).map((c) => <span key={c} className={s.chip}>{c}</span>)}
                <span className={s.chip}>Account: {view.account ? accounts.find((a) => a.id === view.account)?.address : "all"}</span>
                <span className={s.dim} role="status">{rows.length} {rows.length === 1 ? "conversation matches" : "conversations match"}</span>
              </div>
            )}
            {!searching && typed === "" && <p className={s.hint}>Try from:, to:, subject:, has:attachment</p>}
            {failedSearch.map((p) => <p key={p.account_id} className={s.error} role="alert">{p.message}</p>)}
            {rows.length === 0 ? empty() : (
              <ConversationList rows={rows} now={now} selected={selected ? keyOf(selected) : null}
                onSelect={(c) => (view.kind === "drafts" ? void openDraft(c) : setSelected(c))}
                onMore={list.hasNextPage ? () => void list.fetchNextPage() : undefined} />
            )}
          </>
        )}
      </section>
      <section className={s.right} aria-label="Reading pane">
        {selected && selectedAccount ? (
          <ReadingPane key={keyOf(selected)} conversation={selected} account={selectedAccount} inTrash={folderRole === "trash"}
            onAct={(a, d, f) => void act(selected, a, d, f)} onSnooze={() => setSnoozing(selected)} onError={(t) => say(t, true)}
            onReply={(mode, m, subject) => open(mode, m, subject, selected)} />
        ) : <p className={s.empty}>Select a conversation to read it here.</p>}
      </section>
      {toast && <div className={s.toast} role={toast.bad ? "alert" : "status"}>{toast.text}</div>}
      {compose && <Compose init={compose} accounts={accounts} templates={templatesQ.data?.templates ?? []}
        onClose={() => { setCompose(null); refreshAll(); }} onDone={(t) => { setCompose(null); say(t); refreshAll(); }} />}
      {snoozing && <WhenPicker kind="snooze" onCancel={() => setSnoozing(null)} onPick={async (at) => {
        try { await api.snooze(snoozing.account_id, snoozing.message_ids, at, localZone()); }
        catch (e) { throw new Error(problem(e)); }
        setSnoozing(null); setSelected(null); say(`Snoozed until ${whenText(at)}`); refreshAll();
      }} />}
      {settings && <EmailSettings accounts={working} templates={templatesQ.data?.templates ?? []} onChanged={() => void client.invalidateQueries({ queryKey: ["email", "templates"] })} onClose={() => setSettings(false)} />}
    </div>
  );
}
