import { useId, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure, getJson, HttpError, putJson } from "../../api/http";
import { useMe } from "../../api/session";

import s from "./CloudSettings.module.css";
import hub from "./HubSettings.module.css";
import { SettingsCard, SettingsPage, SettingsSection } from "./page";

interface AuditSize { records: number; bytes: number; keep_days: number; keep_source?: "environment" | "settings" | "default" }

/** The hub refuses anything else: 0 keeps for ever, otherwise at least this many days. */
export const KEEP_MIN = 90;
const KEEP_MAX = 36500;

function keptFor(days: number): string {
  return days > 0 ? `Finished records older than ${days} days are deleted once a day.` : "Records are kept for ever.";
}

/** Plain units: KB, MB, GB (not the Kubernetes Ki, Mi, Gi). */
function sizeWords(bytes: number): string {
  const units = ["bytes", "KB", "MB", "GB", "TB"];
  let n = bytes, at = 0;
  while (n >= 1024 && at < units.length - 1) { n /= 1024; at++; }
  return `${at === 0 ? n : n >= 10 ? Math.round(n) : Math.round(n * 10) / 10} ${units[at]}`;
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
      setError(`Enter a whole number of days between ${KEEP_MIN} and ${KEEP_MAX.toLocaleString()}, or choose for ever.`);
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
  const dirty = typed !== null || forever !== null;
  return <div id="audit-log"><SettingsPage title="Audit log" hint="A tamper-evident record of what people and apps did in OmniKrux.">
    {size.isPending && <p className={s.muted}>Loading the audit log size…</p>}
    {size.isError && <p className={s.warning} role="alert">{failure(size.error)} <button type="button" onClick={() => void size.refetch()}>Retry audit log size</button></p>}
    {data && <SettingsSection title="Size"><SettingsCard>
      <p role="status" style={{ margin: 0 }}>
        {`${data.records.toLocaleString()} ${data.records === 1 ? "record" : "records"}, about ${sizeWords(data.bytes)} of text. `}
        {keptFor(data.keep_days)}
        {fromEnv && " Set by OMNIKRUX_AUDIT_KEEP_DAYS in the environment, so it cannot be changed here."}
      </p>
    </SettingsCard></SettingsSection>}
    {data && !fromEnv && admin && <SettingsSection title="Retention"><form noValidate onSubmit={save} onChange={() => { setError(null); setConfirm(null); }}>
      <SettingsCard footer={<>
        {error ? <span role="alert" className={hub.err}>{error}</span> : confirm !== null ? <span className={hub.err} role="status">{`Finished records older than ${confirm} days will be deleted at the next clean up. This cannot be undone.`}</span> : saved ? <span role="status">Retention saved.</span> : <span />}
        <button type="submit" className={hub.primary} disabled={busy || (!dirty && confirm === null)}>{busy ? "Saving…" : confirm !== null ? `Delete older records and save` : "Save retention"}</button>
      </>}>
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
      </SettingsCard>
    </form></SettingsSection>}
  </SettingsPage></div>;
}
