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
  /** Calendar name by key, for views that show which calendar an event is in. */
  names: Record<string, string>;
  tasks: TaskOut[];
  windows: WindowOut[];
  rota: RotaWeekOut[];
  show: { tasks: boolean; windows: boolean; oncall: boolean };
  onEvent(e: EventOut): void;
  onTask(t: TaskOut): void;
  onWindow?(w: WindowOut): void;
  onPickDay?(day: string): void;
  /** A click on an empty hour in the week or day grid. */
  onSlot?(day: string, time: string): void;
}

export const hhmm = (at: Date, zone: string) => {
  const p = zonedParts(at, zone);
  return `${String(p.h).padStart(2, "0")}:${String(p.min).padStart(2, "0")}`;
};

export const weekdayIndex = (day: string) => (new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7;

export const isOverdue = (t: TaskOut, today: string) => t.column !== "done" && t.due_date !== null && t.due_date < today;

export function onCallLine(d: ViewData, firstDay: string, covers: boolean): string | null {
  if (!d.show.oncall) return null;
  const [y, m, day] = firstDay.split("-").map(Number);
  const at = covers ? d.now : fromZoned(y, m, day, 12, 0, d.zone);
  const who = onCallAt(d.rota, at, d.zone);
  return who ? who.name : null;
}

function windowParts(w: WindowOut, day: string, zone: string): Placed[] {
  if (w.kind === "freeze") return w.start_date <= day && day <= w.end_date ? [{ day, top: 0, height: 0 }] : [];
  return placeEvent({ start: w.starts_at, end: w.ends_at, all_day: false } as EventOut, zone).filter(p => p.day === day);
}

export interface DayItems { allDay: EventOut[]; timed: { event: EventOut; part: Placed }[]; tasks: TaskOut[]; freezes: WindowOut[]; maint: { w: WindowOut; part: Placed }[] }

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
  if (d.show.windows) for (const w of d.windows) for (const part of windowParts(w, day, d.zone)) { if (w.kind === "freeze") out.freezes.push(w); else out.maint.push({ w, part }); }
  return out;
}

const colourOf = (d: ViewData, e: EventOut): CSSProperties => ({ "--c": d.colours[e.calendar] ?? undefined } as CSSProperties);

const clock = (minutes: number) => `${String(Math.floor(minutes / 60) % 24).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;

/** `detail` adds the end time, an "All day" label and the calendar's name (the agenda has the room). */
export function EventChip({ d, e, timed, detail }: { d: ViewData; e: EventOut; timed?: boolean; detail?: boolean }) {
  const meta = detail ? `${e.all_day ? "All day" : `${hhmm(new Date(e.start), d.zone)} to ${hhmm(new Date(e.end), d.zone)}`}${d.names[e.calendar] ? `, ${d.names[e.calendar]}` : ""}` : null;
  return (
    <button type="button" className={styles.item} style={colourOf(d, e)} onClick={() => d.onEvent(e)}>
      {timed && !detail && <time>{hhmm(new Date(e.start), d.zone)}</time>}
      {e.title}
      {meta && <span className={styles.chipMeta}>{meta}</span>}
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

export function WindowChip({ d, w, at }: { d: ViewData; w: WindowOut; at?: number }) {
  const label = `${at === undefined ? "" : `${clock(at)} `}${w.kind === "freeze" ? "Freeze" : "Maintenance"}: ${w.title}`;
  const cls = `${styles.item} ${w.kind === "freeze" ? styles.freeze : styles.maint}`;
  return d.onWindow ? <button type="button" className={cls} onClick={() => d.onWindow?.(w)}>{label}</button> : <span className={cls}>{label}</span>;
}

/** The on-call name at the start of a week (Monday), for the views that have no row of their own for it. */
export function RotaNote({ d, day }: { d: ViewData; day: string }) {
  const who = onCallLine(d, day, day === d.today);
  return who ? <span className={styles.rotaNote}>On call: {who}</span> : null;
}

/** Everything that has no time of day, for one day. `grid` leaves maintenance windows out: the hour grid draws them at their time. */
export function AllDayCell({ d, items, grid, detail }: { d: ViewData; items: DayItems; grid?: boolean; detail?: boolean }) {
  return (
    <>
      {items.freezes.map(w => <WindowChip key={w.id} d={d} w={w} />)}
      {items.allDay.map(e => <EventChip key={e.key} d={d} e={e} detail={detail} />)}
      {items.tasks.map(t => <TaskChip key={t.id} d={d} t={t} />)}
      {!grid && items.maint.map(({ w, part }) => <WindowChip key={`${w.id}-${part.top}`} d={d} w={w} at={part.top} />)}
    </>
  );
}
