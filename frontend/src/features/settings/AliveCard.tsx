import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getAlive, putAlive, words } from "./api/hubAccounts";
import { SaveFooter, SettingsCard, SettingsField, SettingsSection } from "./page";
import s from "./HubSettings.module.css";

/** Settings, Channels: one outside address the hub calls every minute, so a service elsewhere can warn when OmniKrux stops. Only its host is shown. */
export function AliveCard() {
  const client = useQueryClient();
  const q = useQuery({ queryKey: ["hub", "alive"], queryFn: getAlive, retry: false, refetchInterval: 60_000 });
  const [typed, setTyped] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);

  async function send(url: string | null) {
    setError(null); setSaved(false); setBusy(true);
    try { client.setQueryData(["hub", "alive"], await putAlive(url)); setTyped(""); setSaved(true); } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }
  const d = q.data;
  return <SettingsSection id="alive" title="Who watches OmniKrux?" hint="If this server stops, it cannot warn you itself. Paste a check address from a service outside, for example a free Healthchecks project or an Uptime Kuma push monitor on another machine, reached over https. OmniKrux calls it every minute, and that service warns you when the calls stop.">
    {q.isPending && <p className={s.sm}>Loading…</p>}
    {q.isError && <p className={s.err} role="alert">{words(q.error)} <button type="button" className={s.btn} data-reads onClick={() => void q.refetch()}>Retry</button></p>}
    {d && <form data-unsaved={typed.trim() !== "" || undefined} onSubmit={e => { e.preventDefault(); if (typed.trim()) void send(typed.trim()); }} onChange={() => setError(null)}>
      <SettingsCard footer={<SaveFooter label="Save address" dirty={typed.trim() !== ""} busy={busy} done={saved && !error} problem={error} />}>
        {d.set && <p className={s.sm} role="status">{d.host ? <>Calling <span className={s.mono}>{d.host}</span> every minute.</> : "The address is saved."} {d.last_message ? `The last call failed: ${d.last_message}` : d.last_ok_at ? `Last answered at ${new Date(d.last_ok_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}.` : "Waiting for the first call."}</p>}
        <SettingsField label={d.set ? "Replace the check address" : "Check address"} hint="The whole address is kept secret: it is stored encrypted and never shown again.">
          <input className={s.mono} type="password" autoComplete="off" spellCheck={false} maxLength={500} value={typed} placeholder="https://hc-ping.com/…" aria-invalid={error ? true : undefined} onChange={e => { setTyped(e.target.value); setSaved(false); }} />
        </SettingsField>
        {d.set && <p><button type="button" className={s.btn} disabled={busy} onClick={() => void send(null)}>Remove the address</button></p>}
      </SettingsCard>
    </form>}
  </SettingsSection>;
}
