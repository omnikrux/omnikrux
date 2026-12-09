import { useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure, getJson, postJson, putJson } from "../api/http";
import { useNow } from "../hooks/useNow";
import { ago } from "./api";
import { useEnvironments } from "./build/api";
import shared from "./Infra.module.css";

export interface DriftSettings { hours: 0 | 1 | 6 | 12 | 24; checked_at: string | null; next_at: string | null; checking: boolean }
const URL = "/api/infra/drift/settings";
const KEY = ["infra", "drift-settings"];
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
  const client = useQueryClient();
  const now = useNow(30_000);
  const q = useQuery({ queryKey: KEY, queryFn: () => getJson<DriftSettings>(URL), refetchInterval: d => d.state.data?.checking ? 5_000 : 30_000 });
  const [note, setNote] = useState("");
  async function save(run: () => Promise<DriftSettings>, done: string) {
    setNote("");
    try { client.setQueryData(KEY, await run()); setNote(done); } catch (e) { setNote(failure(e)); }
  }
  const s = q.data;
  const none = useEnvironments().data?.environments.length === 0;
  return <section aria-labelledby="cloud-drift" style={{ maxWidth: "70ch", lineHeight: 1.5 }}>
    <h2 id="cloud-drift" style={{ margin: "0 0 8px", fontSize: 18, fontWeight: 600 }}>Drift check</h2>
    <p>OmniKrux compares every environment written or applied in Build with the cloud, by planning only. It never applies anything. When the cloud no longer matches the code, the environment shows Drifted and the bell tells you once.</p>
    {q.isPending && <p className={shared.hint} role="status">Loading…</p>}
    {q.isError && <p className={shared.alert} data-tone="bad" role="alert"><span>{failure(q.error)}</span></p>}
    {s && <>
      <label htmlFor="cloud-drift-every" style={{ display: "block", fontWeight: 600, margin: "12px 0 4px" }}>Check</label>
      <select id="cloud-drift-every" className={shared.field} style={{ maxWidth: 240 }} value={s.hours}
        onChange={e => void save(() => putJson<DriftSettings>(URL, { hours: Number(e.target.value) }), "Saved")}>
        {EVERY.map(o => <option key={o.hours} value={o.hours}>{o.label}</option>)}
      </select>
      <p>{none ? "No environments to check yet. Make one in Build." : `${s.checked_at ? `Last check ${ago(s.checked_at, now)}.` : "Not checked yet."} ${nextText(s, now)}`}</p>
      {/* aria-disabled keeps the focus on the button while a check runs. */}
      <button type="button" className={shared.btn} aria-disabled={s.checking || none} onClick={() => { if (!s.checking && !none) void save(() => postJson<DriftSettings>("/api/infra/drift/check"), ""); }}>Check now</button>
    </>}
    <p role="status">{s?.checking ? "Checking every environment now. Build shows the results." : note}</p>
  </section>;
}
