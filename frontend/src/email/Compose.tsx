import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, EmailError, words, type Draft, type MailAccount, type Template } from "./api";
import { Confirm } from "./Confirm";
import { Dialog } from "./Dialog";
import { TemplatePicker } from "./TemplatePicker";
import { WhenPicker } from "./WhenPicker";
import { clock, localZone, whenText } from "./when";
import s from "./EmailApp.module.css";

export interface ComposeInit {
  account_id: string; mode: Draft["mode"]; reply_to?: string; to?: string; cc?: string; subject?: string; body?: string;
  sentTo?: string[];  // where the replied mail was sent: a reply goes out from that address when it is one of the mailbox's
  from?: string;  // the address to send from, when it is not the mailbox's own
  draft_id?: string; replyName?: string; thread_id?: string; bcc?: string; files?: File[];
  note?: string;  // said above the text, for what a reopened draft cannot carry
  kept?: string[];  // names of the attachments the reopened draft already holds
  forwarded?: string[];  // names of the attachments a forward takes from the original
  error?: string;  // why a send came back
  quote?: { who: string; at: string | null; text: string };  // the mail a reply or forward quotes, shown as plain text
  wasScheduled?: boolean;  // the mail was taken off the schedule to be edited: closing says so
  askWhen?: boolean;  // opens with the Send later picker, for "Schedule again"
}
/** What the app offers after the box closes: schedule it again, or look at Scheduled. */
export interface DoneThen { again?: string; account?: string; scheduled?: boolean }
const MB = 1024 * 1024;
const DEFAULT_LIMIT = 25 * MB;  // shortcut: only until the server's own limit has loaded
export const sizeText = (n: number) => (n < MB ? `${Math.max(1, Math.round(n / 1024))} KB` : `${(n / MB).toFixed(1)} MB`);

/** An address field that shows what is in it: it grows to about four lines, then scrolls inside. */
function Line({ name, label, value, onChange, first, bad, note }: { name: string; label: string; value: string; onChange(v: string): void; first?: boolean; bad?: boolean; note?: string }) {
  const el = useRef<HTMLTextAreaElement>(null);
  useLayoutEffect(() => { const t = el.current; if (!t) return; t.style.height = "auto"; t.style.height = `${t.scrollHeight + t.offsetHeight - t.clientHeight}px`; }, [value]);
  return (
    <label className={s.field}>{label}
      <textarea ref={el} rows={1} className={s.line} name={name} aria-label={label} value={value} spellCheck={false} data-first={first ? "" : undefined}
        onChange={(e) => onChange(e.target.value.replace(/[\r\n]+/g, " "))} onKeyDown={(e) => { if (e.key === "Enter" && !e.ctrlKey && !e.metaKey) e.preventDefault(); }}
        aria-invalid={bad || undefined} aria-describedby={note} />
    </label>
  );
}
/** A mail on its way out, shown at once in its conversation and in Sent. */
export interface OutgoingMail { account_id: string; thread_id?: string; to: string; subject: string; text: string }
export type Outgoing = OutgoingMail & { id: number; at: string };
// "/" then a template's shortcut or name, typed at the start of the text or after a space
const SLASH = /(^|\s)\/([\p{L}\p{N}-]*)$/u;
const AUTOSAVE_MS = 3000;
// shortcut: the client sends its attachments again with every save, so with files attached the autosave
// waits 30 s; upgrade when the backend can keep parts it already has
const AUTOSAVE_FILES_MS = 30000;

// the server's own address rule (compose.ADDRESS), checked before the box closes
export function badAddress(value: string): string | undefined {
  return value.replace(/"(\\.|[^"\\])*"/g, "").split(/[,;]/).map((p) => (/<([^>]*)>/.exec(p)?.[1] ?? p).trim())
    .find((a) => a && !/^[^@\s<>,;]+@[^@\s<>,;]+$/.test(a));
}

/** The writing box. The draft lives on the provider; every save replaces it. Send hands the sending
 * to `onSending` once the draft is saved, so the box closes while the provider sends. */
export function Compose({ init, accounts, templates, limit = DEFAULT_LIMIT, onManage, onClose, onDone, onSending, onSaved }: {
  init: ComposeInit; accounts: MailAccount[]; templates: Template[]; limit?: number; onManage?(): void; onClose(): void; onDone(text: string, then?: DoneThen): void; onSaved?(): void;
  onSending(work: Promise<string>, mail: OutgoingMail): void;
}) {
  const [account, setAccount] = useState(init.account_id);
  const [from, setFrom] = useState(init.from ?? "");
  const [to, setTo] = useState(init.to ?? "");
  const [cc, setCc] = useState(init.cc ?? "");
  const [bcc, setBcc] = useState(init.bcc ?? "");
  const [subject, setSubject] = useState(init.subject ?? "");
  const [body, setBody] = useState(init.body ?? "");
  const [files, setFiles] = useState<File[]>(init.files ?? []);
  const [kept, setKept] = useState<string[]>(init.kept ?? []);
  const [noSubject, setNoSubject] = useState<"send" | "later" | null>(null);
  const [saved, setSaved] = useState<string | null>(null);
  const [inserted, setInserted] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(init.error ?? null);
  const [showCc, setShowCc] = useState(Boolean(init.cc || init.bcc));
  const [quoteOpen, setQuoteOpen] = useState(false);
  const [fileError, setFileError] = useState<string | null>(null);
  const [changed, setChanged] = useState(false);  // another tab replaced this draft
  const fileInput = useRef<HTMLInputElement>(null);
  const errorBox = useRef<HTMLParagraphElement>(null);
  const [wrong, setWrong] = useState<{ field: "to" | "cc" | "bcc"; text: string } | null>(null);
  const signature = useQuery({ queryKey: ["email", "signature", account], queryFn: () => api.signature(account), retry: false });
  const senders = useQuery({ queryKey: ["email", "senders", account], queryFn: () => api.senders(account), retry: false });
  useEffect(() => {
    if (from || !init.sentTo || !senders.data) return;
    const hit = senders.data.senders.slice(1).find((x) => init.sentTo!.some((t) => t.toLowerCase() === x.address.toLowerCase()));
    if (hit) setFrom(hit.address);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [senders.data]);
  const signed = Boolean(signature.data?.text.trim());
  const [busy, setBusy] = useState(false);
  const [picker, setPicker] = useState(false);
  const [later, setLater] = useState(Boolean(init.askWhen));
  const [asking, setAsking] = useState(false);
  const laterBtn = useRef<HTMLButtonElement>(null);
  const tplBtn = useRef<HTMLButtonElement>(null);
  const [caret, setCaret] = useState<number | null>(null);
  const [pick, setPick] = useState(0);
  const [dismissed, setDismissed] = useState<string | null>(null);
  const draft = useRef<string | undefined>(init.draft_id);
  const area = useRef<HTMLTextAreaElement>(null);
  const timer = useRef<number | undefined>(undefined);
  const edits = useRef(0);
  const savedEdits = useRef(0);
  const [saveFailed, setSaveFailed] = useState(false);
  const latest = useRef({ account, from, to, cc, bcc, subject, body, files, kept });
  latest.current = { account, from, to, cc, bcc, subject, body, files, kept };
  const chain = useRef<Promise<unknown>>(Promise.resolve());
  const changeRef = useRef(false);
  changeRef.current = changed;
  useEffect(() => { if (error || changed) errorBox.current?.scrollIntoView?.({ block: "nearest" }); }, [error, changed]);
  const address = accounts.find((a) => a.id === account)?.address ?? "";
  const [gone, setGone] = useState("");  // the From a reopened draft had, no longer one of the mailbox's addresses
  useEffect(() => {
    if (!from || !senders.data || senders.data.partial || !senders.isFetchedAfterMount || senders.data.senders.some((x) => x.address.toLowerCase() === from.toLowerCase())) return;
    setGone(from); setFrom(""); touch();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [senders.data, senders.isFetchedAfterMount, from]);

  const save = (): Promise<string> => {
    window.clearTimeout(timer.current);
    const run = chain.current.catch(() => {}).then(async () => {
      const v = latest.current;
      const at = edits.current;
      const first = !draft.current;
      let out: Awaited<ReturnType<typeof api.saveDraft>>;
      try { out = await api.saveDraft({ ...v, from_address: v.from, keep: v.kept, account_id: v.account, mode: init.mode, reply_to: init.reply_to, draft_id: draft.current }); }
      catch (e) { if (e instanceof EmailError && e.code === "draft_changed") setChanged(true); throw e; }
      draft.current = out.draft_id; savedEdits.current = at; setSaveFailed(false);
      if (first) onSaved?.();  // the draft count only changes when a draft is created or deleted
      setSaved(clock(new Date(out.saved_at)));
      return out.draft_id;
    });
    chain.current = run;
    return run;
  };
  const touch = () => {
    edits.current++;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => { if (!changeRef.current) save().catch(() => setSaveFailed(true)); }, latest.current.files.length || latest.current.kept.length ? AUTOSAVE_FILES_MS : AUTOSAVE_MS);
  };
  const ended = useRef(false);  // sent, scheduled or discarded: nothing is left to save
  // closed with typed text still waiting for the timer: it is saved, not thrown away
  useEffect(() => () => {
    window.clearTimeout(timer.current);
    if (!ended.current && edits.current !== savedEdits.current && !changeRef.current) save().catch(() => {});
  }, []);  // eslint-disable-line react-hooks/exhaustive-deps
  // leaving the page with text that is not saved yet asks first
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (edits.current !== savedEdits.current) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  // closing waits for the save and only closes when it worked, so a failed save never throws the text away
  const close = async () => {
    if (busy) return;
    if (changed) { setError("This draft was changed in another tab. Keep yours as a new draft, or discard it."); return; }
    if (edits.current !== savedEdits.current) {
      // keystrokes typed while a save was in flight need another round
      try { while (edits.current !== savedEdits.current) await save(); }
      catch (e) { setSaveFailed(true); if (!(e instanceof EmailError && e.code === "draft_changed")) setError(`Draft not saved: ${words(e, "Something went wrong.")} Try again, or copy your text first.`); return; }
    }
    if (!draft.current) onClose();
    else if (init.wasScheduled) onDone("Saved to Drafts. It is no longer scheduled.", { again: draft.current, account });
    else onDone("Saved to Drafts");
  };
  // an empty subject is asked about once, then it goes
  const noSubjectOr = (kind: "send" | "later", go: () => void) => {
    if (busy) return;
    setError(null);
    // a wrong address is said beside its field while the box is still open
    for (const [field, value] of [["to", to], ["cc", cc], ["bcc", bcc]] as const) {
      const bad = badAddress(value);
      if (bad) { setWrong({ field, text: `"${bad}" is not an email address.` }); if (field !== "to") setShowCc(true); window.setTimeout(() => document.querySelector<HTMLTextAreaElement>(`[role="dialog"] [name="${field}"]`)?.focus(), 0); return; }
    }
    if (!latest.current.subject.trim()) setNoSubject(kind); else go(); };
  const trySend = () => noSubjectOr("send", send);
  const openLater = () => { setError(null); setLater(true); };  // an old failure never stands under the picker
  const keepMine = async () => {  // another tab replaced the draft: this text becomes a draft of its own
    draft.current = undefined; setKept([]); setChanged(false); setError(null);  // its saved files went with the replaced draft
    try { await save(); } catch (e) { setError(`Draft not saved: ${words(e, "Something went wrong.")}`); }
  };
  // the box hands the mail over at once and the draft saves meanwhile; if that save fails, nothing
  // went out and `reopen` brings the box back with everything that was in it
  const send = () => {
    ended.current = true; setBusy(true); setError(null);
    const v = latest.current;
    const reopen: ComposeInit = { ...init, account_id: v.account, from: v.from, to: v.to, cc: v.cc, bcc: v.bcc, subject: v.subject, body: v.body, files: v.files, kept: v.kept, draft_id: draft.current };
    onSending(save().then(
      (id) => api.send(v.account, id, init.thread_id).then(
        (kept) => (kept ? "Sent" : "Sent. This account has no Sent folder, so no copy was kept."),
        (e) => { throw Object.assign(new Error(`${e instanceof EmailError && e.code === "unsure" ? "" : "Not sent. "}${words(e)} Your mail and its files are kept, and it is saved in Drafts.`), { reopen: { ...reopen, draft_id: id } }); },
      ),
      (e) => { throw Object.assign(new Error(`Not sent. ${words(e)} Your mail and its files are kept in this box.`), { reopen }); },
    ), { account_id: v.account, thread_id: init.thread_id, to: v.to, subject: v.subject, text: v.body });
  };
  const discard = async () => {
    setAsking(false);
    window.clearTimeout(timer.current);
    await chain.current.catch(() => {});  // a running save would otherwise create the draft after the delete
    if (draft.current) {
      try { await api.deleteDraft(account, draft.current); }
      catch (e) { if (e instanceof EmailError && e.code === "not_found") { /* already gone */ } else { setError(`The draft was not deleted: ${words(e, "Something went wrong.")} Try again.`); return; } }  // it stays in Drafts, so the box stays
    }
    ended.current = true;
    onSaved?.();
    onClose();
  };
  const askDiscard = () => {
    const filled = draft.current || [to, cc, bcc, subject, body].some((v) => v.trim()) || files.length > 0;
    if (filled) setAsking(true); else void discard();
  };
  const insert = (t: Template, from?: number) => {
    const el = area.current;
    const at = el ? [from ?? el.selectionStart, el.selectionEnd] : [body.length, body.length];
    // a template never runs into the word before it
    const lead = at[0] > 0 && !/\s$/.test(body.slice(0, at[0])) ? "\n" : "";
    const next = body.slice(0, at[0]) + lead + t.body + body.slice(at[1]);
    setBody(next); setInserted(t.name); setPicker(false); touch();
    const end = at[0] + lead.length + t.body.length;
    window.setTimeout(() => { el?.focus(); el?.setSelectionRange(end, end); }, 0);
  };
  // the "/" menu: what was typed after the slash, and the templates it matches
  const typed = caret === null ? null : SLASH.exec(body.slice(0, caret));
  const query = typed ? typed[2].toLowerCase() : "";
  const token = typed ? `${caret! - query.length - 1}:${query}` : null;
  const matches = typed ? templates.filter((t) => t.shortcut.replace(/^\//, "").toLowerCase().startsWith(query) || t.name.toLowerCase().includes(query)) : [];
  const menu = token !== null && token !== dismissed && matches.length > 0;
  const chosen = matches[Math.min(pick, matches.length - 1)];
  const place = (e: React.SyntheticEvent<HTMLTextAreaElement>) => {
    const el = e.currentTarget;
    setCaret(el.selectionStart === el.selectionEnd ? el.selectionStart : null);
  };
  const keys = (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (!menu || e.ctrlKey || e.metaKey || e.altKey) return;
    if (e.key === "ArrowDown" || e.key === "ArrowUp") {
      e.preventDefault();
      setPick((Math.min(pick, matches.length - 1) + (e.key === "ArrowDown" ? 1 : matches.length - 1)) % matches.length);
    } else if (e.key === "Enter" || e.key === "Tab") {
      e.preventDefault(); insert(chosen, caret! - query.length - 1); setCaret(null);
    } else if (e.key === "Escape") {
      e.preventDefault(); e.stopPropagation(); setDismissed(token);  // the text stays as typed
    }
  };
  // counted from what the box opened with, so the title does not change while addresses are typed
  const people = [init.to, init.cc].join(",").split(",").filter((a) => a.trim()).length;
  const title = init.mode === "new" ? "New mail" : init.mode === "forward" ? "Forward" : init.mode === "reply_all" ? (people > 1 ? `Reply all to ${people} people` : `Reply all to ${init.replyName ?? to}`) : `Reply to ${init.replyName ?? to}`;
  return (
    <Dialog label={title} onSubmit={trySend} onClose={() => { if (picker) { setPicker(false); tplBtn.current?.focus(); } else void close(); }} wide>
      <h2 className={s.dialogTitle}>{title}{saveFailed ? <span className={s.dim} role="status"> Draft not saved</span> : saved && <span className={s.dim}> Draft saved {saved}</span>}</h2>
      {(error || changed) && <p ref={errorBox} className={s.errorTop} role="alert">{changed ? `This draft was changed in another tab.${kept.length ? " A new draft keeps your text but not the files saved with the old one." : ""}` : error}{changed && <> <button type="button" className={s.link} onClick={() => void keepMine()}>Keep mine as a new draft</button></>}</p>}
      <div className={s.form}>
        <label className={s.field}>From
          <select value={account} disabled={Boolean(draft.current)} onChange={(e) => { setAccount(e.target.value); setFrom(""); touch(); }}>
            {accounts.filter((a) => !a.missing.includes("mail.send")).map((a) => <option key={a.id} value={a.id}>{a.address}</option>)}
          </select>
        </label>
        {(senders.data?.senders.length ?? 0) > 1 && <label className={s.field}>Send as
          <select value={from || senders.data!.senders[0].address} onChange={(e) => { setFrom(e.target.value === senders.data!.senders[0].address ? "" : e.target.value); touch(); }}>
            {senders.data!.senders.map((x) => <option key={x.address} value={x.address}>{x.name ? `${x.name} <${x.address}>` : x.address}</option>)}
          </select>
        </label>}
        {(senders.data?.senders.length ?? 0) > 1 && <p className={s.hint}>Your mail server decides who may send as whom.</p>}
        <Line name="to" label="To" value={to} onChange={(v) => { setTo(v); setWrong(null); touch(); }} first={init.mode === "new" || init.mode === "forward"} bad={wrong?.field === "to"} note={wrong?.field === "to" ? "compose-address" : undefined} />
        {wrong?.field === "to" && <p id="compose-address" className={s.fieldError} role="alert">{wrong.text}</p>}
        {showCc ? <>
          <Line name="cc" label="Cc" value={cc} onChange={(v) => { setCc(v); setWrong(null); touch(); }} bad={wrong?.field === "cc"} note={wrong?.field === "cc" ? "compose-address" : undefined} />
          {wrong?.field === "cc" && <p id="compose-address" className={s.fieldError} role="alert">{wrong.text}</p>}
          <Line name="bcc" label="Bcc" value={bcc} onChange={(v) => { setBcc(v); setWrong(null); touch(); }} bad={wrong?.field === "bcc"} note={wrong?.field === "bcc" ? "compose-address" : undefined} />
          {wrong?.field === "bcc" && <p id="compose-address" className={s.fieldError} role="alert">{wrong.text}</p>}
        </> : <button type="button" className={`${s.link} ${s.ccButton}`} onClick={() => setShowCc(true)}>Cc and Bcc</button>}
        <label className={s.field}>Subject<textarea rows={1} className={s.line} name="subject" aria-label="Subject" value={subject} spellCheck onChange={(e) => { setSubject(e.target.value.replace(/[\r\n]+/g, " ")); touch(); }} onKeyDown={(e) => { if (e.key === "Enter" && !e.ctrlKey && !e.metaKey) e.preventDefault(); }}
          ref={(t) => { if (t) { t.style.height = "auto"; t.style.height = `${t.scrollHeight + t.offsetHeight - t.clientHeight}px`; } }} /></label>
        {init.note && <p className={s.dim} role="note">{init.note}</p>}
        {gone && !from && <p className={s.dim} role="note">This draft was written from {gone}, which is not one of this mailbox's addresses any more. It will go out from {address}.</p>}
        <div className={s.writeBox}>
          <textarea ref={area} className={s.write} aria-label="Message" data-first={init.mode === "new" || init.mode === "forward" ? undefined : ""} value={body}
            aria-autocomplete="list" aria-controls={menu ? "compose-slash" : undefined}
            aria-activedescendant={menu ? `compose-slash-${chosen.id}` : undefined}
            onChange={(e) => { setBody(e.target.value); setPick(0); place(e); touch(); }} onSelect={place} onKeyDown={keys} onBlur={() => setCaret(null)} />
          {menu && (
            <ul id="compose-slash" role="listbox" aria-label="Templates" className={s.slash}>
              {matches.map((t) => (
                <li key={t.id} id={`compose-slash-${t.id}`} role="option" aria-selected={t === chosen} className={s.templateRow}
                  onMouseDown={(e) => { e.preventDefault(); insert(t, caret! - query.length - 1); setCaret(null); }}>
                  <span>{t.name}</span><span className={s.dim}>{t.shortcut}</span>
                </li>
              ))}
            </ul>
          )}
        </div>
        {init.quote && !init.draft_id && <div className={s.quote}>
          <p className={s.dim}>{init.mode === "forward" ? "Forwarding" : "Quoting"} {init.quote.who}{init.quote.at ? `, ${new Date(init.quote.at).getDate()} ${new Intl.DateTimeFormat("en-GB", { month: "short" }).format(new Date(init.quote.at))}` : ""} <button type="button" className={s.link} aria-expanded={quoteOpen} onClick={() => setQuoteOpen(!quoteOpen)}>{quoteOpen ? "Hide quoted text" : "Show quoted text"}</button></p>
          {quoteOpen && <pre className={s.quoted} aria-label="Quoted text">{init.quote.text.trim() || "(no text)"}</pre>}
        </div>}
        {signed && <div className={s.quote}><p className={s.dim}>Your signature is added when you send:</p><pre className={s.quoted} aria-label="Signature">{signature.data!.text.trim()}</pre></div>}
        {!init.draft_id && !!init.forwarded?.length && <p className={s.dim}>Attached from the original: {init.forwarded.join(", ")}</p>}
        {inserted && <p className={s.dim} role="status">Inserted: {inserted}</p>}
        {(kept.length > 0 || files.length > 0) && <ul className={s.fileRows} aria-label="Attachments">
          {kept.map((n, i) => <li key={`k${i}`}><span className={s.fileName}>{n}</span><span className={s.dim}>saved with the draft</span><button type="button" className={s.link} onClick={() => { setKept(kept.filter((_, j) => j !== i)); touch(); }} aria-label={`Remove ${n}`}>Remove</button></li>)}
          {files.map((f, i) => <li key={`${f.name}${i}`}><span className={s.fileName}>{f.name}</span><span className={s.dim}>{sizeText(f.size)}</span><button type="button" className={s.link} onClick={() => { setFiles(files.filter((_, j) => j !== i)); setFileError(null); touch(); }} aria-label={`Remove ${f.name}`}>Remove</button></li>)}
        </ul>}
        {(files.length > 0 || kept.length > 0) && <p className={s.dim} role="status">{files.length + kept.length} {files.length + kept.length === 1 ? "file" : "files"}, {sizeText(files.reduce((n, f) => n + f.size, 0))} of {sizeText(limit)}{kept.length > 0 ? `, not counting ${kept.length} already saved` : ""}</p>}
        {fileError && <p className={s.fieldError} role="alert">{fileError}</p>}
      </div>
      <div className={s.actions}>
        <div className={s.left}>
          <button type="button" ref={tplBtn} className={s.ghost} aria-expanded={picker} onClick={() => setPicker(!picker)}>Templates</button>
          {picker && <TemplatePicker templates={templates} onPick={insert} onManage={onManage} onClose={() => { setPicker(false); tplBtn.current?.focus(); }} />}
          <button type="button" className={s.ghost} onClick={() => fileInput.current?.click()}>Attach</button>
          <input ref={fileInput} type="file" multiple hidden tabIndex={-1} aria-label="Choose files to attach" onChange={(e) => {
            // a file that would pass the limit is refused at once, by name and size
            let total = files.reduce((n, f) => n + f.size, 0);
            const add: File[] = [];
            let refused: string | null = null;
            for (const f of Array.from(e.target.files ?? [])) {
              if (total + f.size > limit) { refused = `"${f.name}" (${sizeText(f.size)}) was not attached. Attachments can be ${sizeText(limit)} together.`; continue; }
              total += f.size; add.push(f);
            }
            setFileError(refused);
            if (add.length) { setFiles([...files, ...add]); touch(); }
            e.target.value = "";
          }} />
        </div>
        <button type="button" className={s.discard} disabled={busy} onClick={askDiscard}>Discard</button>
        <div className={s.sendRow}>
          <button type="button" ref={laterBtn} className={s.ghost} disabled={busy} onClick={() => noSubjectOr("later", openLater)}>Send later</button>
          <button type="button" className={s.primary} disabled={busy} onClick={trySend}>{busy ? "Sending…" : "Send"}</button>
        </div>
      </div>
      {noSubject && <Confirm plain title="Send without a subject?" text="This mail has no subject. The people you send it to will see it as empty." action={noSubject === "later" ? "Schedule anyway" : "Send anyway"} onYes={() => { const k = noSubject; setNoSubject(null); if (k === "later") openLater(); else send(); }} onNo={() => setNoSubject(null)} />}
      {asking && <Confirm title="Discard this draft?" text="The text you wrote and its saved draft are deleted. This cannot be undone." action="Discard draft" onYes={() => void discard()} onNo={() => setAsking(false)} />}
      {later && <WhenPicker kind="later" address={address} onCancel={() => { setLater(false); window.setTimeout(() => laterBtn.current?.focus(), 0); }} onPick={async (at) => {
        try { await api.schedule(account, await save(), at, localZone()); }
        catch (e) { throw new Error(words(e)); }
        ended.current = true;
        onDone(`Scheduled for ${whenText(at)}`, { scheduled: true });
      }} />}
    </Dialog>
  );
}
