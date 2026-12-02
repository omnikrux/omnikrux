import type { CSSProperties } from "react";
import type { EventOut, RotaWeekOut, TaskOut, WindowOut } from "../api/types";
import styles from "../Calendar.module.css";
import { fromZoned, onCallAt, placeEvent, type Placed, zonedParts } from "../time";

export interface ViewData {
  zone: string;
  now: Date;
  today: string;
  events: EventOut[];
  colours: Record<string, string | null | undefined>;
  tasks: TaskOut[];
  windows: WindowOut[];
  rota: RotaWeekOut[];
  show: { tasks: boolean; windows: boolean; oncall: boolean };
  onEvent(e: EventOut): void;
  onTask(t: TaskOut): void;
  onWindow?(w: WindowOut): void;
  onPickDay?(day: string): void;
}

export const hhmm = (at: Date, zone: string) => {
  const p = zonedParts(at, zone);
  return `${String(p.h).padStart(2, "0")}:${String(p.min).padStart(2, "0")}`;
};

export const isOverdue = (t: TaskOut, today: string) => t.column !== "done" && t.due_date !== null && t.due_date < today;

export function onCallLine(d: ViewData, firstDay: string, covers: boolean): string | null {
  if (!d.show.oncall) return null;
  const [y, m, day] = firstDay.split("-").map(Number);
  const at = covers ? d.now : fromZoned(y, m, day, 12, 0, d.zone);
  const who = onCallAt(d.rota, at, d.zone);
  return who ? who.name : null;
}

function windowTouches(w: WindowOut, day: string, zone: string): boolean {
  if (w.kind === "freeze") return w.start_date <= day && day <= w.end_date;
  return placeEvent({ start: w.starts_at, end: w.ends_at, all_day: false } as EventOut, zone).some(p => p.day === day);
}

export interface DayItems { allDay: EventOut[]; timed: { event: EventOut; part: Placed }[]; tasks: TaskOut[]; freezes: WindowOut[]; maint: WindowOut[] }

export function dayItems(d: ViewData, day: string): DayItems {
  const out: DayItems = { allDay: [], timed: [], tasks: [], freezes: [], maint: [] };
  for (const event of d.events) {
    for (const part of placeEvent(event, d.zone)) {
      if (part.day !== day) continue;
      if (event.all_day) out.allDay.push(event);
      else out.timed.push({ event, part });
    }
  }
  if (d.show.tasks) out.tasks = d.tasks.filter(t => t.due_date === day);
  if (d.show.windows) for (const w of d.windows) if (windowTouches(w, day, d.zone)) (w.kind === "freeze" ? out.freezes : out.maint).push(w);
  return out;
}

const colourOf = (d: ViewData, e: EventOut): CSSProperties => ({ "--c": d.colours[e.calendar] ?? undefined } as CSSProperties);

export function EventChip({ d, e, timed }: { d: ViewData; e: EventOut; timed?: boolean }) {
  return (
    <button type="button" className={styles.item} style={colourOf(d, e)} onClick={() => d.onEvent(e)}>
      {timed && <time>{hhmm(new Date(e.start), d.zone)}</time>}
      {e.title}
    </button>
  );
}

export function TaskChip({ d, t }: { d: ViewData; t: TaskOut }) {
  const late = isOverdue(t, d.today);
  return (
    <button type="button" className={`${styles.item} ${styles.task} ${late ? styles.taskLate : ""} ${t.column === "done" ? styles.taskDone : ""}`} onClick={() => d.onTask(t)}>
      Task: {t.title}{late ? " (overdue)" : ""}
    </button>
  );
}

export function WindowChip({ d, w }: { d: ViewData; w: WindowOut }) {
  const label = w.kind === "freeze" ? `Freeze: ${w.title}` : `Maintenance: ${w.title}`;
  const cls = `${styles.item} ${w.kind === "freeze" ? styles.freeze : styles.maint}`;
  return d.onWindow ? <button type="button" className={cls} onClick={() => d.onWindow?.(w)}>{label}</button> : <span className={cls}>{label}</span>;
}

/** Everything that has no time of day, for one day. */
export function AllDayCell({ d, items }: { d: ViewData; items: DayItems }) {
  return (
    <>
      {items.freezes.map(w => <WindowChip key={w.id} d={d} w={w} />)}
      {items.allDay.map(e => <EventChip key={e.key} d={d} e={e} />)}
      {items.tasks.map(t => <TaskChip key={t.id} d={d} t={t} />)}
      {items.maint.map(w => <WindowChip key={w.id} d={d} w={w} />)}
    </>
  );
}
