import type { CSSProperties, ReactNode } from "react";
import { isFreezeWin, KIND_NAMES } from "../api/kinds";
import { useEvents, useOncall, useWindows } from "../api/hooks";
import styles from "../Calendar.module.css";
import { onCallOnDay, segments } from "../rota/oncall";
import type { CalendarOut } from "../api/types";
import { addDays, fromZoned, placeEvent, zonedParts } from "../time";
import { distinctColours } from "../colours";
import { hhmm } from "../views/items";

const clock = (m: number) => `${String(Math.floor(m / 60) % 24).padStart(2, "0")}:${String(m % 60).padStart(2, "0")}`;
const dayStart = (day: string, zone: string) => { const [y, m, d] = day.split("-").map(Number); return fromZoned(y, m, d, 0, 0, zone); };

interface Row { at: number; tone: "event" | "warn" | "call" | "draft"; text: ReactNode; colour?: string | null }

/**
 * The day an event is being planned for: what is already on it, the new event drawn in at its time, and a
 * warning for every freeze, maintenance window or on-call change it runs into. Nothing here blocks saving.
 * A list that could not be read is said so, never counted as "no overlap".
 */
interface Props { day: string; from: number | null; to: number | null; title: string; allDay: boolean; zone: string; selfKey?: string; /** False when nothing can be saved: the day is shown without the draft or an overlap line. */ draft?: boolean; calendars?: CalendarOut[] }

export default function DayPreview(props: Props) {
  return /^\d{4}-\d{2}-\d{2}$/.test(props.day) && !Number.isNaN(Date.parse(props.day))
    ? <Day {...props} />
    : <aside className={styles.dayPreview} aria-label="That day"><p className={styles.hint}>Pick a start date to see that day.</p></aside>;
}

function Day({ day, from, to, title, allDay, zone, selfKey, draft = true, calendars = [] }: Props) {
  const valid = draft && from !== null && to !== null && to > from;
  // The draft may cover several days (all day, or past midnight): freezes, maintenance and on call are checked on each, up to a month.
  const last = (() => {
    if (!valid) return day;
    const p = zonedParts(new Date(to - 1), zone);
    const d = `${p.y}-${String(p.m).padStart(2, "0")}-${String(p.d).padStart(2, "0")}`;
    return d < day ? day : d > addDays(day, 31) ? addDays(day, 31) : d;
  })();
  const events = useEvents(dayStart(day, zone).toISOString(), dayStart(addDays(day, 1), zone).toISOString());
  const windows = useWindows(day, last);
  const rota = useOncall(addDays(day, -1), addDays(last, 2));
  const heading = new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });
  const colours = distinctColours(calendars);
  const rows: Row[] = [];
  const warns: string[] = [];
  const unread = [events.isError && "events", windows.isError && "freezes and maintenance", rota.isError && "on call"].filter(Boolean) as string[];
  const loading = events.isPending || windows.isPending || rota.isPending;

  for (const e of events.data?.events ?? []) {
    if (e.key === selfKey || e.status === "declined" || e.status === "cancelled") continue;
    for (const p of placeEvent(e, zone)) if (p.day === day) rows.push({ at: e.all_day ? -1 : p.top, tone: "event", colour: colours[e.calendar], text: <>{e.all_day ? "All day" : hhmm(new Date(e.start), zone)} {e.title}</> });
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

  if (valid) {
    const top = allDay ? -1 : Math.max(0, Math.round((from - dayStart(day, zone).getTime()) / 60_000));
    rows.push({ at: top, tone: "draft", text: <>{allDay ? "All day" : `${hhmm(new Date(from), zone)} to ${hhmm(new Date(to), zone)}`} <b>{title.trim() || "New event"}</b></> });
    for (const w of windows.data ?? []) {
      if (isFreezeWin(w)) { if (w.start_date <= last && day <= w.end_date) warns.push(`Falls in ${w.title}, a ${KIND_NAMES[w.kind].toLowerCase()}.`); }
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
      {calendars.filter(c => c.state !== "ok").map(c => <p key={c.key} className={styles.overlap} data-tone="bad">{c.name} {c.state === "unreachable" ? "can't be reached" : "needs a new sign in"}, so its events aren't listed.</p>)}
      {loading && rows.length === 0 && <p className={styles.hint}>Loading the day...</p>}
      <ul>{rows.map((r, i) => <li key={i} data-tone={r.tone} style={r.colour ? ({ "--c": r.colour } as CSSProperties) : undefined}>{r.text}</li>)}</ul>
      {rows.length === 0 && !loading && <p className={styles.hint}>Nothing else is planned.</p>}
      <div className={styles.previewNotes} role="status">
        {warns.map(w => <p key={w} className={styles.overlap} data-tone="warn">{w}</p>)}
        {unread.length > 0 && <p className={styles.overlap} data-tone="bad">The {unread.join(" and ")} for {last > day ? "these days" : "this day"} could not be read, so overlaps were not checked.</p>}
        {valid && !loading && warns.length === 0 && unread.length === 0 && <p className={styles.hint}>No overlap with freezes, maintenance or on-call changes.</p>}
      </div>
    </aside>
  );
}
