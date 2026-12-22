import { useId, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getAddress, putAddress, words } from "./api/hubAccounts";
import { HelpTip } from "../chrome/HelpTip";
import settings from "./SettingsView.module.css";
import s from "./HubSettings.module.css";

const ADDRESS_LIMIT = 300; // the hub refuses longer ones
export const HTTPS_WORDS = "Use https:// for any address other than localhost.";

/** Settings, Public address: where sign-in providers send people back to, so it must be reachable from their browser. */
export function AddressSection() {
  const id = useId();
  const client = useQueryClient();
  const q = useQuery({ queryKey: ["hub", "address"], queryFn: getAddress, retry: false });
  const [typed, setValue] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const value = typed ?? q.data?.address ?? "";

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setError(null); setSaved(false);
    if (value.trim().length > ADDRESS_LIMIT) { setError(`That address is too long. It can have at most ${ADDRESS_LIMIT} characters.`); return; }
    setBusy(true);
    try {
      const next = await putAddress(value.trim() || null);
      client.setQueryData(["hub", "address"], next);
      void client.invalidateQueries({ queryKey: ["hub", "oauth-clients"] });
      setValue(null); // show what the hub kept (trimmed, lower case host)
      setSaved(true);
    } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }

  return <section className={settings.section} id="address" aria-labelledby={`${id}-h`}>
    <div className={settings.sh}><h2 id={`${id}-h`}>Public address</h2><HelpTip label="About the public address">The address sign-in providers send people back to. Leave it empty to use the address this browser used.</HelpTip></div>
    {q.isPending && <p className={s.sm}>Loading the address…</p>}
    {q.isError && <p className={s.err} role="alert">{words(q.error)} <button type="button" className={s.btn} data-reads onClick={() => void q.refetch()}>Retry address</button></p>}
    {q.data && <form data-unsaved={typed !== null && typed.trim() !== (q.data.address ?? "") || undefined} onSubmit={save} onChange={() => setError(null)} className={`${settings.group} ${settings.formCard} ${s.inline}`}>
      <label className={s.field}>Public address
        <input className={s.mono} value={value} aria-invalid={error ? true : undefined} placeholder={q.data.effective} onChange={e => { setValue(e.target.value); setSaved(false); }} spellCheck={false} />
        <small>In use now: <span className={s.mono}>{q.data.effective}</span></small>
      </label>
      <button type="submit" className={s.primary} disabled={busy}>{busy ? "Saving…" : "Save address"}</button>
    </form>}
    {q.data?.needs_https && <p className={s.note} role="alert">{HTTPS_WORDS}</p>}
    {error && <p className={s.err} role="alert">{error}</p>}
    {saved && !error && <p className={s.sm} role="status">Address saved.</p>}
  </section>;
}
