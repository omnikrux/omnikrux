import { Coverage } from "../design/Coverage";
import { useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure, getJson, postJson, putJson } from "../api/http";
import { useCan } from "../api/useCan";
import { useNow } from "../hooks/useNow";
import { useCloudAccounts } from "../api/useCloud";
import { ago, PROVIDERS } from "./api";
import { useEnvironments } from "./build/api";
import AccountPlaces from "./places/AccountPlaces";
import { addRule, removeRule, restoreRules, RULES_KEY, useRules, type Rule } from "./drift/api";
import Toast from "./drift/Toast";
import { SettingsCard, SettingsPage, SettingsRow, SettingsSection } from "../features/settings/page";
import a from "../features/settings/appPages.module.css";
import shared from "./Infra.module.css";
import { madeBy } from "../features/people/OwnerPicker";

export interface DriftSettings {
  hours: 0 | 1 | 6 | 12 | 24; checked_at: string | null; next_at: string | null; checking: boolean;
  watch: boolean; watched_at: string | null; watch_accounts: number; watch_problems: { account_id: string; message: string }[];
}
export const DRIFT_URL = "/api/infra/drift/settings";
export const DRIFT_KEY = ["infra", "drift-settings"];
export const EVERY: { hours: DriftSettings["hours"]; label: string }[] = [
  { hours: 0, label: "Off" }, { hours: 1, label: "Every hour" }, { hours: 6, label: "Every 6 hours" }, { hours: 12, label: "Every 12 hours" }, { hours: 24, label: "Every 24 hours" },
];

/** When the next check runs, in words: soon, in some minutes or hours, or never. */
export function nextText(s: DriftSettings, now: Date): string {
  if (s.checking) return "Checking now.";
  if (!s.next_at) return "Automatic checks are off.";
  const mins = Math.round((new Date(s.next_at).getTime() - now.getTime()) / 60_000);
  if (mins <= 1) return "Next check within a minute.";
  return mins < 90 ? `Next check in ${mins} minutes.` : `Next check in about ${Math.round(mins / 60)} hours.`;
}

/** Cloud's tab in Settings: how often OmniKrux compares each environment with the cloud. */
export function CloudSettings() {
  // Everything here is about whole accounts, so a grant for one environment reads none of it.
  return useCan("infra", "viewer") ? <AllSettings /> : <SettingsPage title="Cloud" hint="Your access is for single environments, so Cloud has no settings for you." />;
}

function AllSettings() {
  // Cloud accounts is its own Settings page, shown only to these people.
  const seesAccounts = useCan("omnikrux", "viewer");
  const operator = useCan("infra", "operator");
  const admin = useCan("infra", "admin");
  const client = useQueryClient();
  const now = useNow(30_000);
  const q = useQuery({ queryKey: DRIFT_KEY, queryFn: () => getJson<DriftSettings>(DRIFT_URL), refetchInterval: d => d.state.data?.checking ? 5_000 : 30_000 });
  const [note, setNote] = useState("");
  async function save(run: () => Promise<DriftSettings>, done: string) {
    setNote("");
    try { client.setQueryData(DRIFT_KEY, await run()); setNote(done); } catch (e) { setNote(failure(e)); }
  }
  // The switch moves at once; if the server refuses, it goes back and the line says why.
  async function watchNow(watch: boolean) {
    const before = client.getQueryData<DriftSettings>(DRIFT_KEY);
    if (before) client.setQueryData(DRIFT_KEY, { ...before, watch });
    setNote("");
    try { client.setQueryData(DRIFT_KEY, await putJson<DriftSettings>(DRIFT_URL, { watch })); setNote("Saved"); }
    catch (e) { if (before) client.setQueryData(DRIFT_KEY, before); setNote(`The switch went back. ${failure(e)}`); }
  }
  const s = q.data;
  const none = useEnvironments().data?.environments.length === 0;
  const accounts = useCloudAccounts(seesAccounts && !!s?.watch_problems.length).data;
  const nameOf = (id: string) => accounts?.find(a => a.id === id)?.name ?? id;
  const status = <p className={`${a.note} ${a.live} ${a.padded}`} role="status">{s?.checking ? "Checking every environment now. Build shows the results." : note === "Saved" ? <span key="s" className="okx-saved">Saved</span> : note}</p>;
  return <SettingsPage title="Cloud" hint="How OmniKrux keeps watch on your clouds." action={seesAccounts ? <a className={a.go} href="#/settings/cloud-accounts">Open Cloud accounts</a> : undefined}>
    <SettingsSection title="Drift check" hint="OmniKrux compares every environment written or applied in Build with the cloud, by planning only. It never applies anything. When the cloud no longer matches the code, the environment shows Drifted and the bell tells you once.">
      <SettingsCard padded={false}>
        {q.isPending && <p className={a.note} role="status" style={{ padding: "14px 18px" }}>Loading…</p>}
        {q.isError && <p className={shared.alert} data-tone="bad" role="alert" style={{ margin: 12 }}><span>{failure(q.error)}</span></p>}
        {s && <>
          <SettingsRow title="Check" hint={none ? "No environments to check yet. Make one in Build." : `${s.checked_at ? `Last check ${ago(s.checked_at, now)}.` : "Not checked yet."} ${nextText(s, now)}`}>
            <select id="cloud-drift-every" className={shared.field} style={{ width: 160 }} aria-label="Check" value={s.hours} disabled={!admin}
              onChange={e => void save(() => putJson<DriftSettings>(DRIFT_URL, { hours: Number(e.target.value) }), "Saved")}>
              {EVERY.map(o => <option key={o.hours} value={o.hours}>{o.label}</option>)}
            </select>
            {/* aria-disabled keeps the focus on the button while a check runs. */}
            {operator && <button type="button" className={shared.btn} aria-disabled={s.checking || none} onClick={() => { if (!s.checking && !none) void save(() => postJson<DriftSettings>("/api/infra/drift/check"), ""); }}>Check now</button>}
          </SettingsRow>
          <SettingsRow title="Watch the activity log for changes" hint="Every 5 minutes OmniKrux reads the changes made in AWS CloudTrail and the Azure Activity Log, and checks only the environments they touch.">
            <input type="checkbox" role="switch" className="okx-switch" aria-label="Watch the activity log for changes" checked={s.watch} disabled={!admin}
              onChange={e => void watchNow(e.target.checked)} />
          </SettingsRow>
          {s.watch && <div style={{ padding: "4px 18px 14px", borderTop: "1px solid var(--okx-border)" }}>
            {!s.watched_at ? <p className={a.note}>Not read yet.</p> : !s.watch_accounts ? <p className={a.note}>No account has an activity log to read for these environments.</p>
              : <Coverage total={s.watch_accounts} noun="account" when={ago(s.watched_at, now)}
                gaps={s.watch_problems.map(p => ({ name: nameOf(p.account_id), kind: "failed", why: p.message, href: seesAccounts ? "#/settings/cloud-accounts" : undefined }))} />}
          </div>}
        </>}
        {status}
      </SettingsCard>
    </SettingsSection>
    <ExpectedChanges />
    <SettingsSection title="Logins and code" hint="For each cloud account: which login makes changes, and whether OmniKrux also keeps its code in your Git.">
      <AccountPlaces />
    </SettingsSection>
  </SettingsPage>;
}

/** The kinds of change that never ask for a decision. */
function ExpectedChanges() {
  const operator = useCan("infra", "operator");
  const client = useQueryClient();
  const q = useRules();
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const heading = useRef<HTMLDivElement>(null);
  const [removed, setRemoved] = useState<Rule | null>(null);
  async function run(change: () => Promise<unknown>, done: string) {
    setBusy(true);
    setNote("");
    try {
      await change();
      setNote(done);
      // What a rule hides or lists again shows on the Drift page and on the environments.
      for (const key of [["infra", "drift-decisions"], ["infra", "environments"]]) void client.invalidateQueries({ queryKey: key });
      await client.invalidateQueries({ queryKey: RULES_KEY });
      heading.current?.focus();
      return true;
    } catch (e) { setNote(failure(e)); return false; } finally { setBusy(false); }
  }
  const remove = async (rule: Rule) => {
    setRemoved(null);
    if (await run(() => removeRule(rule.id), "")) setRemoved(rule);
  };
  const rules = q.data?.items;
  return <SettingsSection title="Expected changes" hint="Changes of these kinds are normal, so the Drift page hides them and they do not mark an environment as drifted. Removing a rule lists the changes it hid again.">
    <div ref={heading} role="group" aria-label="Expected changes" tabIndex={-1} style={{ outline: "none" }}>
    <SettingsCard padded={false} footer={operator && rules ? <>
      <span className={a.note} role="status" style={{ marginRight: "auto" }}>{note}</span>
      <button type="button" className={shared.btn} disabled={busy} onClick={() => void run(restoreRules, "Built-in rules restored")}>Restore built-in rules</button>
    </> : undefined}>
      {q.isPending && <p className={a.note} role="status" style={{ padding: "14px 18px" }}>Loading…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert" style={{ margin: 12 }}><span>{failure(q.error)}</span><button type="button" className={shared.btn} onClick={() => void q.refetch()}>Try again</button></p>}
      {rules && rules.length === 0 && <p className={a.note} style={{ padding: "14px 18px" }}>No rules. Add one from a card on the Drift page.</p>}
      {rules && rules.length > 0 && <div className={`${shared.scrollX} ${a.flush}`}><table className={`${shared.table} ${a.stackRows}`}>
        <thead><tr><th scope="col">Cloud</th><th scope="col">Resource type</th><th scope="col">Field</th><th scope="col">Added</th>{operator && <th scope="col"><span className={shared.sr}>Remove</span></th>}</tr></thead>
        <tbody>{rules.map(r => <tr key={r.id}>
          <td data-label="Cloud">{PROVIDERS.find(p => p.id === r.provider)?.label ?? r.provider}</td><td data-label="Resource type" className={shared.wrap}>{r.resource_type}</td><td data-label="Field" className={shared.wrap}>{r.field}</td>
          <td data-label="Added">{r.source === "builtin" ? "Built in" : `${r.created_by ? madeBy(r.created_by) : "Someone"}, ${new Date(r.created_at).toLocaleDateString()}`}</td>
          {operator && <td><button type="button" className={`${shared.btn} ${shared.btnSm}`} disabled={busy} style={{ whiteSpace: "nowrap" }} aria-label={`Remove ${r.resource_type} ${r.field}`} onClick={() => void remove(r)}>Remove</button></td>}
        </tr>)}</tbody>
      </table></div>}
    </SettingsCard>
    </div>
    {!(operator && rules) && note && <p className={a.note} role="status">{note}</p>}
    {removed && <Toast text={`Removed the rule for ${removed.resource_type}, ${removed.field}.`} onClose={() => setRemoved(null)}
      onUndo={() => { setRemoved(null); void run(() => addRule(removed), "Rule restored"); }} />}
  </SettingsSection>;
}
