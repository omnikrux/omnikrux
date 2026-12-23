import { useEffect, useId, useRef, useState, type FormEvent } from "react";
import { createPortal } from "react-dom";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import type { AccountIn, CloudAccount } from "../../api/types";
import { editAccount, replaceKeys, setStateKey } from "../../api/useCloud";
import { DialogShell } from "../dock/ConfirmDialog";
import dialog from "../dock/ConfirmDialog.module.css";
import { AccountFields, accountInput, inputProblem, KeyField, REGION, SECRET_LABEL, TOKEN_HINT, type LoadedKey } from "./ConnectAccountDialog";
import { CLOUD_PROVIDERS } from "./cloudProviders";
import s from "./CloudSettings.module.css";

/** The key step: the same fields as connecting, minus regions. The old keys are not shown, the server keeps them if the new ones fail. */
function ReplaceKeys({ account, onDone }: { account: CloudAccount; onDone: () => void }) {
  const client = useQueryClient();
  const [secret, setSecret] = useState("");
  const [passphrase, setPassphrase] = useState("");
  const [loaded, setLoaded] = useState<LoadedKey | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const { provider } = account;
  const form = useRef<HTMLFormElement>(null);
  // The button that opened this section is gone: the first key field takes the focus.
  useEffect(() => { form.current?.querySelector<HTMLElement>("input")?.focus(); }, []);
  const clear = () => { setSecret(""); setPassphrase(""); setLoaded(null); };

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const body = accountInput(provider, "entered", new FormData(event.currentTarget), secret, passphrase);
    // The regions are the account's own, edited above, not part of the keys.
    const keys = (body.source === "entered" && (body.provider === "aws" || body.provider === "oci") ? { ...body, regions: account.regions }
      : provider === "hetzner" || provider === "digitalocean" || provider === "cloudflare" ? { ...body, project: account.scope }
      : provider === "proxmox" || provider === "vsphere" ? { ...body, endpoint: `https://${account.scope}` } : body) as AccountIn;
    const problem = inputProblem(keys);
    if (problem) return setError(problem);
    clear();
    setBusy(true);
    setError(null);
    try {
      await replaceKeys(client, account.id, keys);
      onDone();
    } catch (err) {
      clear();
      setError(failure(err));
    } finally {
      setBusy(false);
    }
  }

  return <form ref={form} onSubmit={submit} autoComplete="off" aria-label="Replace keys">
    <fieldset disabled={busy} className={s.fields}>
      <AccountFields provider={provider} source="entered" keysOnly />
      {provider === "gcp" || provider === "oci"
        ? <KeyField provider={provider} value={secret} loaded={loaded} onKey={(value, file) => { setSecret(value); setLoaded(file); }} />
        : <label className={s.field}>
          {SECRET_LABEL[provider]}
          <input type="password" value={secret} onChange={event => setSecret(event.currentTarget.value)} required autoComplete="off" />
          {TOKEN_HINT[provider] && <small>{TOKEN_HINT[provider]}</small>}
        </label>}
      {provider === "oci" && <label className={s.field}>
        Passphrase (optional)
        <input type="password" value={passphrase} onChange={event => setPassphrase(event.currentTarget.value)} autoComplete="off" />
      </label>}
      {provider === "digitalocean" && <p className={s.muted}>This replaces the Spaces key too: enter it again, or buckets are no longer read.</p>}
      <p className={s.muted}>The new keys are checked first. If the check fails, the current keys stay. Environments, states and snapshots stay linked to this account.</p>
    </fieldset>
    {error && <p className={dialog.error} role="alert">{error}</p>}
    <div className={dialog.actions}>
      <button type="submit" className={`${dialog.btn} ${dialog.go}`} disabled={busy}>{busy ? "Checking the new keys…" : "Replace keys"}</button>
    </div>
  </form>;
}

/** Oracle only: the Customer Secret Key the S3-compatible endpoint takes. Never shown back, only whether it is set. */
function StateKey({ account }: { account: CloudAccount }) {
  const client = useQueryClient();
  const [set, setSet] = useState(account.has_state_key);
  const [open, setOpen] = useState(!account.has_state_key);
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [said, setSaid] = useState("");
  // after Save, Remove or Replace the pressed button is gone: focus moves to what replaced it
  const [moved, setMoved] = useState(false);

  async function send(key: { access_key_id: string; secret_key: string } | null) {
    setBusy(true);
    setError(null);
    setSaid("");
    try {
      await setStateKey(client, account.id, key);
      setSet(key !== null);
      setOpen(key === null);
      setMoved(true);
      setSaid(key ? "Customer Secret Key saved." : "Customer Secret Key removed.");
    } catch (err) {
      setError(failure(err));
    } finally {
      setSecret("");
      setBusy(false);
    }
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const access = String(new FormData(event.currentTarget).get("access_key_id") ?? "").trim();
    void send({ access_key_id: access, secret_key: secret.trim() });
  }

  return <section aria-label="Customer Secret Key">
    <h3 className={dialog.title}>Customer Secret Key</h3>
    <p className={s.muted}>Needed only to keep OpenTofu state in an Oracle bucket.</p>
    {set && !open && <p className={s.muted}>The key is set. It is never shown again.</p>}
    {set && !open && <div className={dialog.actions}>
      <button type="button" className={dialog.btn} disabled={busy} onClick={() => void send(null)}>{busy ? "Removing…" : "Remove"}</button>
      <button type="button" className={dialog.btn} disabled={busy} onClick={() => { setSaid(""); setOpen(true); setMoved(true); }} autoFocus={moved && said !== ""}>Replace…</button>
    </div>}
    {open && <form onSubmit={submit} autoComplete="off" aria-label="Customer Secret Key">
      <fieldset disabled={busy} className={s.fields}>
        <label className={s.field}>
          Customer Secret Key access key
          <input name="access_key_id" autoFocus={moved} required pattern="[A-Za-z0-9]{16,128}" title="Letters and digits, as Oracle shows the access key." autoComplete="off" spellCheck={false} />
        </label>
        <label className={s.field}>
          Customer Secret Key secret
          <input type="password" value={secret} onChange={event => setSecret(event.currentTarget.value)} required minLength={16} maxLength={256} autoComplete="off" />
        </label>
      </fieldset>
      <div className={dialog.actions}>
        {set && <button type="button" className={dialog.btn} disabled={busy} onClick={() => { setSecret(""); setOpen(false); }}>Keep the current key</button>}
        <button type="submit" className={`${dialog.btn} ${dialog.go}`} disabled={busy}>{busy ? "Saving…" : "Save key"}</button>
      </div>
    </form>}
    {error && <p className={dialog.error} role="alert">{error}</p>}
    {said && <p className={s.muted} role="status">{said}</p>}
  </section>;
}

export function EditAccountDialog({ account, onClose }: { account: CloudAccount; onClose: () => void }) {
  const client = useQueryClient();
  const title = useId();
  const formId = useId();
  const first = useRef<HTMLInputElement>(null);
  const { provider } = account;
  const hasRegions = provider === "aws" || provider === "oci";
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [keys, setKeys] = useState(false);
  const [saved, setSaved] = useState("");
  const [shown, setShown] = useState(account.name);

  async function save(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (busy) return;
    const form = new FormData(event.currentTarget);
    const name = String(form.get("name") ?? "").trim();
    const regions = String(form.get("regions") ?? "").split(",").map(r => r.trim()).filter(Boolean);
    if (!name) return setError("Give the account a name.");
    const bad = hasRegions ? regions.find(r => !REGION[provider].test(r)) : undefined;
    if (bad) return setError(`${bad} is not a region name. Use names like ${provider === "aws" ? "us-east-1" : "us-ashburn-1"}.`);
    if (hasRegions && !regions.length && account.source === "entered") return setError("Keep at least one region.");
    setBusy(true);
    setError(null);
    try {
      await editAccount(client, account.id, hasRegions ? { name, regions } : { name });
      setShown(name);
      setSaved("Saved.");
    } catch (err) {
      setError(failure(err));
    } finally {
      setBusy(false);
    }
  }

  return createPortal(<DialogShell provider={CLOUD_PROVIDERS[provider].kube} role="dialog" busy={busy} onCancel={onClose} first={first} labelledBy={title} className={s.dialog}>
    <h2 className={dialog.title} id={title}>Edit {shown}</h2>
    <form id={formId} onSubmit={save} autoComplete="off" aria-label="Edit account" onChange={() => setSaved("")}>
      <fieldset disabled={busy} className={s.fields}>
        <label className={s.field}>
          Name
          <input ref={first} name="name" required defaultValue={account.name} maxLength={80} autoComplete="off" />
        </label>
        {hasRegions && <label className={s.field}>
          Regions
          <input name="regions" defaultValue={account.regions.join(", ")} required={account.source === "entered"} autoComplete="off" spellCheck={false} />
          <small>Comma-separated, e.g. {provider === "aws" ? "us-east-1, us-west-2" : "us-ashburn-1"}</small>
        </label>}
        <p className={s.muted}>The account keeps its environments, states and snapshots.</p>
      </fieldset>
    </form>
    {account.source === "entered" && <section aria-label="Keys" className={s.keys}>
      <h3 className={dialog.title}>Keys</h3>
      {!keys ? <button type="button" className={dialog.btn} autoFocus={saved === "Keys replaced."} onClick={() => { setSaved(""); setKeys(true); }}>Replace keys…</button>
        : <ReplaceKeys account={account} onDone={() => { setKeys(false); setSaved("Keys replaced."); }} />}
    </section>}
    {provider === "oci" && <StateKey account={account} />}
    {/* Last, so Save and Close end the dialog; Save still submits the form above. */}
    {error && !keys && <p className={dialog.error} role="alert">{error}</p>}
    {saved && <p className={saved === "Saved." ? `${s.muted} okx-saved` : s.muted} role="status">{saved}</p>}
    <div className={`${dialog.actions} ${s.last}`}>
      <button type="button" className={dialog.btn} disabled={busy} onClick={onClose}>Close</button>
      <button type="submit" form={formId} className={`${dialog.btn} ${dialog.go}`} disabled={busy}>{busy ? "Saving…" : "Save"}</button>
    </div>
  </DialogShell>, document.body);
}
