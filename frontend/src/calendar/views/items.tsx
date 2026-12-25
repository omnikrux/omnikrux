import type { CSSProperties, KeyboardEvent } from "react";
import { KIND_NAMES, isFreezeWin } from "../api/kinds";
import type { AwayOut, BusyAccount, EventOut, KeyDateOut, PtoOut, ShiftOut, TaskOut, WindowOut } from "../api/types";
import { APP_NAME, type WorkItem } from "../api/work";
import styles from "../Calendar.module.css";
import { PTO_NAMES, ptoTone } from "../rota/bits";
import { isFull, onCallOnDay } from "../rota/oncall";
import { clocksOf, dayOf, longDay, placeEvent, type Placed, type Resize, snapResize, snapStep, zonedParts } from "../time";

export interface ViewData {
  zone: string;
  now: Date;
  today: string;
  events: EventOut[];
  colours: Record<string, string | null | undefined>;
  /** Calendar name by key, for views that show which calendar an event is in. */
  names: Record<string, string>;
  tasks: TaskOut[];
  /** Tasks other apps gave to people, on their due day (X158). */
  work?: WorkItem[];
  onWork?(w: WorkItem): void;
  /** Dates to decide about; each shows on its own day and on the last day to act. */
  keyDates?: KeyDateOut[];
  onKeyDate?(id: string): void;
  windows: WindowOut[];
  /** True when the freezes and maintenance could not be read: the week strip then says so instead of showing none. */
  windowsFailed?: boolean;
  /** undefined when the rota could not be loaded: the views then say nothing about who is on call. */
  rota: ShiftOut[] | undefined;
  /** Everyone's approved days off: all-day blocks, shown with the rota. Only one's own say what kind they are. */
  pto?: (AwayOut | PtoOut)[];
  /** Names by person id, for whose days off they are. */
  peopleNames?: Record<string, string>;
  /** Search text: tasks and windows are matched on their title (events are filtered before they get here). */
  query: string;
  show: { events: boolean; tasks: boolean; checklists: boolean; windows: boolean; oncall: boolean };
  /** Calendars that take changes, by key: only their events can be dragged. */
  writable: Record<string, boolean>;
  /** Move or resize an event by whole days and minutes (a drag, or Alt with the arrow keys). */
  onShift?(e: EventOut, days: number, minutes: number, resize: Resize, keyboard?: boolean): void;
  onEvent(e: EventOut): void;
  onTask(t: TaskOut): void;
  onWindow?(w: WindowOut): void;
  onPickDay?(day: string): void;
  /** Colleagues switched on in the side list: their busy blocks, drawn in the day and week views only. */
  busy?: BusyAccount[];
  /** A click on an empty hour in the week or day grid. */
  onSlot?(day: string, time: string): void;
}

export const hhmm = (at: Date, zone: string) => {
  const p = zonedParts(at, zone);
  return `${String(p.h).padStart(2, "0")}:${String(p.min).padStart(2, "0")}`;
};

export const weekdayIndex = (day: string) => (new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7;

export const isOverdue = (t: TaskOut, today: string) => !t.done && t.due_date !== null && t.due_date < today;

/** Who is on call during a day, or null when the rota is hidden or nobody is. */
export function onCallLine(d: ViewData, day: string): string | null {
  if (!d.show.oncall || !d.rota) return null;
  const q = d.query.trim().toLowerCase();
  const line = onCallOnDay(d.rota, day, d.zone).join(", then ");
  return line && `on call: ${line}`.toLowerCase().includes(q) ? line : null;
}

// The zone work for an event is done once, not for every day of a month on every render.
const placed = new WeakMap<object, { zone: string; start: string; end: string; parts: Placed[] }>();
function partsOf(key: object, e: EventOut, zone: string): Placed[] {
  const hit = placed.get(key);
  if (hit && hit.zone === zone && hit.start === e.start && hit.end === e.end) return hit.parts;
  const parts = placeEvent(e, zone);
  placed.set(key, { zone, start: e.start, end: e.end, parts });
  return parts;
}

function windowParts(w: WindowOut, day: string, zone: string): Placed[] {
  if (isFreezeWin(w)) return w.start_date <= day && day <= w.end_date ? [{ day, top: 0, height: 0 }] : [];
  return partsOf(w, { start: w.starts_at, end: w.ends_at, all_day: false } as EventOut, zone).filter(p => p.day === day);
}

/** Days off as a calendar shows them. */
export interface Off { id: string; start_date: string; text: string; tone: string; note?: string; mine?: boolean }
const offOf = (d: ViewData, p: AwayOut | PtoOut): Off => (isFull(p) && p.mine
  ? { ...p, text: `PTO, ${PTO_NAMES[p.kind]}`, tone: ptoTone(p.kind) }
  : { id: p.id, start_date: p.start_date, text: `${d.peopleNames?.[p.person_id] ?? "Someone"} away`, tone: ptoTone("other") });

export interface KeyMark { id: string; text: string }

export interface DayItems { allDay: EventOut[]; timed: { event: EventOut; part: Placed }[]; tasks: TaskOut[]; work: WorkItem[]; keys: KeyMark[]; freezes: WindowOut[]; maint: { w: WindowOut; part: Placed }[]; pto: Off[]; /** Ids of the PTO that carries its name on this day: a run is named once, on its first day, on Monday, or on the first day shown. */ ptoNamed: Set<string> }

export function dayItems(d: ViewData, day: string, lead = true): DayItems {
  const out: DayItems = { allDay: [], timed: [], tasks: [], work: [], keys: [], freezes: [], maint: [], pto: [], ptoNamed: new Set() };
  for (const event of d.events) {
    for (const part of partsOf(event, event, d.zone)) {
      if (part.day !== day) continue;
      if (event.all_day) out.allDay.push(event);
      else out.timed.push({ event, part });
    }
  }
  const q = d.query.trim().toLowerCase();
  const match = (title: string) => !q || title.toLowerCase().includes(q);
  out.tasks = d.tasks.filter(t => t.due_date === day && (t.checklist ? d.show.checklists : d.show.tasks) && match(t.title));
  out.work = (d.work ?? []).filter(w => w.due === day && d.show.tasks && match(w.title));
  for (const k of d.keyDates ?? []) {
    if (k.state !== "active" || (k.date !== day && k.last_day !== day) || !match(k.name)) continue;
    out.keys.push({ id: k.id, text: k.last_day !== day ? k.name : k.date === day ? `${k.name}: decide today` : `Last day to act: ${k.name}` });
  }
  if (d.show.windows) for (const w of d.windows.filter(x => match(x.title))) for (const part of windowParts(w, day, d.zone)) { if (isFreezeWin(w)) out.freezes.push(w); else out.maint.push({ w, part }); }
  if (d.show.oncall) {
    const off = (d.pto ?? []).filter(p => p.start_date <= day && day <= p.end_date).map(p => offOf(d, p)).filter(p => match(`${p.text} ${p.note ?? ""}`));
    const others = off.filter(p => !p.mine), names = others.map(p => p.text.replace(/ away$/, "")).join(", ");
    // One chip for everyone else, last on the day: a big team's days off never push out a meeting.
    out.pto = [...off.filter(p => p.mine), ...(others.length > 1 ? [{ ...others[0], text: `${others.length} away: ${names}`, note: names }] : others)];
  }
  // By time of day, so the rest of an event that began the day before comes first.
  out.timed.sort((a, b) => a.part.top - b.part.top);
  for (const p of out.pto) if (lead || !p.mine || day === p.start_date || weekdayIndex(day) === 0) out.ptoNamed.add(p.id);
  return out;
}

/** Whether a day has anything to list. A search also counts days off and the on-call name. */
export function hasItems(d: ViewData, day: string, it = dayItems(d, day)): boolean {
  if (it.allDay.length + it.timed.length + it.tasks.length + it.work.length + it.keys.length + it.freezes.length + it.maint.length > 0) return true;
  return !!d.query.trim() && (it.pto.length > 0 || !!onCallLine(d, day));
}

export const daysBetween = (from: string, to: string) => Math.round((Date.parse(to.slice(0, 10)) - Date.parse(from.slice(0, 10))) / 86_400_000);

const colourOf = (d: ViewData, e: EventOut): CSSProperties => ({ "--c": d.colours[e.calendar] ?? undefined } as CSSProperties);

const clock = (minutes: number) => `${String(Math.floor(minutes / 60) % 24).padStart(2, "0")}:${String(minutes % 60).padStart(2, "0")}`;

const range = (d: ViewData, e: EventOut) => (e.all_day ? "All day" : `${hhmm(new Date(e.start), d.zone)} to ${hhmm(new Date(e.end), d.zone)}`);

/** `detail` adds the end time, an "All day" label and the calendar's name (the agenda has the room).
 *  `keys` lets Alt and the arrow keys move the event: "grid" to the next :00 or :30 and by a day, "days" by a day and a week. */
export function EventChip({ d, e, timed, detail, keys, drag, day, part }: { d: ViewData; e: EventOut; timed?: boolean; detail?: boolean; day?: string; keys?: "grid" | "days"; drag?: boolean; part?: Placed }) {
  // The day after midnight of an event that began the day before says it goes on, not the time it began.
  const goesOn = !!part && !e.all_day && part.top === 0 && dayOf(new Date(e.start), d.zone) !== part.day;
  const till = goesOn && part ? (part.top + part.height < 1440 ? `until ${clock(part.top + part.height)}` : "continues") : null;
  const when = till ?? range(d, e);
  const meta = detail ? `${when}${d.names[e.calendar] ? `, ${d.names[e.calendar]}` : ""}` : null;
  const movable = !!d.onShift && d.writable[e.calendar] === true && !e.guests?.length;
  // An all-day event over several days is one chip per cell, so each says which day of it this is.
  const length = day && e.all_day ? daysBetween(e.start, e.end) : 1;
  const nth = length > 1 ? `day ${daysBetween(e.start, day!) + 1} of ${length}` : null;
  const onKeyDown = (k: KeyboardEvent<HTMLButtonElement>) => {
    if (!movable || !keys || !k.altKey || !d.onShift) return;
    const dir = { ArrowUp: -1, ArrowDown: 1, ArrowLeft: -1, ArrowRight: 1 }[k.key];
    if (!dir) return;
    k.preventDefault();
    const vertical = k.key === "ArrowUp" || k.key === "ArrowDown";
    if (keys === "days") d.onShift(e, vertical ? dir * 7 : dir, 0, false, true);
    else if (vertical) {
      if (e.all_day) return;
      const c = clocksOf(e, d.zone);
      const minutes = k.shiftKey ? snapResize(c.start, c.end, snapStep(c.end, dir as 1 | -1)) : snapStep(c.start, dir as 1 | -1);
      if (minutes) d.onShift(e, 0, minutes, k.shiftKey, true);
    }
    else if (!k.shiftKey) d.onShift(e, dir, 0, false, true);
  };
  const hint = movable && keys ? (keys === "days" ? " Alt with the arrow keys moves it." : " Alt with the arrow keys moves it, and Alt with Shift and Up or Down changes its length.") : "";
  return (
    <button type="button" className={`${styles.item} ${e.status ? styles.faded : ""}`} style={colourOf(d, e)} data-ekey={e.key} draggable={movable && drag ? true : undefined}
      aria-label={`${e.title}, ${e.all_day ? longDay(part?.day ?? e.start.slice(0, 10)) : longDay(part?.day ?? dayOf(new Date(e.start), d.zone))}, ${when}${d.names[e.calendar] ? `, ${d.names[e.calendar]}` : ""}`}
      title={`${e.title}, ${range(d, e)}${e.location ? `, ${e.location}` : ""}${e.status ? `, ${e.status}` : ""}.${hint}`} onClick={() => d.onEvent(e)} onKeyDown={onKeyDown}>
      {timed && !detail && <time>{till ?? hhmm(new Date(e.start), d.zone)}</time>}
      {e.title}
      {nth && <span className={styles.nth}> ({nth})</span>}
      {e.status && detail && <span className={styles.chipMeta}>{e.status === "declined" ? "Declined" : "Cancelled"}</span>}
      {meta && <span className={styles.chipMeta}>{meta}</span>}
    </button>
  );
}

export function TaskChip({ d, t }: { d: ViewData; t: TaskOut }) {
  const late = isOverdue(t, d.today);
  const due = late ? "Overdue" : t.due_date === d.today && !t.done ? "Today" : null;
  const cls = [styles.item, styles.task, t.checklist ? styles.chk : "", late ? styles.taskLate : due ? styles.taskToday : "", t.done ? styles.taskDone : ""].join(" ");
  return (
    <button type="button" className={cls} aria-label={`Task: ${t.title}${late ? " (overdue)" : ""}`} title={t.title} onClick={() => d.onTask(t)}>
      <span className={`${styles.box} ${t.done ? styles.on : ""}`} aria-hidden="true" />
      <span>{t.title}</span>
      {due && <span className={styles.due} aria-hidden="true">{due}</span>}
    </button>
  );
}

export function WorkChip({ d, w }: { d: ViewData; w: WorkItem }) {
  const late = w.state === "open" && w.due !== null && w.due < d.today;
  const cls = [styles.item, styles.task, late ? styles.taskLate : "", w.state === "done" ? styles.taskDone : ""].join(" ");
  return (
    <button type="button" className={cls} aria-label={`${APP_NAME[w.app]} task: ${w.title}${late ? " (overdue)" : ""}`} title={`${APP_NAME[w.app]}: ${w.title}`} onClick={() => d.onWork?.(w)}>
      <span className={`${styles.box} ${w.state === "done" ? styles.on : ""}`} aria-hidden="true" />
      <span>{w.title}</span>
      <span className={styles.due} aria-hidden="true">{late ? "Overdue" : APP_NAME[w.app]}</span>
    </button>
  );
}

export function WindowChip({ d, w, at }: { d: ViewData; w: WindowOut; at?: number }) {
  const label = `${at === undefined ? "" : `${clock(at)} `}${w.kind === "maintenance" ? "Maintenance" : KIND_NAMES[w.kind]}: ${w.title}`;
  const cls = `${styles.item} ${isFreezeWin(w) ? styles.freeze : styles.maint}`;
  return d.onWindow ? <button type="button" className={cls} onClick={() => d.onWindow?.(w)}>{label}</button> : <span className={cls}>{label}</span>;
}

/** The on-call name for a day, for the views that have no row of their own for it. */
export function RotaNote({ d, day }: { d: ViewData; day: string }) {
  const who = onCallLine(d, day);
  return who ? <span className={styles.rotaNote}>On call: {who}</span> : null;
}

export interface RotaSegment { from: number; span: number; who: string; cover: boolean }

/** The on-call bands of a run of days: neighbouring days with the same people join into one band. More than one name in a day is cover. */
export function rotaSegments(d: ViewData, days: string[]): RotaSegment[] {
  const out: RotaSegment[] = [];
  days.forEach((day, i) => {
    const who = onCallLine(d, day);
    if (!who) return;
    const last = out[out.length - 1];
    if (last && last.who === who && last.from + last.span === i) last.span += 1;
    else out.push({ from: i, span: 1, who, cover: who.includes(", then ") });
  });
  return out;
}

/** One bar over a run of days: only the day that is `named` says what it is, the others are the same bar without text. */
export const PtoChip = ({ p, named = true }: { p: Off; named?: boolean }) => (
  <span className={`${styles.item} ${styles.pto} ${p.tone} ${named ? "" : styles.ptoCont}`} title={p.note || p.text}>{named ? p.text : <span className={styles.sr}>{p.text}</span>}</span>
);

/** Everything that has no time of day, for one day. `grid` leaves maintenance windows out: the hour grid draws them at their time. */

export function KeyDateChip({ d, k }: { d: ViewData; k: DayItems["keys"][number] }) {
  return <button type="button" className={`${styles.item} ${styles.keyDate}`} title={k.text} aria-label={`Key date: ${k.text}`} onClick={() => d.onKeyDate?.(k.id)}>{k.text}</button>;
}

export function AllDayCell({ d, items, grid, detail, keys, drag, cap, day }: { d: ViewData; items: DayItems; grid?: boolean; detail?: boolean; keys?: "grid" | "days"; drag?: boolean; cap?: number; day?: string }) {
  const nodes = [
    ...(!grid ? items.freezes.map(w => <WindowChip key={w.id} d={d} w={w} />) : []),
    ...items.pto.filter(p => p.mine).map(p => <PtoChip key={p.id} p={p} named={items.ptoNamed.has(p.id)} />),
    ...items.allDay.map(e => <EventChip key={e.key} d={d} e={e} detail={detail} keys={keys === "grid" ? "days" : keys} drag={drag} />),
    ...items.tasks.map(t => <TaskChip key={t.id} d={d} t={t} />),
    ...items.work.map(w => <WorkChip key={w.id} d={d} w={w} />),
    ...items.keys.map(k => <KeyDateChip key={k.id} d={d} k={k} />),
    ...(!grid ? items.maint.map(({ w, part }) => <WindowChip key={`${w.id}-${part.top}`} d={d} w={w} at={part.top} />) : []),
    ...items.pto.filter(p => !p.mine).map(p => <PtoChip key={p.id} p={p} />),
  ];
  // A phone gives the all-day row two lines: what does not fit is one chip that opens the day.
  if (cap && nodes.length > cap) return <>{nodes.slice(0, cap - 1)}<button type="button" className={`${styles.item} ${styles.moreChip}`} onClick={() => day && d.onPickDay?.(day)}>{nodes.length - cap + 1} more</button></>;
  return <>{nodes}</>;
}
