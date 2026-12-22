import type { ReactNode } from "react";
import { isFreezeWin, KIND_NAMES } from "../api/kinds";
import { useEvents, useOncall, useWindows } from "../api/hooks";
import styles from "../Calendar.module.css";
import { onCallOnDay, segments } from "../rota/oncall";
import { addDays, fromZoned, placeEvent } from "../time";
import { hhmm } from "../views/items";

const clock = (m: number) => `${String(Math.floor(m / 60) % 24).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
const dayStart = (day: string, zone: string) => { const [y, m, d] = day.split("-").map(Number); return fromZoned(y, m, d, 0, 0, zone); };

interface Row { at: number; tone: "event" | "warn" | "call" | "draft"; text: ReactNode }

/**
 * The day an event is being planned for: what is already on it, the new event drawn in at its time, and a
 * warning for every freeze, maintenance window or on-call change it runs into. Nothing here blocks saving.
 * A list that could not be read is said so, never counted as "no overlap".
 */
export default function DayPreview({ day, from, to, title, allDay, zone, selfKey }: { day: string; from: number | null; to: number | null; title: string; allDay: boolean; zone: string; selfKey?: string }) {
  const events = useEvents(dayStart(day, zone).toISOString(), dayStart(addDays(day, 1), zone).toISOString());
  const windows = useWindows(day, day);
  const rota = useOncall(addDays(day, -1), addDays(day, 2));
  const heading = new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
  const rows: Row[] = [];
  const warns: string[] = [];
  const unread = [events.isError && "events", windows.isError && "freezes and maintenance", rota.isError && "on call"].filter(Boolean) as string[];
  const loading = events.isPending || windows.isPending || rota.isPending;

  for (const e of events.data?.events ?? []) {
    if (e.key === selfKey || e.status === "declined" || e.status === "cancelled") continue;
    for (const p of placeEvent(e, zone)) if (p.day === day) rows.push({ at: e.all_day ? -1 : p.top, tone: "event", text: <>{e.all_day ? "All day" : hhmm(new Date(e.start), zone)} {e.title}</> });
  }
  for (const w of windows.data ?? []) {
    if (isFreezeWin(w)) {
      if (w.start_date <= day && day <= w.end_date) rows.push({ at: -2, tone: "warn", text: `${KIND_NAMES[w.kind]}: ${w.title}` });
    } else {
      const parts = placeEvent({ start: w.starts_at, end: w.ends_at, all_day: false } as never, zone).filter(p => p.day === day);
      for (const p of parts) rows.push({ at: p.top, tone: "warn", text: `Maintenance ${clock(p.top)} to ${clock(p.top + p.height)}: ${w.title}` });
    }
  }
  const shifts = rota.data?.shifts;
  const who = shifts ? onCallOnDay(shifts, day, zone) : [];
  if (who.length) rows.push({ at: -3, tone: "call", text: `On call: ${who.join(", then ")}` });

  const valid = from !== null && to !== null && to > from;
  if (valid) {
    const top = allDay ? -1 : Math.max(0, Math.round((from - dayStart(day, zone).getTime()) / 60_000));
    rows.push({ at: top, tone: "draft", text: <>{allDay ? "All day" : `${hhmm(new Date(from), zone)} to ${hhmm(new Date(to), zone)}`} <b>{title.trim() || "New event"}</b></> });
    for (const w of windows.data ?? []) {
      if (isFreezeWin(w)) { if (w.start_date <= day && day <= w.end_date) warns.push(`Falls in ${w.title}, a ${KIND_NAMES[w.kind].toLowerCase()}.`); }
      else if (Date.parse(w.starts_at) < to && Date.parse(w.ends_at) > from) warns.push(`Overlaps maintenance: ${w.title}.`);
    }
    if (shifts) {
      const runs = segments(shifts, "primary", new Date(from), new Date(to));
      runs.slice(1).forEach((r, i) => { if (r.shift.name !== runs[i].shift.name) warns.push(`On call changes at ${hhmm(r.start, zone)}: ${r.shift.name} takes over.`); });
    }
  }
  rows.sort((a, b) => a.at - b.at);

  return (
    <aside className={styles.dayPreview} aria-label="That day">
      <h3>{heading}, what else is on</h3>
      {loading && rows.length === 0 && <p className={styles.hint}>Loading the day...</p>}
      <ul>{rows.map((r, i) => <li key={i} data-tone={r.tone}>{r.text}</li>)}</ul>
      {rows.length === 0 && !loading && <p className={styles.hint}>Nothing else is planned.</p>}
      <div className={styles.previewNotes} role="status">
        {warns.map(w => <p key={w} className={styles.overlap} data-tone="warn">{w}</p>)}
        {unread.length > 0 && <p className={styles.overlap} data-tone="bad">The {unread.join(" and ")} for this day could not be read, so overlaps were not checked.</p>}
        {valid && !loading && warns.length === 0 && unread.length === 0 && <p className={styles.hint}>No overlap with freezes, maintenance or on-call changes.</p>}
      </div>
    </aside>
  );
}
