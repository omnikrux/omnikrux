import { useEffect, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { getBackups, putBackups, words, type BackupPlan } from "./api/hubAccounts";
import { SaveFooter, SettingsCard, SettingsField, SettingsSection } from "./page";
import s from "./HubSettings.module.css";

const WHEN = new Intl.DateTimeFormat([], { dateStyle: "medium", timeStyle: "short" });
const ago = (iso: string | null) => (iso ? WHEN.format(new Date(iso)) : null);
const same = (a: BackupPlan, b: BackupPlan) => a.every === b.every && a.hour === b.hour && a.keep === b.keep;
const NAMES: Record<string, string> = { hub: "OmniKrux", infra: "Cloud", secops: "Security" };
const name = (app: string) => NAMES[app] ?? app.charAt(0).toUpperCase() + app.slice(1);

/** The hour in UTC and the same moment on the reader's clock, so "03:00" never has to be translated by hand. */
function hourLabel(h: number) {
  const at = new Date();
  at.setUTCHours(h, 0, 0, 0); // today's offset, so summer time is right
  const mine = at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
  return `${String(h).padStart(2, "0")}:00 UTC (${mine} your time)`;
}

/** The coming run, as the server plans it: daily, or Sunday for weekly, at the hour in UTC. */
export function nextBackup(plan: BackupPlan, now = new Date()): Date | null {
  if (plan.every === "off") return null;
  const at = new Date(now);
  at.setUTCHours(plan.hour, 0, 0, 0);
  if (plan.every === "week") at.setUTCDate(at.getUTCDate() + ((7 - at.getUTCDay()) % 7));
  while (at <= now) at.setUTCDate(at.getUTCDate() + (plan.every === "week" ? 7 : 1));
  return at;
}

/** Settings, Address and secret key: backups of the hub and of every app that keeps data, on a schedule. */
export function BackupsCard() {
  const client = useQueryClient();
  const q = useQuery({ queryKey: ["hub", "backups"], queryFn: getBackups, retry: false, refetchInterval: 60_000 });
  const [plan, setPlan] = useState<BackupPlan | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [saved, setSaved] = useState(false);
  const [busy, setBusy] = useState(false);
  const d = q.data;
  // A new version from the hub (ours saved, or somebody else's) replaces what is in the form.
  useEffect(() => { if (d) setPlan(d.plan); }, [d?.version]); // eslint-disable-line react-hooks/exhaustive-deps
  const next = d?.plan ? nextBackup(d.plan) : null; // the saved plan, in the reader's own time
  const dirty = !!d && !!plan && !same(plan, d.plan);

  async function save() {
    if (!d || !plan) return;
    setError(null); setSaved(false); setBusy(true);
    try { client.setQueryData(["hub", "backups"], await putBackups(plan, d.version)); setSaved(true); } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }
  const set = (change: Partial<BackupPlan>) => { setPlan(p => p && { ...p, ...change }); setSaved(false); setError(null); };

  return <SettingsSection id="backups" title="Backups" hint="OmniKrux can back up its own data every day or every week, and test once a month that the newest backup can be restored. The hub and each app that keeps data make their own copy, without a restart.">
    {q.isPending && <p className={s.sm}>Loading…</p>}
    {q.isError && <p className={s.err} role="alert">{words(q.error)} <button type="button" className={s.btn} data-reads onClick={() => void q.refetch()}>Retry</button></p>}
    {d && plan && <form data-unsaved={dirty || undefined} onSubmit={e => { e.preventDefault(); void save(); }}>
      <SettingsCard footer={<SaveFooter label="Save backups" dirty={dirty} busy={busy} done={saved && !error} problem={error} />}>
        <p className={s.sm}>These copies are on the same disk as the data. They help against a broken database or a bad update, not against a lost disk. The secret key is not in them: export it once and keep it somewhere safe. <a href="https://omnikrux.com/docs/user/compliance/backup-and-restore" target="_blank" rel="noopener noreferrer">How backups and restores work</a></p>
        <SettingsField label="Back up" hint={plan.every === "week" ? "Weekly backups run on Sunday." : plan.every === "off" ? "Nothing is backed up until you turn this on." : undefined}>
          <select value={plan.every} onChange={e => set({ every: e.target.value as BackupPlan["every"] })}>
            <option value="off">Off</option>
            <option value="day">Every day</option>
            <option value="week">Every week</option>
          </select>
        </SettingsField>
        {plan.every !== "off" && <SettingsField label="At">
          <select value={plan.hour} onChange={e => set({ hour: Number(e.target.value) })}>
            {Array.from({ length: 24 }, (_, h) => <option key={h} value={h}>{hourLabel(h)}</option>)}
          </select>
        </SettingsField>}
        <SettingsField label="Backups to keep" hint="Per app. Older scheduled ones are deleted after a new one is complete. Nothing else in the backups folder is touched.">
          <select value={plan.keep} disabled={plan.every === "off"} onChange={e => set({ keep: Number(e.target.value) })}>
            {Array.from({ length: 14 }, (_, i) => <option key={i + 1} value={i + 1}>{i + 1}</option>)}
          </select>
        </SettingsField>
        {next && <p className={s.sm}>Next planned backup: {WHEN.format(next)}.</p>}
        <ul className={s.sm} aria-label="Backups by app">
          {d.apps.map(a => <li key={a.app}>
            <strong>{name(a.app)}</strong>: {ago(a.last_backup) ? `last backup ${ago(a.last_backup)}` : "no backup yet"}, {ago(a.last_restore_test) ? `last restore test ${ago(a.last_restore_test)}` : "no restore test yet"}.
            {a.failed_at && d.plan.every !== "off" && <> <span role="alert">The last try failed ({ago(a.failed_at)}). {a.message}</span></>}
          </li>)}
        </ul>
      </SettingsCard>
    </form>}
  </SettingsSection>;
}
