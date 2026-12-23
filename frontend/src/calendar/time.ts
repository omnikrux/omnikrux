import type { EventOut } from "./api/types";

export interface Parts { y: number; m: number; d: number; h: number; min: number; weekday: number }
export interface Placed { day: string; top: number; height: number }

const formats = new Map<string, Intl.DateTimeFormat>();
function formatter(zone: string): Intl.DateTimeFormat {
  let f = formats.get(zone);
  if (!f) {
    f = new Intl.DateTimeFormat("en-US", {
      timeZone: zone, hourCycle: "h23", year: "numeric", month: "numeric", day: "numeric", hour: "numeric", minute: "numeric", weekday: "short",
    });
    formats.set(zone, f);
  }
  return f;
}

const WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

/** The wall-clock parts of an instant in a zone; weekday is 1 (Monday) to 7 (Sunday). */
export function zonedParts(at: Date, zone: string): Parts {
  const get: Record<string, string> = {};
  for (const p of formatter(zone).formatToParts(at)) get[p.type] = p.value;
  return { y: +get.year, m: +get.month, d: +get.day, h: +get.hour % 24, min: +get.minute, weekday: WEEKDAYS.indexOf(get.weekday) + 1 };
}

/** Milliseconds a zone's wall clock is ahead of UTC at an instant. */
const offsetAt = (t: number, zone: string) => { const p = zonedParts(new Date(t), zone); return Date.UTC(p.y, p.m - 1, p.d, p.h, p.min) - t; };

/** The instant a wall-clock time has in a zone: a repeated hour takes the first time round, a skipped hour moves forward. */
export function fromZoned(y: number, m: number, d: number, h: number, min: number, zone: string): Date {
  const wall = Date.UTC(y, m - 1, d, h, min);
  // A day either side holds the offsets that can apply (the clock changes at most once in between).
  const before = offsetAt(wall - 86_400_000, zone), after = offsetAt(wall + 86_400_000, zone);
  const hits = [wall - before, wall - after].filter(t => offsetAt(t, zone) === wall - t);
  return new Date(hits.length ? Math.min(...hits) : wall - before);
}

const two = (n: number) => String(n).padStart(2, "0");
export const iso = (y: number, m: number, d: number) => `${y}-${two(m)}-${two(d)}`;
export const dayOf = (at: Date, zone: string) => { const p = zonedParts(at, zone); return iso(p.y, p.m, p.d); };
const utcDate = (day: string) => new Date(`${day}T00:00:00Z`);

export function addDays(day: string, n: number): string {
  const d = utcDate(day);
  d.setUTCDate(d.getUTCDate() + n);
  return d.toISOString().slice(0, 10);
}

/** The Monday on or before a date (dates carry no zone). */
export function weekStart(day: string): string {
  return addDays(day, -((utcDate(day).getUTCDay() + 6) % 7));
}

/** Monday-first weeks covering a month ("2026-12"), as a flat list of dates. */
export function monthGrid(month: string): string[] {
  const first = `${month}-01`;
  const last = addDays(`${month}-${new Date(Date.UTC(+month.slice(0, 4), +month.slice(5), 0)).getUTCDate()}`, 0);
  const start = weekStart(first);
  const days: string[] = [];
  for (let d = start; d <= last || days.length % 7 !== 0; d = addDays(d, 1)) days.push(d);
  return days;
}

/** The parts of an event on each local day it touches; `top` and `height` are minutes. All-day events keep their dates as given. */
export function placeEvent(e: EventOut, zone: string): Placed[] {
  if (e.all_day) {
    const out: Placed[] = [];
    for (let d = e.start.slice(0, 10); d < e.end.slice(0, 10); d = addDays(d, 1)) out.push({ day: d, top: 0, height: 0 });
    return out.length ? out : [{ day: e.start.slice(0, 10), top: 0, height: 0 }];
  }
  const start = new Date(e.start), end = new Date(e.end);
  const out: Placed[] = [];
  const s = zonedParts(start, zone);
  let day = iso(s.y, s.m, s.d);
  let from = s.h * 60 + s.min;
  for (let guard = 0; guard < 400; guard++) {
    const next = addDays(day, 1);
    const [ny, nm, nd] = next.split("-").map(Number);
    const midnight = fromZoned(ny, nm, nd, 0, 0, zone);
    if (end <= midnight) {
      const p = zonedParts(end, zone);
      const to = iso(p.y, p.m, p.d) === day ? p.h * 60 + p.min : 1440;
      out.push({ day, top: from, height: Math.max(to - from, 15) });
      break;
    }
    out.push({ day, top: from, height: 1440 - from });
    day = next;
    from = 0;
  }
  return out;
}

/** "Updated 12 s ago", then minutes, hours and days: a long gap is never counted in minutes. */
export function agoText(seconds: number): string {
  const s = Math.max(0, Math.round(seconds));
  if (s < 90) return `Updated ${s} s ago`;
  const min = Math.round(s / 60);
  if (min < 90) return `Updated ${min} min ago`;
  const h = Math.round(min / 60);
  if (h < 36) return `Updated ${h} h ago`;
  return `Updated ${Math.round(h / 24)} days ago`;
}

/** Three days from a date, for a phone: Week shows these and Previous and Next move by three. */
export const threeDays = (anchor: string): string[] => [0, 1, 2].map(i => addDays(anchor, i));

export const isStale = (updatedAt: string, now: Date) => (now.getTime() - new Date(updatedAt).getTime()) / 1000 > 180;

/** The next :00 or :30 after an instant, as a local day and "HH:MM". */
export function nextSlot(at: Date, zone: string): { day: string; time: string } {
  const p = zonedParts(at, zone);
  const minutes = (Math.floor((p.h * 60 + p.min) / 30) + 1) * 30;
  const t = fromZoned(p.y, p.m, p.d, 0, 0, zone).getTime() + minutes * 60000;
  const q = zonedParts(new Date(t), zone);
  return { day: iso(q.y, q.m, q.d), time: `${two(q.h)}:${two(q.min)}` };
}

/** The next full hour inside working hours (09:00 to 17:00): from 16:00 on, and at a weekend, it is 09:00 on the next working day (Monday to Friday). */
export function nextWorkHour(at: Date, zone: string): { day: string; time: string } {
  const p = zonedParts(at, zone);
  let day = iso(p.y, p.m, p.d);
  const off = (d: string) => [0, 6].includes(utcDate(d).getUTCDay());
  if (p.h >= 16 || off(day)) {
    do day = addDays(day, 1); while (off(day));
    return { day, time: "09:00" };
  }
  return { day, time: `${two(Math.max(9, p.h + 1))}:00` };
}

/** A local day and "HH:MM" plus minutes, as a local day and "HH:MM" (the wall clock moves; DST shifts are ignored). */
export function plusMinutes(day: string, time: string, minutes: number): { day: string; time: string } {
  const t = new Date(`${day}T${time}:00Z`).getTime() + minutes * 60000;
  const x = new Date(t).toISOString();
  return { day: x.slice(0, 10), time: x.slice(11, 16) };
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** "Fri 1 Jan 2027" for an ISO date. */
export function longDay(day: string): string {
  const d = utcDate(day);
  return `${WEEKDAYS[(d.getUTCDay() + 6) % 7]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

/** The shortest a timed block is drawn, in minutes: enough for one line of text, and one :00 to :30 slot so a short event never reaches into the next. */
export const MIN_BLOCK = 30;

/** `hidden` blocks did not fit in the lanes allowed; `group` numbers the run of overlapping blocks they belong to. */
export interface Lane { lane: number; lanes: number; hidden: boolean; group: number }

/** The row each span goes in so none lies over another: the first row whose last span has ended. Spans must be sorted by start. */
export function packRows(spans: { from: number; to: number }[]): number[] {
  const ends: number[] = [];
  return spans.map(s => {
    let row = ends.findIndex(e => e <= s.from);
    if (row < 0) row = ends.length;
    ends[row] = s.to;
    return row;
  });
}

/** Side by side columns for blocks that overlap in time (at most `max` of them; the rest are hidden behind a "more" chip); each block gets its column and how many its group has. */
export function layoutLanes(blocks: { top: number; height: number }[], max = 2): Lane[] {
  const end = (b: { top: number; height: number }) => b.top + Math.max(b.height, MIN_BLOCK);
  const order = blocks.map((_, i) => i).sort((a, b) => blocks[a].top - blocks[b].top || end(blocks[b]) - end(blocks[a]));
  const out: Lane[] = blocks.map(() => ({ lane: 0, lanes: 1, hidden: false, group: 0 }));
  let group: number[] = [];
  let groupEnd = -1;
  let ends: number[] = [];
  let n = -1;
  const close = () => { for (const i of group) { out[i].lanes = Math.min(ends.length, max); out[i].hidden = out[i].lane >= max; } group = []; ends = []; };
  for (const i of order) {
    if (blocks[i].top >= groupEnd) { close(); n += 1; }
    let lane = ends.findIndex(e => e <= blocks[i].top);
    if (lane < 0) lane = ends.length;
    ends[lane] = end(blocks[i]);
    out[i].lane = lane;
    out[i].group = n;
    group.push(i);
    groupEnd = Math.max(groupEnd, end(blocks[i]));
  }
  close();
  return out;
}

/** An instant moved by whole local days and minutes: the wall-clock time is kept across a clock change. */
export function moveBy(at: Date | string, days: number, minutes: number, zone: string): Date {
  const p = zonedParts(new Date(at), zone);
  const [y, m, d] = addDays(iso(p.y, p.m, p.d), days).split("-").map(Number);
  return fromZoned(y, m, d, p.h, p.min + minutes, zone);
}

/** What a drag changes: the whole event (false), its end (true) or its start ("start"). */
export type Resize = boolean | "start";

/** The shortest an event can be resized to, in minutes. */
export const MIN_MINUTES = 15;

/** Where an event ends up after a move or a resize: times as the API wants them (UTC for timed, dates for all-day, end exclusive). */
export function shiftedTimes(e: { start: string; end: string; all_day: boolean }, days: number, minutes: number, resize: Resize, zone: string): { start: string; end: string } {
  if (e.all_day) return { start: addDays(e.start.slice(0, 10), days), end: addDays(e.end.slice(0, 10), days) };
  const z = (d: Date) => d.toISOString().replace(/\.\d{3}Z$/, "Z");
  if (resize === "start") {
    const end = new Date(e.end);
    let start = moveBy(e.start, days, minutes, zone);
    if (end.getTime() - start.getTime() < MIN_MINUTES * 60000) start = new Date(end.getTime() - MIN_MINUTES * 60000);
    return { start: z(start), end: z(end) };
  }
  if (resize) {
    const start = new Date(e.start);
    let end = moveBy(e.end, days, minutes, zone);
    if (end.getTime() - start.getTime() < MIN_MINUTES * 60000) end = new Date(start.getTime() + MIN_MINUTES * 60000);
    return { start: z(start), end: z(end) };
  }
  const start = moveBy(e.start, days, minutes, zone);
  let end = moveBy(e.end, days, minutes, zone);
  // Both ends can land on the same instant across a clock change: keep the length it had.
  if (end <= start) end = new Date(start.getTime() + new Date(e.end).getTime() - new Date(e.start).getTime());
  return { start: z(start), end: z(end) };
}

/** Events land on the clock's :00 and :30. */
export const SNAP_MINUTES = 30;

/** Minutes to move a time at `clock` (minutes into its day) by about `delta`, so it lands on :00 or :30. */
export const snapDelta = (clock: number, delta: number) => Math.round((clock + delta) / SNAP_MINUTES) * SNAP_MINUTES - clock;

/** Minutes to the next (dir 1) or previous (dir -1) :00 or :30 from `clock`. */
export const snapStep = (clock: number, dir: 1 | -1) =>
  (dir > 0 ? Math.floor(clock / SNAP_MINUTES + 1) : Math.ceil(clock / SNAP_MINUTES - 1)) * SNAP_MINUTES - clock;

/** The earliest :00 or :30 an event starting at `start` (minutes into its day) can be resized to end at. */
export const snapEndAfter = (start: number) => Math.ceil((start + MIN_MINUTES) / SNAP_MINUTES) * SNAP_MINUTES;

/** Minutes into the local day of an instant. */
export const clockOf = (at: string, zone: string) => { const p = zonedParts(new Date(at), zone); return p.h * 60 + p.min; };

/** Minutes to add to an event's end (`end`, minutes into its start day) so it lands on :00 or :30 near `delta`, never too short. */
export const snapResize = (start: number, end: number, delta: number) => Math.max(snapEndAfter(start), end + snapDelta(end, delta)) - end;

/** Minutes to add to an event's start (`start` and `end`, minutes into its start day) so it lands on :00 or :30 near `delta`, never within the minimum length of the end. */
export const snapResizeStart = (start: number, end: number, delta: number) =>
  Math.max(0, Math.min(start + snapDelta(start, delta), Math.max(start, Math.floor((end - MIN_MINUTES) / SNAP_MINUTES) * SNAP_MINUTES))) - start; // never into the day before

/** An event's start and end as minutes into its start day. */
export function clocksOf(e: { start: string; end: string }, zone: string): { start: number; end: number } {
  const start = clockOf(e.start, zone);
  return { start, end: start + Math.round((new Date(e.end).getTime() - new Date(e.start).getTime()) / 60000) };
}
