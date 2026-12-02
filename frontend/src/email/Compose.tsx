import { useEffect, useRef, useState } from "react";
import { api, EmailError, type Draft, type MailAccount, type Template } from "./api";
import { Dialog } from "./Dialog";
import { TemplatePicker } from "./TemplatePicker";
import { WhenPicker } from "./WhenPicker";
import { clock, localZone, whenText } from "./when";
import s from "./EmailApp.module.css";

export interface ComposeInit {
  account_id: string; mode: Draft["mode"]; reply_to?: string; to?: string; cc?: string; subject?: string; body?: string;
  draft_id?: string; replyName?: string;
}
const AUTOSAVE_MS = 3000;

/** The writing box. The draft lives on the provider; every save replaces it. */
export function Compose({ init, accounts, templates, onClose, onDone }: {
  init: ComposeInit; accounts: MailAccount[]; templates: Template[]; onClose(): void; onDone(text: string): void;
}) {
  const [account, setAccount] = useState(init.account_id);
  const [to, setTo] = useState(init.to ?? "");
  const [cc, setCc] = useState(init.cc ?? "");
  const [bcc, setBcc] = useState("");
  const [subject, setSubject] = useState(init.subject ?? "");
  const [body, setBody] = useState(init.body ?? "");
  const [files, setFiles] = useState<File[]>([]);
  const [saved, setSaved] = useState<string | null>(null);
  const [inserted, setInserted] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [picker, setPicker] = useState(false);
  const [later, setLater] = useState(false);
  const draft = useRef<string | undefined>(init.draft_id);
  const area = useRef<HTMLTextAreaElement>(null);
  const timer = useRef<ReturnType<typeof setTimeout> | undefined>(undefined);
  const dirty = useRef(false);
  const latest = useRef({ account, to, cc, bcc, subject, body, files });
  latest.current = { account, to, cc, bcc, subject, body, files };
  const chain = useRef<Promise<unknown>>(Promise.resolve());
  const address = accounts.find((a) => a.id === account)?.address ?? "";

  const save = (): Promise<string> => {
    window.clearTimeout(timer.current);
    const run = chain.current.catch(() => {}).then(async () => {
      const v = latest.current;
      const out = await api.saveDraft({ ...v, account_id: v.account, mode: init.mode, reply_to: init.reply_to, draft_id: draft.current });
      draft.current = out.draft_id; dirty.current = false;
      setSaved(clock(new Date(out.saved_at)));
      return out.draft_id;
    });
    chain.current = run;
    return run;
  };
  const touch = () => {
    dirty.current = true;
    window.clearTimeout(timer.current);
    timer.current = window.setTimeout(() => { save().catch(() => {}); }, AUTOSAVE_MS);
  };
  useEffect(() => () => window.clearTimeout(timer.current), []);

  const words = (e: unknown) => (e instanceof EmailError ? e.message : "Something went wrong. Try again.");
  const send = async () => {
    setBusy(true); setError(null);
    try { await api.send(account, await save()); onDone("Sent"); }
    catch (e) { setError(words(e)); setBusy(false); }
  };
  const discard = async () => {
    window.clearTimeout(timer.current);
    if (draft.current) await api.deleteDraft(account, draft.current).catch(() => {});
    onClose();
  };
  const insert = (t: Template) => {
    const el = area.current;
    const at = el ? [el.selectionStart, el.selectionEnd] : [body.length, body.length];
    const next = body.slice(0, at[0]) + t.body + body.slice(at[1]);
    setBody(next); setInserted(t.name); setPicker(false); touch();
    requestAnimationFrame(() => { el?.focus(); el?.setSelectionRange(at[0] + t.body.length, at[0] + t.body.length); });
  };
  const title = init.mode === "new" ? "New mail" : init.mode === "forward" ? "Forward" : `Reply to ${init.replyName ?? to}`;
  return (
    <Dialog label={title} onClose={() => { if (!busy) void (dirty.current ? save().catch(() => {}) : Promise.resolve()).then(onClose); }} wide>
      <h2 className={s.dialogTitle}>{title}{saved && <span className={s.dim}> Draft saved {saved}</span>}</h2>
      <div className={s.form}>
        <label className={s.field}>From
          <select value={account} disabled={Boolean(draft.current)} onChange={(e) => { setAccount(e.target.value); touch(); }}>
            {accounts.filter((a) => !a.missing.includes("mail.send")).map((a) => <option key={a.id} value={a.id}>{a.address}</option>)}
          </select>
        </label>
        <label className={s.field}>To<input value={to} onChange={(e) => { setTo(e.target.value); touch(); }} data-first /></label>
        <label className={s.field}>Cc<input value={cc} onChange={(e) => { setCc(e.target.value); touch(); }} /></label>
        <label className={s.field}>Bcc<input value={bcc} onChange={(e) => { setBcc(e.target.value); touch(); }} /></label>
        <label className={s.field}>Subject<input value={subject} onChange={(e) => { setSubject(e.target.value); touch(); }} /></label>
        <textarea ref={area} className={s.write} aria-label="Message" value={body} onChange={(e) => { setBody(e.target.value); touch(); }} />
        {inserted && <p className={s.dim} role="status">Inserted: {inserted}</p>}
        {files.length > 0 && <ul className={s.plain_list}>{files.map((f, i) => (
          <li key={`${f.name}${i}`}>{f.name} <button type="button" className={s.link} onClick={() => { setFiles(files.filter((_, j) => j !== i)); touch(); }} aria-label={`Remove ${f.name}`}>Remove</button></li>
        ))}</ul>}
      </div>
      {error && <p className={s.error} role="alert">{error}</p>}
      <div className={s.actions}>
        <div className={s.left}>
          <button type="button" className={s.ghost} aria-expanded={picker} onClick={() => setPicker(!picker)}>Templates</button>
          {picker && <TemplatePicker templates={templates} onPick={insert} />}
          <label className={s.ghost}>Attach<input type="file" multiple hidden onChange={(e) => { setFiles([...files, ...Array.from(e.target.files ?? [])]); touch(); e.target.value = ""; }} /></label>
        </div>
        <button type="button" className={s.ghost} disabled={busy} onClick={() => void discard()}>Discard</button>
        <button type="button" className={s.ghost} disabled={busy} onClick={() => setLater(true)}>Send later</button>
        <button type="button" className={s.primary} disabled={busy} onClick={() => void send()}>Send</button>
      </div>
      {later && <WhenPicker kind="later" address={address} onCancel={() => setLater(false)} onPick={async (at) => {
        try { await api.schedule(account, await save(), at, localZone()); }
        catch (e) { throw new Error(words(e)); }
        onDone(`Scheduled for ${whenText(at)}`);
      }} />}
    </Dialog>
  );
}
