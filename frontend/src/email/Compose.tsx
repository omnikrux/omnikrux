import { useEffect, useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, words, type Draft, type MailAccount, type Template } from "./api";
import { Confirm } from "./Confirm";
import { Dialog } from "./Dialog";
import { TemplatePicker } from "./TemplatePicker";
import { WhenPicker } from "./WhenPicker";
import { clock, localZone, whenText } from "./when";
import s from "./EmailApp.module.css";

export interface ComposeInit {
  account_id: string; mode: Draft["mode"]; reply_to?: string; to?: string; cc?: string; subject?: string; body?: string;
  draft_id?: string; replyName?: string; thread_id?: string; bcc?: string; files?: File[];
  note?: string;  // said above the text, for what a reopened draft cannot carry
  kept?: string[];  // names of the attachments the reopened draft already holds
  forwarded?: string[];  // names of the attachments a forward takes from the original
  error?: string;  // why a send came back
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
export function Compose({ init, accounts, templates, onClose, onDone, onSending, onSaved }: {
  init: ComposeInit; accounts: MailAccount[]; templates: Template[]; onClose(): void; onDone(text: string): void; onSaved?(): void;
  onSending(work: Promise<string>, mail: OutgoingMail): void;
}) {
  const [account, setAccount] = useState(init.account_id);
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
  const [wrong, setWrong] = useState<{ field: "to" | "cc" | "bcc"; text: string } | null>(null);
  const signature = useQuery({ queryKey: ["email", "signature", account], queryFn: () => api.signature(account), retry: false });
  const signed = Boolean(signature.data?.text.trim());
  const [busy, setBusy] = useState(false);
  const [picker, setPicker] = useState(false);
  const [later, setLater] = useState(false);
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
  const latest = useRef({ account, to, cc, bcc, subject, body, files, kept });
  latest.current = { account, to, cc, bcc, subject, body, files, kept };
  const chain = useRef<Promise<unknown>>(Promise.resolve());
  const address = accounts.find((a) => a.id === account)?.address ?? "";

  const save = (): Promise<string> => {
    window.clearTimeout(timer.current);
    const run = chain.current.catch(() => {}).then(async () => {
      const v = latest.current;
      const at = edits.current;
      const first = !draft.current;
      const out = await api.saveDraft({ ...v, keep: v.kept, account_id: v.account, mode: init.mode, reply_to: init.reply_to, draft_id: draft.current });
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
    timer.current = window.setTimeout(() => { save().catch(() => setSaveFailed(true)); }, latest.current.files.length || latest.current.kept.length ? AUTOSAVE_FILES_MS : AUTOSAVE_MS);
  };
  useEffect(() => () => window.clearTimeout(timer.current), []);
  // leaving the page with text that is not saved yet asks first
  useEffect(() => {
    const warn = (e: BeforeUnloadEvent) => { if (edits.current !== savedEdits.current) e.preventDefault(); };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, []);

  // closing waits for the save and only closes when it worked, so a failed save never throws the text away
  const close = async () => {
    if (busy) return;
    if (edits.current !== savedEdits.current) {
      // keystrokes typed while a save was in flight need another round
      try { while (edits.current !== savedEdits.current) await save(); }
      catch (e) { setSaveFailed(true); setError(`Draft not saved: ${words(e, "Something went wrong.")} Try again, or copy your text first.`); return; }
    }
    if (draft.current) onDone("Saved to Drafts"); else onClose();
  };
  // an empty subject is asked about once, then it goes
  const noSubjectOr = (kind: "send" | "later", go: () => void) => {
    if (busy) return;
    // a wrong address is said beside its field while the box is still open
    for (const [field, value] of [["to", to], ["cc", cc], ["bcc", bcc]] as const) {
      const bad = badAddress(value);
      if (bad) { setWrong({ field, text: `${bad} is not a mail address.` }); document.querySelector<HTMLInputElement>(`[role="dialog"] input[name="${field}"]`)?.focus(); return; }
    }
    if (!latest.current.subject.trim()) setNoSubject(kind); else go(); };
  const trySend = () => noSubjectOr("send", send);
  // the box hands the mail over at once and the draft saves meanwhile; if that save fails, nothing
  // went out and `reopen` brings the box back with everything that was in it
  const send = () => {
    setBusy(true); setError(null);
    const v = latest.current;
    const reopen: ComposeInit = { ...init, account_id: v.account, to: v.to, cc: v.cc, bcc: v.bcc, subject: v.subject, body: v.body, files: v.files, kept: v.kept, draft_id: draft.current };
    onSending(save().then(
      (id) => api.send(v.account, id, init.thread_id).then(
        (kept) => (kept ? "Sent" : "Sent. This account has no Sent folder, so no copy was kept."),
        (e) => { throw Object.assign(new Error(`Not sent: ${words(e)} It is back in the box and kept in Drafts.`), { reopen: { ...reopen, draft_id: id } }); },
      ),
      (e) => { throw Object.assign(new Error(`Not sent: ${words(e)}`), { reopen }); },
    ), { account_id: v.account, thread_id: init.thread_id, to: v.to, subject: v.subject, text: v.body });
  };
  const discard = async () => {
    setAsking(false);
    window.clearTimeout(timer.current);
    await chain.current.catch(() => {});  // a running save would otherwise create the draft after the delete
    if (draft.current) await api.deleteDraft(account, draft.current).catch(() => {});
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
      <div className={s.form}>
        <label className={s.field}>From
          <select value={account} disabled={Boolean(draft.current)} onChange={(e) => { setAccount(e.target.value); touch(); }}>
            {accounts.filter((a) => !a.missing.includes("mail.send")).map((a) => <option key={a.id} value={a.id}>{a.address}</option>)}
          </select>
        </label>
        <label className={s.field}>To<input name="to" aria-label="To" value={to} onChange={(e) => { setTo(e.target.value); setWrong(null); touch(); }} aria-invalid={wrong?.field === "to" || undefined} aria-describedby={wrong?.field === "to" ? "compose-address" : undefined} data-first={init.mode === "new" || init.mode === "forward" ? "" : undefined} /></label>
        {wrong?.field === "to" && <p id="compose-address" className={s.fieldError} role="alert">{wrong.text}</p>}
        <label className={s.field}>Cc<input name="cc" aria-label="Cc" value={cc} onChange={(e) => { setCc(e.target.value); setWrong(null); touch(); }} aria-invalid={wrong?.field === "cc" || undefined} aria-describedby={wrong?.field === "cc" ? "compose-address" : undefined} /></label>
        {wrong?.field === "cc" && <p id="compose-address" className={s.fieldError} role="alert">{wrong.text}</p>}
        <label className={s.field}>Bcc<input name="bcc" aria-label="Bcc" value={bcc} onChange={(e) => { setBcc(e.target.value); setWrong(null); touch(); }} aria-invalid={wrong?.field === "bcc" || undefined} aria-describedby={wrong?.field === "bcc" ? "compose-address" : undefined} /></label>
        {wrong?.field === "bcc" && <p id="compose-address" className={s.fieldError} role="alert">{wrong.text}</p>}
        <label className={s.field}>Subject<input name="subject" aria-label="Subject" value={subject} onChange={(e) => { setSubject(e.target.value); touch(); }} /></label>
        {init.note && <p className={s.dim} role="note">{init.note}</p>}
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
        {!init.draft_id && (init.mode !== "new" || signed) && <p className={s.dim}>{init.mode === "new" ? "Your signature is added when you send." : `${init.mode === "forward" ? "The forwarded message" : "The quoted message"}${signed ? " and your signature are" : " is"} added when you send.`}</p>}
        {!init.draft_id && !!init.forwarded?.length && <p className={s.dim}>Attached from the original: {init.forwarded.join(", ")}</p>}
        {inserted && <p className={s.dim} role="status">Inserted: {inserted}</p>}
        {kept.length > 0 && <ul className={s.plain_list} aria-label="Saved attachments">{kept.map((n, i) => (
          <li key={i}>{n} <button type="button" className={s.link} onClick={() => { setKept(kept.filter((_, j) => j !== i)); touch(); }} aria-label={`Remove ${n}`}>Remove</button></li>
        ))}</ul>}
        {files.length > 0 && <ul className={s.plain_list}>{files.map((f, i) => (
          <li key={`${f.name}${i}`}>{f.name} <button type="button" className={s.link} onClick={() => { setFiles(files.filter((_, j) => j !== i)); touch(); }} aria-label={`Remove ${f.name}`}>Remove</button></li>
        ))}</ul>}
      </div>
      {error && <p className={s.error} role="alert">{error}</p>}
      <div className={s.actions}>
        <div className={s.left}>
          <button type="button" ref={tplBtn} className={s.ghost} aria-expanded={picker} onClick={() => setPicker(!picker)}>Templates</button>
          {picker && <TemplatePicker templates={templates} onPick={insert} onClose={() => { setPicker(false); tplBtn.current?.focus(); }} />}
          <label className={s.ghost}>Attach<input type="file" multiple hidden onChange={(e) => { setFiles([...files, ...Array.from(e.target.files ?? [])]); touch(); e.target.value = ""; }} /></label>
        </div>
        <button type="button" className={s.ghost} disabled={busy} onClick={askDiscard}>Discard</button>
        <button type="button" ref={laterBtn} className={s.ghost} disabled={busy} onClick={() => noSubjectOr("later", () => setLater(true))}>Send later</button>
        <button type="button" className={s.primary} disabled={busy} onClick={trySend}>{busy ? "Sending…" : "Send"}</button>
      </div>
      {noSubject && <Confirm plain title="Send without a subject?" text="This mail has no subject. The people you send it to will see it as empty." action={noSubject === "later" ? "Schedule anyway" : "Send anyway"} onYes={() => { const k = noSubject; setNoSubject(null); if (k === "later") setLater(true); else send(); }} onNo={() => setNoSubject(null)} />}
      {asking && <Confirm title="Discard this draft?" text="The text you wrote and its saved draft are deleted. This cannot be undone." action="Discard draft" onYes={() => void discard()} onNo={() => setAsking(false)} />}
      {later && <WhenPicker kind="later" address={address} onCancel={() => { setLater(false); window.setTimeout(() => laterBtn.current?.focus(), 0); }} onPick={async (at) => {
        try { await api.schedule(account, await save(), at, localZone()); }
        catch (e) { throw new Error(words(e)); }
        onDone(`Scheduled for ${whenText(at)}`);
      }} />}
    </Dialog>
  );
}
