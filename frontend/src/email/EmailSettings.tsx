import { useEffect, useState } from "react";
import { api, words, type MailAccount, type Template } from "./api";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Confirm } from "./Confirm";
import { pageStyles as ps, SaveFooter, SettingsCard, SettingsField, SettingsPage, SettingsRow, SettingsSection } from "../features/settings/page";
import a from "../features/settings/appPages.module.css";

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
    return <SettingsCard><p className={a.note} role="alert">Could not load the signature for {account.address}. <button type="button" className={a.link} onClick={() => setAgain(again + 1)}>Try again</button></p></SettingsCard>;
  }
  if (text === null) {
    return <SettingsCard><p className={a.note}>Loading…</p></SettingsCard>;
  }
  const save = () => api.setSignature(account.id, text).then(() => setNote("Saved"), (e) => setNote(words(e, "That did not work. Try again.")));
  return (
    <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <SettingsCard footer={<>
        <span className={ps.status} role="status" data-problem={note && note !== "Saved" ? "" : undefined}>{note && note !== "Saved" ? note : note ? "Saved." : ""}</span>
        <button type="submit" className={ps.save} aria-label={`Save signature for ${account.address}`}>Save signature</button>
      </>}>
        <SettingsField label={`Signature for ${account.address}`} hint="Added under every message you write from this account.">
          <textarea value={text} maxLength={2000} onChange={(e) => { setText(e.target.value); setNote(""); }} />
        </SettingsField>
      </SettingsCard>
    </form>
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
    <SettingsPage title="Email" hint="Reply templates and signatures for your mail.">
      <SettingsSection title="Reply templates" hint="Text you insert from the writing box by typing its shortcut.">
        <SettingsCard padded={false}>
          {templatesQ.isError && <p className={a.note} role="alert" style={{ padding: "14px 18px" }}>Could not load your templates. <button type="button" className={a.link} onClick={() => void templatesQ.refetch()}>Try again</button></p>}
          {templatesQ.isPending && <p className={a.note} style={{ padding: "14px 18px" }}>Loading…</p>}
          {templates.length === 0 && templatesQ.isSuccess && <p className={a.note} style={{ padding: "14px 18px" }}>No templates yet. Add one below and insert it from the writing box.</p>}
          {templates.map((t) => (
            <SettingsRow key={t.id} title={t.name} hint={t.shortcut}>
              <button type="button" aria-label={`Edit ${t.name}`} onClick={() => edit(t)}>Edit</button>
              <button type="button" aria-label={`Remove ${t.name}`} onClick={() => setRemoving(t)}>Remove</button>
            </SettingsRow>
          ))}
        </SettingsCard>
        <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <SettingsCard footer={<>
            {editing && <button type="button" onClick={() => edit(null)}>Cancel edit</button>}
            <SaveFooter label={editing ? "Save template" : "Add template"} dirty={!!name.trim()} problem={error} />
          </>}>
            <p className={a.subtitle}>{editing ? `Edit ${editing.name}` : "New template"}</p>
            <SettingsField label="Template name"><input aria-label="Template name" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} data-first /></SettingsField>
            <SettingsField label="Shortcut" hint={<span id="shortcut-rule">Starts with / and then 1 to 20 letters, digits or dashes, for example /thanks.</span>}>
              <input aria-label="Shortcut" aria-describedby="shortcut-rule" value={shortcut} maxLength={21} onChange={(e) => setShortcut(e.target.value)} />
            </SettingsField>
            <SettingsField label="Text"><textarea aria-label="Template text" value={body} maxLength={5000} onChange={(e) => setBody(e.target.value)} /></SettingsField>
          </SettingsCard>
        </form>
      </SettingsSection>
      {removing && <Confirm title="Remove template?" text={`The template ${removing.name} is deleted.`} action="Remove template" onYes={() => void remove(removing)} onNo={() => setRemoving(null)} />}
      {accountsQ.isSuccess && <SettingsSection title="Signatures" hint="One per mail account.">
        {accounts.length === 0 && <SettingsCard><p className={a.note}>Signatures belong to an account. Connect one first, then write its signature here.</p></SettingsCard>}
        {accounts.map((acc) => <SignatureEditor key={acc.id} account={acc} />)}
      </SettingsSection>}
    </SettingsPage>
  );
}
