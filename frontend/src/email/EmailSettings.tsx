import { useEffect, useState } from "react";
import { api, words, type MailAccount, type Template } from "./api";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Confirm } from "./Confirm";
import s from "./EmailApp.module.css";

function SignatureEditor({ account }: { account: MailAccount }) {
  const [text, setText] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [failed, setFailed] = useState(false);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    let live = true;
    setFailed(false); setText(null);
    void api.signature(account.id).then((r) => { if (live) setText(r.text); }, () => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [account.id, again]);
  if (failed) {
    return <p className={s.dim} role="alert">Could not load the signature for {account.address}. <button type="button" className={s.link} onClick={() => setAgain(again + 1)}>Try again</button></p>;
  }
  if (text === null) {
    return <p className={s.dim}>Loading…</p>;
  }
  return (
    <div className={`${s.field} ${s.card}`}>
      <label htmlFor={`sig-${account.id}`}>Signature for {account.address}</label>
      <textarea id={`sig-${account.id}`} value={text} maxLength={2000} onChange={(e) => { setText(e.target.value); setNote(""); }} />
      <span className={s.row}>
        <button type="button" className={s.ghost} aria-label={`Save signature for ${account.address}`} onClick={() => api.setSignature(account.id, text).then(() => setNote("Saved"), (e) => setNote(words(e, "That did not work. Try again.")))}>Save signature</button>
        <span className={s.dim} role="status">{note}</span>
      </span>
    </div>
  );
}

/** Email's tab in Settings: reply templates and signatures. Mail accounts are shown below them. */
export function EmailSettings() {
  const client = useQueryClient();
  const templatesQ = useQuery({ queryKey: ["email", "templates"], queryFn: () => api.templates(), retry: false });
  const accountsQ = useQuery({ queryKey: ["email", "accounts"], queryFn: () => api.accounts(), retry: false, staleTime: 0, refetchOnMount: "always" });
  const templates: Template[] = templatesQ.data?.templates ?? [];
  const accounts: MailAccount[] = accountsQ.data?.accounts ?? [];
  const onChanged = () => void client.invalidateQueries({ queryKey: ["email", "templates"] });
  const [editing, setEditing] = useState<Template | null>(null);
  const [name, setName] = useState("");
  const [shortcut, setShortcut] = useState("/");
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [removing, setRemoving] = useState<Template | null>(null);
  const edit = (t: Template | null) => { setEditing(t); setName(t?.name ?? ""); setShortcut(t?.shortcut ?? "/"); setBody(t?.body ?? ""); setError(null); };
  const save = async () => {
    if (!/^\/[a-z0-9-]{1,20}$/.test(shortcut)) { setError("A shortcut starts with / and then 1 to 20 letters, digits or dashes, for example /thanks."); return; }
    try {
      const fields = { name, shortcut, body };
      if (editing) await api.changeTemplate(editing.id, fields); else await api.addTemplate(fields);
      edit(null); onChanged();
    } catch (e) { setError(words(e)); }
  };
  const remove = async (t: Template) => {
    setRemoving(null);
    try { await api.removeTemplate(t.id); if (editing?.id === t.id) edit(null); onChanged(); } catch (e) { setError(words(e)); }
  };
  return (
    <div className={s.settingsTab}>
      <h2 className={s.sectionTitle}>Reply templates</h2>
      {templatesQ.isError && <><p role="alert">Could not load your templates.</p><button type="button" className={s.ghost} onClick={() => void templatesQ.refetch()}>Try again</button></>}
      {templates.length === 0 && templatesQ.isSuccess && <p className={s.dim}>No templates yet. Add one below and insert it from the writing box.</p>}
      <ul className={s.plain_list}>
        {templates.map((t) => (
          <li key={t.id} className={s.row}>
            <span>{t.name} <span className={s.dim}>{t.shortcut}</span></span>
            <button type="button" className={s.link} aria-label={`Edit ${t.name}`} onClick={() => edit(t)}>Edit</button>
            <button type="button" className={s.link} aria-label={`Remove ${t.name}`} onClick={() => setRemoving(t)}>Remove</button>
          </li>
        ))}
      </ul>
      <div className={`${s.form} ${s.card}`}>
        <label className={s.field}>Template name<input aria-label="Template name" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} data-first /></label>
        <label className={s.field}>Shortcut<input aria-label="Shortcut" aria-describedby="shortcut-rule" value={shortcut} maxLength={21} onChange={(e) => setShortcut(e.target.value)} /></label>
        <p id="shortcut-rule" className={s.dim}>Starts with / and then 1 to 20 letters, digits or dashes, for example /thanks.</p>
        <label className={s.field}>Text<textarea aria-label="Template text" value={body} maxLength={5000} onChange={(e) => setBody(e.target.value)} /></label>
        <div className={s.row}>
          <button type="button" className={s.primary} disabled={!name.trim()} onClick={() => void save()}>{editing ? "Save template" : "Add template"}</button>
          {editing && <button type="button" className={s.ghost} onClick={() => edit(null)}>Cancel edit</button>}
        </div>
      </div>
      {removing && <Confirm title="Remove template?" text={`The template ${removing.name} is deleted.`} action="Remove template" onYes={() => void remove(removing)} onNo={() => setRemoving(null)} />}
      {error && <p className={s.error} role="alert">{error}</p>}
      {accountsQ.isSuccess && <h2 className={s.sectionTitle}>Signatures</h2>}
      {accounts.length === 0 && accountsQ.isSuccess && <p className={s.dim}>Signatures belong to an account. Connect one first, then write its signature here.</p>}
      {accounts.map((a) => <SignatureEditor key={a.id} account={a} />)}
    </div>
  );
}
