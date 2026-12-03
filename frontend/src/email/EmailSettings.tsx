import { useEffect, useState } from "react";
import { api, EmailError, type MailAccount, type Template } from "./api";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import s from "./EmailApp.module.css";

const words = (e: unknown) => (e instanceof EmailError ? e.message : "That did not work. Try again.");

function SignatureEditor({ account }: { account: MailAccount }) {
  const [text, setText] = useState<string | null>(null);
  const [note, setNote] = useState("");
  useEffect(() => { void api.signature(account.id).then((r) => setText(r.text), () => setText("")); }, [account.id]);
  if (text === null) {
    return <p className={s.dim}>Loading…</p>;
  }
  return (
    <label className={s.field}>Signature for {account.address}
      <textarea value={text} maxLength={2000} onChange={(e) => { setText(e.target.value); setNote(""); }} />
      <span className={s.row}>
        <button type="button" className={s.ghost} onClick={() => api.setSignature(account.id, text).then(() => setNote("Saved"), (e) => setNote(words(e)))}>Save signature</button>
        <span className={s.dim} role="status">{note}</span>
      </span>
    </label>
  );
}

/** Email's tab in Settings: reply templates and signatures. Accounts are the hub's, in General. */
export function EmailSettings({ onOpenGeneral }: { onOpenGeneral(section?: "mail-accounts" | "channels"): void }) {
  const client = useQueryClient();
  const templatesQ = useQuery({ queryKey: ["email", "templates"], queryFn: () => api.templates(), retry: false });
  const accountsQ = useQuery({ queryKey: ["email", "accounts"], queryFn: () => api.accounts(), retry: false });
  const templates: Template[] = templatesQ.data?.templates ?? [];
  const accounts: MailAccount[] = accountsQ.data?.accounts ?? [];
  const onChanged = () => void client.invalidateQueries({ queryKey: ["email", "templates"] });
  const [editing, setEditing] = useState<Template | null>(null);
  const [name, setName] = useState("");
  const [shortcut, setShortcut] = useState("/");
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const edit = (t: Template | null) => { setEditing(t); setName(t?.name ?? ""); setShortcut(t?.shortcut ?? "/"); setBody(t?.body ?? ""); setError(null); };
  const save = async () => {
    try {
      const fields = { name, shortcut, body };
      if (editing) await api.changeTemplate(editing.id, fields); else await api.addTemplate(fields);
      edit(null); onChanged();
    } catch (e) { setError(words(e)); }
  };
  const remove = async (t: Template) => {
    try { await api.removeTemplate(t.id); onChanged(); } catch (e) { setError(words(e)); }
  };
  return (
    <div className={s.settingsTab}>
      <p className={s.dim}>Mail accounts are shared by all apps, so <button type="button" className={s.link} onClick={() => onOpenGeneral("mail-accounts")}>they are in General</button>.</p>
      <h3 className={s.section}>Reply templates</h3>
      <ul className={s.plain_list}>
        {templates.map((t) => (
          <li key={t.id} className={s.row}>
            <span>{t.name} <span className={s.dim}>{t.shortcut}</span></span>
            <button type="button" className={s.link} onClick={() => edit(t)}>Edit {t.name}</button>
            <button type="button" className={s.link} onClick={() => void remove(t)}>Remove {t.name}</button>
          </li>
        ))}
      </ul>
      <div className={s.form}>
        <label className={s.field}>Template name<input value={name} maxLength={80} onChange={(e) => setName(e.target.value)} data-first /></label>
        <label className={s.field}>Shortcut<input value={shortcut} maxLength={21} onChange={(e) => setShortcut(e.target.value)} /></label>
        <label className={s.field}>Text<textarea value={body} maxLength={5000} onChange={(e) => setBody(e.target.value)} /></label>
        <div className={s.row}>
          <button type="button" className={s.primary} disabled={!name.trim()} onClick={() => void save()}>{editing ? "Save template" : "Add template"}</button>
          {editing && <button type="button" className={s.ghost} onClick={() => edit(null)}>Cancel edit</button>}
        </div>
      </div>
      {error && <p className={s.error} role="alert">{error}</p>}
      <h3 className={s.section}>Signatures</h3>
      {accounts.map((a) => <SignatureEditor key={a.id} account={a} />)}
    </div>
  );
}
