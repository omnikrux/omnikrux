// Uptime per website and month, and the monthly mail that says the same. Time OmniKrux did not
// measure is said as such, never counted as up.

import { useState } from "react";
import { useCan } from "../../api/useCan";
import { useContactPoints } from "../alerts/api";
import { usePutReport, useReport, useSendReport, useUptime } from "./api";
import v from "../alerts/silences/Silences.module.css";
import s from "../incidents/Incidents.module.css";

const thisMonth = () => new Date().toISOString().slice(0, 7);
const nice = (m: string) => new Date(`${m}-01T00:00:00Z`).toLocaleDateString(undefined, { month: "long", year: "numeric", timeZone: "UTC" });
export function lengthWords(seconds: number): string {
  if (seconds < 60) return `${seconds} s`;
  const m = Math.round(seconds / 60);
  return m < 60 ? `${m} min` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

function MonthlyMail({ addContact }: { addContact(): void }) {
  const operator = useCan("monitoring", "operator");
  const report = useReport();
  const points = (useContactPoints().data ?? []).filter((c) => c.type === "email");
  const put = usePutReport();
  const send = useSendReport();
  const [pick, setPick] = useState<string | null>(null);
  const r = report.data;
  if (!r) return null;
  const chosen = pick ?? r.contact_point_id ?? points[0]?.id ?? "";
  const problem = put.error?.message ?? send.error?.message ?? r.last_error;
  return (
    <section className={v.note} aria-label="Monthly uptime mail">
      <h3 className={v.formTitle}>Monthly uptime mail</h3>
      <p>On the 1st, one mail with last month's uptime of every website. {r.on ? "It is on." : "It is off."}{r.last_sent && ` Last sent for ${nice(r.last_sent)}.`}</p>
      {operator && (
        <div className={v.actions}>
          <select className={v.input} style={{ width: "auto" }} aria-label="Contact point for the mail" value={chosen} onChange={(e) => setPick(e.target.value)}>
            {points.length === 0 && <option value="">No email contact point yet</option>}
            {points.map((c) => <option key={c.id} value={c.id}>{c.name}</option>)}
          </select>
          <button type="button" className={v.secondary} aria-disabled={!chosen || put.isPending || undefined} onClick={() => { if (chosen && !put.isPending) put.mutate({ on: !r.on, contact_point_id: chosen }); }}>{r.on ? "Turn off" : "Turn on"}</button>
          {r.on && <button type="button" className={v.secondary} aria-disabled={send.isPending || undefined} onClick={() => { if (!send.isPending) send.mutate(); }}>{send.isPending ? "Sending…" : "Send last month now"}</button>}
        </div>
      )}
      {operator && points.length === 0 && <p className={v.empty}>The mail goes to an email contact point. <a href="#contacts" onClick={(e) => { e.preventDefault(); addContact(); }}>Add one in Contact points</a>.</p>}
      {problem && <p className={v.formError} role="alert">{problem}</p>}
    </section>
  );
}

export function UptimeView({ back, addContact }: { back(): void; addContact(): void }) {
  const [month, setMonth] = useState(thisMonth());
  const q = useUptime(month);
  return (
    <section className={v.view} aria-label="Uptime">
      <div className={v.head} style={{ flexWrap: "wrap" }}>
        <button type="button" className={v.small} onClick={back}>Back</button>
        <h2 className={v.headTitle}>Uptime</h2>
        <span className={v.spacer} />
        <input type="month" className={v.input} style={{ width: "auto", colorScheme: "inherit" }} aria-label="Month" value={month} max={thisMonth()} onChange={(e) => { if (e.target.value) setMonth(e.target.value); }} />
      </div>
      <p className={v.empty}>Websites only; jobs call in, so there is no time to count. Counted from the day this version started measuring. Time OmniKrux was not running is not counted as up. Incidents include planned time.</p>
      {q.isError ? <p className={v.formError} role="alert">{q.error.message}</p> : !q.data ? <p className={v.empty} role="status">Loading…</p> : q.data.length === 0 ? <p className={v.empty}>No websites yet.</p> : (
        <ul className={s.rows} aria-label={`Uptime in ${nice(month)}`}>
          {q.data.map((u) => (
            <li key={u.id} className={s.row}>
              <span>{u.name}</span>
              <p className={s.meta}>
                {u.percent === null ? (u.incidents > 0 ? "Not measured" : "No data") : `${u.percent.toFixed(2)} %`}
                {u.since && `, since ${new Date(`${u.since}T00:00:00Z`).toLocaleDateString(undefined, { day: "numeric", month: "long", timeZone: "UTC" })}`}
                {u.percent !== null && u.measured_percent !== null && u.measured_percent < 100 && `, measured ${u.measured_percent.toFixed(2)} % of the time`}
                {u.down_seconds > 0 && `, down ${lengthWords(u.down_seconds)}`}
                {u.planned_seconds > 0 && `, planned ${lengthWords(u.planned_seconds)}`}
                {u.incidents > 0 && `, ${u.incidents} ${u.incidents === 1 ? "incident" : "incidents"}, longest ${lengthWords(u.longest_seconds)}`}
              </p>
            </li>
          ))}
        </ul>
      )}
      <MonthlyMail addContact={addContact} />
    </section>
  );
}
