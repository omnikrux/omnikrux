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

/** The instant a wall-clock time has in a zone (a skipped hour moves forward, a repeated hour takes the first). */
export function fromZoned(y: number, m: number, d: number, h: number, min: number, zone: string): Date {
  const wall = Date.UTC(y, m - 1, d, h, min);
  let guess = wall;
  for (let i = 0; i < 2; i++) {
    const p = zonedParts(new Date(guess), zone);
    guess += wall - Date.UTC(p.y, p.m - 1, p.d, p.h, p.min);
  }
  return new Date(guess);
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

export function agoText(seconds: number): string {
  return seconds < 90 ? `Updated ${Math.max(0, Math.round(seconds))} s ago` : `Updated ${Math.round(seconds / 60)} min ago`;
}

export const isStale = (updatedAt: string, now: Date) => (now.getTime() - new Date(updatedAt).getTime()) / 1000 > 180;

export interface RotaWeek { week_start: string; name: string }

/** Who is on call at an instant: a week runs from Monday 09:00 local to the next Monday 09:00. */
export function onCallAt(weeks: RotaWeek[], at: Date, zone: string): { name: string; until: Date } | null {
  const handover = (day: string) => { const [y, m, d] = day.split("-").map(Number); return fromZoned(y, m, d, 9, 0, zone); };
  for (const w of weeks) {
    const until = handover(addDays(w.week_start, 7));
    if (handover(w.week_start) <= at && at < until) return { name: w.name, until };
  }
  return null;
}

const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
/** "Fri 1 Jan 2027" for an ISO date. */
export function longDay(day: string): string {
  const d = utcDate(day);
  return `${WEEKDAYS[(d.getUTCDay() + 6) % 7]} ${d.getUTCDate()} ${MONTHS[d.getUTCMonth()]} ${d.getUTCFullYear()}`;
}

/** The shortest a timed block is drawn, in minutes: enough for one line of text. */
export const MIN_BLOCK = 33;

export interface Lane { lane: number; lanes: number }

/** Side by side columns for blocks that overlap in time; each block gets its column and how many its group has. */
export function layoutLanes(blocks: { top: number; height: number }[]): Lane[] {
  const end = (b: { top: number; height: number }) => b.top + Math.max(b.height, MIN_BLOCK);
  const order = blocks.map((_, i) => i).sort((a, b) => blocks[a].top - blocks[b].top || end(blocks[b]) - end(blocks[a]));
  const out: Lane[] = blocks.map(() => ({ lane: 0, lanes: 1 }));
  let group: number[] = [];
  let groupEnd = -1;
  let ends: number[] = [];
  const close = () => { for (const i of group) out[i].lanes = ends.length; group = []; ends = []; };
  for (const i of order) {
    if (blocks[i].top >= groupEnd) close();
    let lane = ends.findIndex(e => e <= blocks[i].top);
    if (lane < 0) lane = ends.length;
    ends[lane] = end(blocks[i]);
    out[i].lane = lane;
    group.push(i);
    groupEnd = Math.max(groupEnd, end(blocks[i]));
  }
  close();
  return out;
}
