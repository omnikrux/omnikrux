import { useId, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure, getJson, HttpError, putJson } from "../../api/http";
import { useMe } from "../../api/session";
import { formatMemory } from "../metrics/format";
import s from "./CloudSettings.module.css";
import hub from "./HubSettings.module.css";
import settings from "./SettingsView.module.css";

interface AuditSize { records: number; bytes: number; keep_days: number; keep_source?: "environment" | "settings" | "default" }

/** The hub refuses anything else: 0 keeps for ever, otherwise at least this many days. */
export const KEEP_MIN = 90;
const KEEP_MAX = 36500;

function keptFor(days: number): string {
  return days > 0 ? `Finished records older than ${days} days are deleted once a day.` : "Records are kept for ever.";
}

/** How much the audit log holds and how long it keeps finished records (0: for ever). */
export function AuditLogSection() {
  const id = useId();
  const client = useQueryClient();
  const size = useQuery({ queryKey: ["audit-size"], queryFn: () => getJson<AuditSize>("/api/audit/size") });
  // An answer of another shape (an older hub) shows nothing rather than breaking Settings.
  const data = typeof size.data?.records === "number" ? size.data : undefined;
  const [forever, setForever] = useState<boolean | null>(null);
  const [typed, setTyped] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  // Lowering retention deletes records on the next clean up, so the first Save only asks.
  const [confirm, setConfirm] = useState<number | null>(null);
  const me = useMe().data;
  // Retention is the hub admin's; the hub refuses anyone else, so others see no form.
  const admin = !me?.user || me.grants.some(g => g.app === "omnikrux" && g.role === "admin");
  const fromEnv = data?.keep_source === "environment";
  const keepForever = forever ?? data?.keep_days === 0;
  const days = typed ?? String(data && data.keep_days > 0 ? data.keep_days : 400);

  async function save(e: React.FormEvent) {
    e.preventDefault();
    setError(null); setSaved(false);
    const n = keepForever ? 0 : Number(days);
    if (!keepForever && !(Number.isInteger(n) && n >= KEEP_MIN && n <= KEEP_MAX)) {
      setError(`Keep records for at least ${KEEP_MIN} days, or for ever.`);
      return;
    }
    const current = data?.keep_days ?? 0;
    if (n > 0 && (current === 0 || n < current) && confirm !== n) {
      setConfirm(n);
      return;
    }
    setBusy(true);
    try {
      client.setQueryData(["audit-size"], await putJson<AuditSize>("/api/audit/keep", { days: n }));
      setForever(null); setTyped(null); setConfirm(null); setSaved(true);
      void client.invalidateQueries({ queryKey: ["audit"] }); // the change is itself a record
    } catch (err) { setError(failure(err)); } finally { setBusy(false); }
  }

  // Without Auditor on OmniKrux the hub refuses the log; the card is not theirs to see.
  if (size.error instanceof HttpError && size.error.status === 403) return null;
  return <section className={settings.section} id="audit-log" aria-labelledby="audit-log-heading">
    <div className={settings.sh}><h2 id="audit-log-heading">Audit log</h2></div>
    {size.isPending && <p className={s.muted}>Loading the audit log size…</p>}
    {size.isError && <p className={s.warning} role="alert">{failure(size.error)} <button type="button" onClick={() => void size.refetch()}>Retry audit log size</button></p>}
    {data && <div className={settings.group}><div className={settings.line}>
      <span className={settings.lab}>
        {`${data.records.toLocaleString()} ${data.records === 1 ? "record" : "records"}, about ${formatMemory(data.bytes)} of text. `}
        {keptFor(data.keep_days)}
        {fromEnv && " Set by OMNIKRUX_AUDIT_KEEP_DAYS in the environment, so it cannot be changed here."}
      </span>
    </div></div>}
    {data && !fromEnv && admin && <form noValidate onSubmit={save} onChange={() => { setError(null); setConfirm(null); }} className={`${settings.group} ${settings.formCard} ${hub.inline}`}>
      <fieldset className={hub.keep}>
        <legend>Keep finished records</legend>
        <label><input type="radio" name={`${id}-keep`} checked={!keepForever} onChange={() => { setForever(false); setSaved(false); }} /><span>For</span>
          <input
            type="number"
            aria-label="Days to keep finished records"
            min={KEEP_MIN}
            max={KEEP_MAX}
            value={days}
            disabled={keepForever}
            aria-invalid={error ? true : undefined}
            onChange={e => { setTyped(e.target.value); setSaved(false); }}
          /><span>days</span>
        </label>
        <label><input type="radio" name={`${id}-keep`} checked={keepForever} onChange={() => { setForever(true); setSaved(false); }} /><span>For ever</span></label>
        <small>{`At least ${KEEP_MIN} days. Open records are never deleted, and each clean up leaves a checkpoint so the chain still checks.`}</small>
      </fieldset>
      {confirm !== null && <p className={hub.err} role="status">{`Finished records older than ${confirm} days will be deleted at the next clean up. This cannot be undone.`}</p>}
      <button type="submit" className={hub.primary} disabled={busy}>{busy ? "Saving…" : confirm !== null ? `Delete older records and save` : "Save retention"}</button>
    </form>}
    {error && <p className={hub.err} role="alert">{error}</p>}
    {saved && !error && <p className={hub.sm} role="status">Retention saved.</p>}
  </section>;
}
