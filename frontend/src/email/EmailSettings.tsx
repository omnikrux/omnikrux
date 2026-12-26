import { useEffect, useRef, useState } from "react";
import { useNeeds } from "../api/useNeeds";
import { api, words, type MailAccount, type Template } from "./api";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Confirm } from "./Confirm";
import { ChangedNotice, GoneNotice, isChanged, isGone } from "../api/Changed";
import { SaveFooter, SettingsCard, SettingsField, SettingsPage, SettingsRow, SettingsSection } from "../features/settings/page";
import a from "../features/settings/appPages.module.css";

function SignatureEditor({ account }: { account: MailAccount }) {
  const [text, setText] = useState<string | null>(null);
  const [base, setBase] = useState("");
  const [version, setVersion] = useState<string | undefined>();
  const [refused, setRefused] = useState<unknown>(null);
  const sending = useRef(false); // a second click while a save is on its way does nothing
  const [note, setNote] = useState("");
  const [failed, setFailed] = useState(false);
  const [again, setAgain] = useState(0);
  useEffect(() => {
    let live = true;
    setFailed(false); setText(null);
    void api.signature(account.id).then((r) => { if (live) { setText(r.text); setBase(r.text); setVersion(r.version); } }, () => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [account.id, again]);
  if (failed) {
    return <SettingsCard><p className={a.note} role="alert">Could not load the signature for {account.address}. <button type="button" className={a.link} onClick={() => setAgain(again + 1)}>Try again</button></p></SettingsCard>;
  }
  if (text === null) {
    return <SettingsCard><p className={a.note}>Loading…</p></SettingsCard>;
  }
  const save = (v = version) => { if (sending.current) return; sending.current = true; setRefused(null); return api.setSignature(account.id, text, v).then((r) => { setBase(text); setVersion(r.version); setNote("Saved"); }, (e) => { if (isChanged(e)) setRefused(e); else setNote(words(e, "That did not work. Try again.")); }).finally(() => { sending.current = false; }); };
  // Reads the saved one first, so a failed read leaves the typed text in the box.
  const load = () => { void api.signature(account.id).then((r) => { setRefused(null); setText(r.text); setBase(r.text); setVersion(r.version); setNote(""); }, () => setNote("That did not work. Try again.")); };
  return (
    <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <SettingsCard footer={<SaveFooter label="Save signature" name={`Save signature for ${account.address}`} dirty={text !== base} done={note === "Saved"} problem={note && note !== "Saved" ? note : null} />}>
        <SettingsField label={`Signature for ${account.address}`} hint="Used by everyone who writes from this mailbox. Added under every message.">
          <textarea value={text} maxLength={2000} onChange={(e) => { setText(e.target.value); setNote(""); }} />
        </SettingsField>
        <ChangedNotice error={refused} onLoad={load} onKeep={() => void api.signature(account.id).then((r) => save(r.version), () => setNote("That did not work. Try again."))} />
      </SettingsCard>
    </form>
  );
}

function SendFromEditor({ account }: { account: MailAccount }) {
  const [rows, setRows] = useState<{ address: string; name: string }[] | null>(null);
  const [base, setBase] = useState("");
  const [editable, setEditable] = useState(false);
  const [version, setVersion] = useState<string | undefined>();
  const [refused, setRefused] = useState<unknown>(null);
  const [note, setNote] = useState("");
  const [failed, setFailed] = useState(false);
  const sending = useRef(false);
  const take = (r: Awaited<ReturnType<typeof api.senders>>) => { setRows(r.senders.slice(1)); setBase(JSON.stringify(r.senders.slice(1))); setEditable(r.editable); setVersion(r.version); };
  useEffect(() => {
    let live = true;
    void api.senders(account.id).then((r) => { if (live) { if (r.senders) take(r); else setFailed(true); } }, () => { if (live) setFailed(true); });
    return () => { live = false; };
  }, [account.id]);
  if (failed) return <SettingsCard><p className={a.note} role="alert">Could not load the send-from addresses for {account.address}.</p></SettingsCard>;
  if (rows === null) return <SettingsCard><p className={a.note}>Loading…</p></SettingsCard>;
  const save = (v = version) => { if (sending.current) return; sending.current = true; setRefused(null); return api.setSenders(account.id, rows.filter((r) => r.address.trim()), v).then((r) => { take(r); setNote("Saved"); }, (e) => { if (isChanged(e)) setRefused(e); else setNote(words(e, "That did not work. Try again.")); }).finally(() => { sending.current = false; }); };
  const load = () => { void api.senders(account.id).then((r) => { setRefused(null); take(r); setNote(""); }, () => setNote("That did not work. Try again.")); };
  const set = (i: number, k: "address" | "name", v: string) => { setRows(rows.map((r, j) => (j === i ? { ...r, [k]: v } : r))); setNote(""); };
  return (
    <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
      <SettingsCard footer={editable ? <SaveFooter label="Save addresses" name={`Save send-from addresses for ${account.address}`} dirty={JSON.stringify(rows) !== base} done={note === "Saved"} problem={note && note !== "Saved" ? note : null} /> : undefined}>
        <SettingsField label={`Send from, ${account.address}`} hint={account.provider === "google" ? "Read from Google. Add or remove them in Gmail." : "Your mail server decides if it lets you send from an address. Microsoft may put the main address back."}>
          <div>
            {rows.length === 0 && <p className={a.note}>Only {account.address}.</p>}
            {rows.map((r, i) => editable
              ? <div key={i}><input aria-label={`Address ${i + 1}`} value={r.address} maxLength={320} onChange={(e) => set(i, "address", e.target.value)} /> <input aria-label={`Name ${i + 1}`} value={r.name} maxLength={100} onChange={(e) => set(i, "name", e.target.value)} /> <button type="button" aria-label={`Remove address ${i + 1}`} className={a.link} onClick={() => { setRows(rows.filter((_, j) => j !== i)); setNote(""); }}>Remove</button></div>
              : <p key={i} className={a.note}>{r.name ? `${r.name} <${r.address}>` : r.address}</p>)}
            {editable && rows.length < 19 && <button type="button" aria-label="Add an address" className={a.link} onClick={() => setRows([...rows, { address: "", name: "" }])}>Add an address</button>}
          </div>
        </SettingsField>
        <ChangedNotice error={refused} onLoad={load} onKeep={() => void api.senders(account.id).then((r) => save(r.version), () => setNote("That did not work. Try again."))} />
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
  const [refused, setRefused] = useState<unknown>(null);
  const [name, setName] = useState("");
  const [shortcut, setShortcut] = useState("/");
  const [body, setBody] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [removing, setRemoving] = useState<Template | null>(null);
  const needs = useNeeds("email", "admin", "Email");  // why templates cannot be changed, or null
  const [open, setOpen] = useState(false);  // the form is only there while a template is added or changed
  const newBtn = useRef<HTMLButtonElement>(null);
  const sending = useRef(false); // a second click while a save is on its way does nothing
  const edit = (t: Template | null) => { setRefused(null); setEditing(t); setName(t?.name ?? ""); setShortcut(t?.shortcut ?? "/"); setBody(t?.body ?? ""); setError(null); };
  const close = () => { edit(null); setOpen(false); window.setTimeout(() => newBtn.current?.focus(), 0); };
  const live = editing ? templates.find((t) => t.id === editing.id) : undefined;
  const gone = !!editing && templatesQ.isSuccess && !live;  // someone else deleted it; the typed text stays
  const save = async (version = editing?.version) => {
    if (!/^\/[a-z0-9-]{1,20}$/.test(shortcut)) { setError("That shortcut does not follow the rule above."); return; }
    if (sending.current) return;
    sending.current = true;
    setRefused(null);
    try {
      const fields = { name, shortcut, body };
      if (editing) await api.changeTemplate(editing.id, { ...fields, version }); else await api.addTemplate(fields);
      close(); onChanged();
    } catch (e) {
      if (isChanged(e) || isGone(e)) { setRefused(e); onChanged(); } else setError(words(e));
    } finally { sending.current = false; }
  };
  const remove = async (t: Template) => {
    setRemoving(null);
    try { await api.removeTemplate(t.id); if (editing?.id === t.id) close(); onChanged(); } catch (e) { setError(words(e)); }
  };
  return (
    <SettingsPage title="Email" hint="Reply templates and signatures for your mail.">
      <SettingsSection title="Reply templates" hint="Text you insert from the writing box by typing its shortcut.">
        <SettingsCard padded={false}>
          {templatesQ.isError && <p className={a.note} role="alert" style={{ padding: "14px 18px" }}>Could not load your templates. <button type="button" className={a.link} onClick={() => void templatesQ.refetch()}>Try again</button></p>}
          {templatesQ.isPending && <p className={a.note} style={{ padding: "14px 18px" }}>Loading…</p>}
          {templates.length === 0 && templatesQ.isSuccess && <p className={a.note} style={{ padding: "14px 18px" }}>No templates yet. Choose New template, then insert it from the writing box.</p>}
          {templates.map((t) => (
            <SettingsRow key={t.id} title={t.name} hint={t.shortcut}>
              <button type="button" aria-label={`Edit ${t.name}`} disabled={!!needs} title={needs ?? undefined} onClick={() => { edit(t); setOpen(true); }}>Edit</button>
              <button type="button" aria-label={`Remove ${t.name}`} disabled={!!needs} title={needs ?? undefined} onClick={() => setRemoving(t)}>Remove</button>
            </SettingsRow>
          ))}
        </SettingsCard>
        {!open && <div>
          <button type="button" ref={newBtn} disabled={!!needs} title={needs ?? undefined} onClick={() => { edit(null); setOpen(true); }}>New template</button>
          {needs && <p className={a.note}>{needs}</p>}
        </div>}
        {open && <form onSubmit={(e) => { e.preventDefault(); void save(); }}>
          <SettingsCard footer={<>
            <button type="button" onClick={close}>Cancel</button>
            <SaveFooter label={editing ? "Save template" : "Add template"} dirty={!!name.trim() && !gone} problem={error} />
          </>}>
            <p className={a.subtitle}>{editing ? `Edit ${editing.name}` : "New template"}</p>
            <ChangedNotice error={refused} reread={() => client.refetchQueries({ queryKey: ["email", "templates"] }, { throwOnError: true })} ready={!!live}
              onLoad={() => { if (live) { edit(live); } }} onKeep={() => { if (live) void save(live.version); }} />
            <GoneNotice on={gone || isGone(refused)} onClose={close} />
            <SettingsField label="Template name"><input aria-label="Template name" value={name} maxLength={80} onChange={(e) => setName(e.target.value)} data-first /></SettingsField>
            <SettingsField label="Shortcut" hint={<span id="shortcut-rule">Starts with / and then 1 to 20 letters, digits or dashes, for example /thanks.</span>}>
              <input aria-label="Shortcut" aria-describedby="shortcut-rule" value={shortcut} maxLength={21} onChange={(e) => setShortcut(e.target.value)} />
            </SettingsField>
            <SettingsField label="Text"><textarea aria-label="Template text" value={body} maxLength={5000} onChange={(e) => setBody(e.target.value)} /></SettingsField>
          </SettingsCard>
        </form>}
      </SettingsSection>
      {removing && <Confirm title="Remove template?" text={`The template ${removing.name} is deleted.`} action="Remove template" onYes={() => void remove(removing)} onNo={() => setRemoving(null)} />}
      {accountsQ.isSuccess && <SettingsSection title="Signatures" hint="One per mail account.">
        {accounts.length === 0 && <SettingsCard><p className={a.note}>Signatures belong to an account. Connect one first, then write its signature here.</p></SettingsCard>}
        {accounts.map((acc) => <SignatureEditor key={acc.id} account={acc} />)}
      </SettingsSection>}
      {accountsQ.isSuccess && accounts.length > 0 && <SettingsSection title="Send from" hint="Other addresses a mailbox can send from. Whoever writes from the mailbox can pick one.">
        {accounts.map((acc) => <SendFromEditor key={acc.id} account={acc} />)}
      </SettingsSection>}
    </SettingsPage>
  );
}
