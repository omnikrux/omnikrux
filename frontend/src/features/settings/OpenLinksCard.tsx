import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getOpenLinks, putOpenLinks, words } from "./api/hubAccounts";
import { SettingsCard, SettingsSection } from "./page";
import s from "./HubSettings.module.css";

/** Settings, Address: the one switch for links that open without sign-in (Calendar's phone feeds and shared boards). Off by default; off stops every link at once. */
export function OpenLinksCard() {
  const client = useQueryClient();
  const q = useQuery({ queryKey: ["hub", "open-links"], queryFn: getOpenLinks, retry: false });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function flip(on: boolean) {
    setError(null); setBusy(true);
    try { client.setQueryData(["hub", "open-links"], await putOpenLinks(on)); } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }
  return <SettingsSection id="open-links" title="Links without sign-in" hint="When this is on, people can add their own Calendar to their phone, and Calendar Admins can show the task board read only to someone without an account. Turning it off stops every such link at once.">
    {q.isPending && <p className={s.sm}>Loading…</p>}
    {q.isError && <p className={s.err} role="alert">{words(q.error)} <button type="button" className={s.btn} data-reads onClick={() => void q.refetch()}>Retry</button></p>}
    {q.data && <SettingsCard>
      <fieldset className={s.keep}>
        <label><input type="checkbox" checked={q.data.on} disabled={busy} onChange={e => void flip(e.target.checked)} /> Allow links without sign-in</label>
      </fieldset>
      <p className={s.sm} role="status">{q.data.on ? "On. Each link shows only what it was made for, and anyone holding it can read that." : "Off. No link opens. Links made before work again when this is turned on, so remove the ones you no longer want in Calendar first."}</p>
      {error && <p className={s.err} role="alert">{error}</p>}
    </SettingsCard>}
  </SettingsSection>;
}
