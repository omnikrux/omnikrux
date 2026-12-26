import { useCallback, useEffect, useRef, useState } from "react";
import { keepPreviousData, useQuery } from "@tanstack/react-query";
import { api, EmailError, type Claim, type Conversation, type MailAccount, type MailFolder, type MailAction, type MailMessage } from "./api";
import { accountColour } from "./FolderPane";
import type { Outgoing } from "./Compose";
import { Confirm } from "./Confirm";
import { InviteCard } from "./InviteCard";
import { MessageBody } from "./MessageBody";
import { whenText } from "./when";
import { useNeeds } from "../api/useNeeds";
import { useCan } from "../api/useCan";
import { TaskFromMail } from "./TaskFromMail";
import { plainKey } from "./keys";
import s from "./EmailApp.module.css";

/** The first words of a mail, for its folded line. */
const firstWords = (m: MailMessage) => (m.text ?? (m.html ?? "").replace(/<(style|script)[\s\S]*?<\/\1>/gi, " ").replace(/<[^>]*>/g, " ")).replace(/\s+/g, " ").trim().slice(0, 120);
/** Below this pane content width (the nine buttons need about 625 px) the toolbar keeps Reply, Archive and Delete and puts the rest under More. */
const NARROW_PX = 630;
export type ReplyMode = "reply" | "reply_all" | "forward";
const size = (n: number) => (n < 1024 ? `${n} B` : n < 1048576 ? `${Math.round(n / 1024)} KB` : `${(n / 1048576).toFixed(1)} MB`);

export function ReadingPane({ conversation, account, inTrash, inFolder, onBack, onAct, onSnooze, onUnsnooze, onReply, onError, onOpened, markRead, sending = [], accounts }: {
  accounts: MailAccount[]; conversation: Conversation; account: MailAccount; inTrash: boolean; inFolder?: string; onBack(): void;
  onAct(action: MailAction, done: string, folder?: string): void; onSnooze(): void; onUnsnooze(): void;
  onReply(mode: ReplyMode, message: MailMessage, subject: string): void; onError(text: string): void;
  onOpened?(ok: boolean): void; sending?: Outgoing[];
  markRead?(): Promise<unknown>;  // the mark-read call, queued with the other changes; the plain call when absent
}) {
  const [images, setImages] = useState<ReadonlySet<string>>(new Set());  // every message whose images were asked for
  const [asking, setAsking] = useState(false);
  const first = useRef(true); // only the first read marks the mail read, so "Mark unread" sticks
  const needs = useNeeds("email", "operator", "Email");
  const canTask = useCan("calendar", "operator");  // the entry is there only for someone who may make Calendar tasks
  const [tasking, setTasking] = useState(false);
  const [tasked, setTasked] = useState<string | null>(null);
  const [unfolded, setUnfolded] = useState<ReadonlySet<string>>(new Set());  // older read mail shows as one line until it is opened
  const readAtOpen = useRef<ReadonlySet<string> | null>(null);  // who was read when the conversation opened: later refetches (Show images) never fold a mail under the reader
  const [titleOpen, setTitleOpen] = useState(false);
  const [claimed, setClaimed] = useState<Claim | null | undefined>(undefined);  // what this person just did; the list's next answer replaces it
  const [taking, setTaking] = useState<Claim | null>(null);  // the question before taking over from somebody
  const [claiming, setClaiming] = useState(false);
  const listed = JSON.stringify(conversation.claim);
  useEffect(() => setClaimed(undefined), [listed]);
  const [more, setMore] = useState(false);  // a narrow pane: the less used buttons sit in a small menu under More
  const [moving, setMoving] = useState(false);  // the menu shows the folders for Move
  const [narrow, setNarrow] = useState(false);
  const pane = useRef<HTMLElement>(null);
  const wrap = useRef<HTMLDivElement>(null);
  const moreBtn = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (!more) return;
    wrap.current?.querySelector<HTMLElement>("[role=menuitem]")?.focus();
    const out = (e: PointerEvent) => { if (!wrap.current?.contains(e.target as Node)) { setMore(false); setMoving(false); } };
    document.addEventListener("pointerdown", out);
    return () => document.removeEventListener("pointerdown", out);
  }, [more, moving]);
  useEffect(() => { if (!narrow) { setMore(false); setMoving(false); } }, [narrow]);
  const readOnly = account.missing.includes("mail.send");
  const why = "This account is read only. Sign in again in Settings to let Email send from it.";
  // the ids stay out of the key: a reply that arrives refetches below and the reader keeps what it shows meanwhile
  const ids = conversation.message_ids.join(",");
  const key = ["email", "thread", conversation.account_id, conversation.thread_id, [...images].sort().join(",")];
  const thread = useQuery({
    queryKey: key,
    queryFn: async ({ signal }) => {
      const opening = first.current;
      try {
        const out = await api.thread(conversation.account_id, conversation.thread_id, { images: [...images], ids: conversation.message_ids }, signal);
        if (opening) { first.current = false; void (markRead ?? (() => api.markRead(conversation.account_id, conversation.thread_id)))().then(() => onOpened?.(true), () => onOpened?.(false)); }
        return out;
      } catch (e) {
        if (opening) onOpened?.(false);
        throw e;
      }
    },
    placeholderData: keepPreviousData,
    retry: false,
  });
  const loaded = !!thread.data;
  // the pane is measured, not the window: the list can be resized, so the same window can give either width
  useEffect(() => {
    const el = pane.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const ro = new ResizeObserver(([e]) => setNarrow(e!.contentRect.width < NARROW_PX));
    ro.observe(el);
    return () => ro.disconnect();
  }, [loaded]);  // the pane only exists once the conversation has loaded
  const seen = useRef(ids);
  useEffect(() => { if (seen.current !== ids) { seen.current = ids; void thread.refetch(); } }, [ids]);  // eslint-disable-line react-hooks/exhaustive-deps
  const title = useRef<HTMLHeadingElement>(null);
  const focused = useRef(false);
  // opening a conversation moves focus into the reader, once, when it has loaded
  useEffect(() => { if (thread.data && !focused.current) { focused.current = true; title.current?.focus({ preventScroll: true }); } }, [thread.data]);
  // r, a, e, # and s do what their buttons do, under the same rules (a Viewer, an unsynced mail, a read only account)
  const keyRun = useRef<((e: KeyboardEvent) => void) | undefined>(undefined);
  useEffect(() => {
    const on = (e: KeyboardEvent) => { if (plainKey(e)) keyRun.current?.(e); };
    document.addEventListener("keydown", on);
    return () => document.removeEventListener("keydown", on);
  }, []);
  const showImages = useCallback((id: string) => setImages((cur) => new Set(cur).add(id)), []);
  if (!thread.data) return !thread.isError ? <p className={s.empty} role="status">Opening the conversation…</p> : <div className={s.error} role="alert"><p>{thread.error.message}</p><button type="button" className={s.ghost} onClick={() => void thread.refetch()}>Try again</button></div>;
  const { subject } = thread.data;
  const claim = claimed !== undefined ? claimed : conversation.claim !== undefined ? conversation.claim : thread.data.claim ?? null;
  // someone else got there first: show who, and ask nothing more
  const claimWith = (work: Promise<Claim | null>) => {
    setClaiming(true);
    work.then(setClaimed, (e) => {
      if (e instanceof EmailError && e.status === 409 && e.claim !== undefined) setClaimed(e.claim);
      onError(e instanceof Error ? e.message : "That did not work. Try again.");
    }).finally(() => setClaiming(false));
  };
  const take = (instead: string | null) => claimWith(api.claim(conversation.account_id, conversation.thread_id, instead).then((r) => r.claim));
  readAtOpen.current ??= new Set(thread.data.messages.filter((m) => m.unread === false && !m.error).map((m) => m.message_id));
  // a mail to yourself sits in Inbox and Sent: the second copy with the same content is not shown again
  const messages = thread.data.messages.filter((m, i, all) => !all.slice(0, i).some((o) => o.from_addr === m.from_addr && o.sent_at === m.sent_at && o.text === m.text && o.html === m.html && o.to.join() === m.to.join()));
  const last = messages.at(-1)!;
  const all = account.folders, byId = new Map(all.map((f) => [f.folder_id, f]));
  const pathOf = (f: MailFolder, seen = new Set<string>()): string => {
    const up = f.parent && !seen.has(f.parent) ? byId.get(f.parent) : undefined;
    return up ? `${pathOf(up, seen.add(f.folder_id))} / ${f.name}` : f.name;
  };
  // a folder inside another shows its parent ("Projects / Alpha") and stands right after it
  const tree = (up: string | null, seen: string[]): MailFolder[] => all.filter((f) => (f.parent && byId.has(f.parent) ? f.parent : null) === up && !seen.includes(f.folder_id))
    .flatMap((f) => [f, ...tree(f.folder_id, [...seen, f.folder_id])]);
  const others = tree(null, []).filter((f) => f.role !== "label" && f.role !== "snoozed" && f.role !== "drafts" && !(inFolder && f.folder_id === inFolder))
    .map((f) => ({ ...f, name: pathOf(f) }));
  // a sent mail the provider has not listed yet has no provider id: nothing can be done to it until it syncs
  const unsynced = conversation.message_ids.some((id) => id.startsWith("omnikrux-sent:"));
  const wait = unsynced ? "This mail has just been sent. It can be changed once it has synced." : undefined;
  const noSend = readOnly || !!needs, offWhy = needs ?? why;  // a Viewer or a read only account: off before the click, with the reason
  const noChange = unsynced || !!needs, offChange = needs ?? wait;
  const replyAll = () => onReply("reply_all", last, subject), fwd = () => onReply("forward", last, subject);
  const moveTo = (id: string) => onAct("move", `Moved to ${others.find((f) => f.folder_id === id)?.name ?? "the folder"}`, id);
  const flagIt = () => onAct(conversation.flagged ? "unflag" : "flag", conversation.flagged ? "Flag removed from the conversation" : "Conversation flagged");
  const readIt = () => onAct(conversation.unread ? "read" : "unread", conversation.unread ? "Marked read" : "Marked unread");
  const shut = () => { setMore(false); setMoving(false); moreBtn.current?.focus(); };
  const del = () => {
    if (inTrash) setAsking(true);
    else onAct("trash", "Moved to Trash");
  };
  keyRun.current = (e) => {
    const k = e.key;
    if (k === "r" || k === "a") { if (noSend) return; e.preventDefault(); onReply(k === "r" ? "reply" : "reply_all", last, subject); return; }
    if (noChange) return;
    if (k === "e") { e.preventDefault(); onAct("archive", "Archived"); }
    else if (k === "#") { if (inTrash && account.provider === "google") return; e.preventDefault(); del(); }
    else if (k === "s") { e.preventDefault(); onAct(conversation.flagged ? "unflag" : "flag", conversation.flagged ? "Flag removed from the conversation" : "Conversation flagged"); }
  };
  return (
    <article ref={pane} className={s.reading} aria-label="Conversation">
      <div className={s.toolbar} role="group" aria-label="Actions"><div className={s.toolbarIn}>
        <button type="button" className={`${s.ghost} ${s.back}`} onClick={onBack}>Back</button>
        <div className={s.group}>
          <button type="button" className={s.ghost} disabled={noSend} title={noSend ? offWhy : "Reply (r)"} onClick={() => onReply("reply", last, subject)}>Reply</button>
          {!narrow && <>
            <button type="button" className={s.ghost} disabled={noSend} title={noSend ? offWhy : "Reply all (a)"} onClick={replyAll}>Reply all</button>
            <button type="button" className={s.ghost} disabled={noSend} title={noSend ? offWhy : undefined} onClick={fwd}>Forward</button>
          </>}
        </div>
        <div className={s.group}>
          <button type="button" className={s.ghost} disabled={noChange} title={noChange ? offChange : "Archive (e)"} onClick={() => onAct("archive", "Archived")}>Archive</button>
          {!(inTrash && account.provider === "google") && <button type="button" className={s.ghost} disabled={noChange} title={noChange ? offChange : "Delete (#)"} onClick={del}>Delete</button>}
          {!narrow && <>
            <select aria-label="Move" value="" disabled={noChange} title={offChange} onChange={(e) => { if (e.target.value) moveTo(e.target.value); }}>
              <option value="">Move</option>
              {others.map((f) => <option key={f.folder_id} value={f.folder_id}>{f.name}</option>)}
            </select>
            <button type="button" className={s.ghost} disabled={noChange} title={offChange} onClick={onSnooze}>Snooze</button>
          </>}
        </div>
        {!narrow && <div className={s.group}>
          <button type="button" className={s.ghost} disabled={noChange} title={noChange ? offChange : "Flag (s)"} onClick={flagIt}>{conversation.flagged ? "Unflag" : "Flag"}</button>
          {canTask && <button type="button" className={s.ghost} onClick={() => setTasking(true)}>Make a task</button>}
          <button type="button" className={s.ghost} disabled={noChange} title={offChange} onClick={readIt}>{conversation.unread ? "Mark read" : "Mark unread"}</button>
        </div>}
        {narrow && (
          <div className={s.moreWrap} ref={wrap}
            onKeyDown={(e) => {
              if (e.key === "Escape" && more) { e.preventDefault(); e.stopPropagation(); setMore(false); setMoving(false); moreBtn.current?.focus(); return; }
              if (!more || (e.key !== "ArrowDown" && e.key !== "ArrowUp")) return;
              e.preventDefault();
              const all = [...e.currentTarget.querySelectorAll<HTMLElement>("[role=menuitem]")];
              all[(all.indexOf(document.activeElement as HTMLElement) + (e.key === "ArrowDown" ? 1 : all.length - 1)) % all.length]?.focus();
            }}
            onBlur={(e) => { if (more && !e.currentTarget.contains(e.relatedTarget as Node | null)) { setMore(false); setMoving(false); } }}>
            <button ref={moreBtn} type="button" className={s.ghost} aria-haspopup="menu" aria-expanded={more} onClick={() => { setMore((m) => !m); setMoving(false); }}>More</button>
            {more && (
              <div className={s.toolMenu} role="menu" aria-label="More actions">
                {moving ? <>
                  <button type="button" role="menuitem" onClick={() => setMoving(false)}>Back</button>
                  {others.map((f) => <button key={f.folder_id} type="button" role="menuitem" onClick={() => { setMore(false); setMoving(false); moreBtn.current?.focus(); moveTo(f.folder_id); }}>{f.name}</button>)}
                </> : <>
                  <button type="button" role="menuitem" disabled={noSend} title={noSend ? offWhy : "Reply all (a)"} onClick={() => { shut(); replyAll(); }}>Reply all</button>
                  <button type="button" role="menuitem" disabled={noSend} title={noSend ? offWhy : undefined} onClick={() => { shut(); fwd(); }}>Forward</button>
                  <button type="button" role="menuitem" disabled={noChange} title={offChange} onClick={() => setMoving(true)}>Move</button>
                  <button type="button" role="menuitem" disabled={noChange} title={offChange} onClick={() => { shut(); onSnooze(); }}>Snooze</button>
                  <button type="button" role="menuitem" disabled={noChange} title={noChange ? offChange : "Flag (s)"} onClick={() => { shut(); flagIt(); }}>{conversation.flagged ? "Unflag" : "Flag"}</button>
                  {canTask && <button type="button" role="menuitem" onClick={() => { shut(); setTasking(true); }}>Make a task</button>}
                  <button type="button" role="menuitem" disabled={noChange} title={offChange} onClick={() => { shut(); readIt(); }}>{conversation.unread ? "Mark read" : "Mark unread"}</button>
                </>}
              </div>
            )}
          </div>
        )}
      </div>{needs && <p className={`${s.answered} ${s.needs}`}>{needs}</p>}</div>
      {tasked && <p className={s.answered} role="status">{tasked}</p>}
      {tasking && <TaskFromMail account={conversation.account_id} thread={conversation.thread_id} subject={subject} onClose={() => setTasking(false)} onDone={(x) => { setTasking(false); setTasked(x); }} />}
      {conversation.wake_at && (
        <p className={`${s.answered} ${s.snoozedBar}`}>Snoozed until {whenText(new Date(conversation.wake_at))}.{" "}
          <button type="button" className={s.link} onClick={onUnsnooze}>Unsnooze</button></p>
      )}
      {readOnly && <p className={s.answered}><span className={s.badge} data-tone="neutral">Read only</span> {why}</p>}
      <h2 ref={title} tabIndex={-1} className={s.threadTitle} data-open={titleOpen ? "" : undefined}>{subject || "(no subject)"}</h2>
      {(subject?.length ?? 0) > 120 && <button type="button" className={`${s.link} ${s.titleMore}`} aria-expanded={titleOpen} onClick={() => setTitleOpen((o) => !o)}>{titleOpen ? "Show less" : "Show all"}</button>}
      <p className={`${s.meta} ${accountColour(accounts, conversation.account_id)}`}><i className={s.dot} aria-hidden="true" />{account.address}, {messages.length} {messages.length === 1 ? "message" : "messages"}</p>
      {account.shared && (
        <p className={s.claimBar} role="group" aria-label="Who has this">
          {!claim && <button type="button" className={s.ghost} disabled={claiming} onClick={() => take(null)}>I have this</button>}
          {claim?.mine && <><span className={s.badge}>You have this</span><button type="button" className={s.ghost} disabled={claiming} onClick={() => claimWith(api.giveBack(conversation.account_id, conversation.thread_id).then((r) => r.claim))}>Give back</button></>}
          {claim && !claim.mine && <><span className={s.badge} data-tone="neutral">{claim.name} has this</span><button type="button" className={s.ghost} disabled={claiming} onClick={() => setTaking(claim)}>Take over</button></>}
        </p>
      )}
      {taking && <Confirm plain title={`Take over from ${taking.name}?`} text={`${taking.name} has this now. If you take it over, everybody who shares this mailbox sees your name instead.`} action="Take over" onYes={() => { const from = taking; setTaking(null); take(from.person_id); }} onNo={() => setTaking(null)} />}
      {messages.map((m, i) => (
        i < messages.length - 1 && readAtOpen.current?.has(m.message_id) && !unfolded.has(m.message_id) ? (
          <button key={m.message_id} type="button" className={s.folded} aria-expanded="false" aria-label={`Show the message from ${m.from_name || m.from_addr}`} onClick={() => setUnfolded((cur) => new Set(cur).add(m.message_id))}>
            <strong>{m.from_name || m.from_addr}</strong>
            {m.sent_at && <span className={s.dim}>{whenText(new Date(m.sent_at))}</span>}
            <span className={s.dim}>{firstWords(m)}</span>
          </button>
        ) :
        <section key={m.message_id} className={s.message} aria-label={`Message from ${m.from_name || m.from_addr}`}>
          <header className={s.messageHead}>
            <strong>{m.from_name || m.from_addr}</strong> <span className={s.dim}>{m.from_addr}</span>
            {m.sent_at && <span className={s.dim}> {whenText(new Date(m.sent_at))}</span>}
            <div className={s.dim}>To {m.to.join(", ") || "no one"}{m.cc.length ? `. Cc ${m.cc.join(", ")}` : ""}{m.bcc.length ? `. Bcc ${m.bcc.join(", ")}` : ""}</div>
          </header>
          {m.invite && <InviteCard key={`${m.message_id}:${m.invite.answer ?? ""}:${m.invite.cancelled}`} invite={m.invite} readOnly={readOnly ? why : undefined} onAnswer={(a) => api.answer(conversation.account_id, m.message_id, a).catch((e) => { onError(e.message); throw e; })} onRemove={() => api.removeFromCalendar(m.invite!.uid, m.invite!.organizer_addr)} />}
          {m.error ? <p className={s.error} role="alert">{m.error}</p> : <MessageBody message={m} imagesShown={images.has(m.message_id)} onShowImages={showImages} />}
          {m.attachments.length > 0 && (
            <ul className={s.attachments} aria-label="Attachments">
              {m.attachments.map((a) => (
                <li key={a.part}><a href={`/api/email/messages/${encodeURIComponent(conversation.account_id)}/${encodeURIComponent(m.message_id)}/parts/${a.part}`}>{a.filename}</a> <span className={s.dim}>{size(a.size)}</span></li>
              ))}
            </ul>
          )}
        </section>
      ))}
      {sending.map((m) => (
        <section key={`sending-${m.id}`} className={s.message} aria-label="Message being sent">
          <header className={s.messageHead}>
            <strong>{account.address}</strong> <span className={s.badge} data-tone="neutral">Sending</span>
            <div className={s.dim}>To {m.to || "no one"}</div>
          </header>
          <pre className={s.plain}>{m.text}</pre>
        </section>
      ))}
      {asking && <Confirm title="Delete for good?" text="This conversation is removed from the server. This cannot be undone." action="Delete for good" onYes={() => { setAsking(false); onAct("delete", "Deleted for good"); }} onNo={() => setAsking(false)} />}
    </article>
  );
}
