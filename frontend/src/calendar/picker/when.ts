// Wall-clock helpers for the date and time picker. A value is "YYYY-MM-DD", "YYYY-MM-DDTHH:mm" or
// "HH:mm" in the zone the panel works in; no zone maths happens here. A Wall is those fields held in
// a UTC Date, so adding days or minutes never meets a daylight saving jump.

export type Mode = "date" | "datetime" | "time";
export type Wall = Date;

const two = (n: number) => String(n).padStart(2, "0");
const MON = ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"];
const WD = ["sun", "mon", "tue", "wed", "thu", "fri", "sat"];
const DAY_MS = 86_400_000;

export const wall = (y: number, m: number, d: number, h = 0, min = 0): Wall => new Date(Date.UTC(y, m - 1, d, h, min));
/** A real calendar day, or null: 31 Nov and 32 Dec are refused, not rolled over. */
const strict = (y: number, m: number, d: number): Wall | null => { const w = wall(y, m, d); return w.getUTCMonth() === m - 1 && w.getUTCDate() === d ? w : null; };
export const startOfDay = (w: Wall): Wall => wall(w.getUTCFullYear(), w.getUTCMonth() + 1, w.getUTCDate());
export const addDays = (w: Wall, n: number): Wall => new Date(w.getTime() + n * DAY_MS);
export const addMinutes = (w: Wall, n: number): Wall => new Date(w.getTime() + n * 60_000);
export const sameDay = (a: Wall, b: Wall) => startOfDay(a).getTime() === startOfDay(b).getTime();
export const dayValue = (w: Wall) => `${w.getUTCFullYear()}-${two(w.getUTCMonth() + 1)}-${two(w.getUTCDate())}`;
export const clockValue = (w: Wall) => `${two(w.getUTCHours())}:${two(w.getUTCMinutes())}`;

/** The wall time the value holds, or null. A date alone is midnight; a time alone is on 1970-01-01. */
export function readValue(value: string): Wall | null {
  const m = /^(?:(\d{4})-(\d{2})-(\d{2}))?(?:T?(\d{2}):(\d{2}))?$/.exec(value);
  if (!m || !value) return null;
  const w = wall(+(m[1] ?? 1970), +(m[2] ?? 1), +(m[3] ?? 1), +(m[4] ?? 0), +(m[5] ?? 0));
  return Number.isNaN(w.getTime()) ? null : w;
}

export function writeValue(w: Wall, mode: Mode): string {
  return mode === "date" ? dayValue(w) : mode === "time" ? clockValue(w) : `${dayValue(w)}T${clockValue(w)}`;
}

const DAYS = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const MONTH_NAMES = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"];
export const DAY_NAMES = ["Sunday", "Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday"];

/** What the field shows: "Fri 4 Dec 2026, 10:00". */
export function label(w: Wall, mode: Mode): string {
  const day = `${DAYS[w.getUTCDay()]} ${w.getUTCDate()} ${MONTHS[w.getUTCMonth()]} ${w.getUTCFullYear()}`;
  return mode === "date" ? day : mode === "time" ? clockValue(w) : `${day}, ${clockValue(w)}`;
}

/** Time of day typed alone: "9", "9:30", "0930", "9pm". */
function clock(text: string): [number, number] | null {
  const m = /^(\d{1,2})(?::?(\d{2}))?\s*(am|pm)?$/.exec(text);
  if (!m) return null;
  let h = +m[1];
  const min = m[2] ? +m[2] : 0;
  if (m[3]) { if (h < 1 || h > 12) return null; h = (h % 12) + (m[3] === "pm" ? 12 : 0); }
  return h > 23 || min > 59 ? null : [h, min];
}

/**
 * What the user typed, read against `base` (the field's value, or now) and `now`:
 * "3 Dec 09:00", "2026-12-03 14:30", "tomorrow 9", "next mon", "+2h", "+3d". Null when unreadable.
 */
export function parseWhen(input: string, base: Wall, now: Wall, mode: Mode): Wall | null {
  let s = input.trim().toLowerCase().replace(/,/g, " ").replace(/\s+/g, " ");
  if (!s) return null;
  s = s.replace(/^(\d{4}-\d{2}-\d{2})t/, "$1 "); // an ISO stamp pasted as is
  if (mode === "time") {
    const t = clock(s);
    return t ? wall(1970, 1, 1, t[0], t[1]) : null;
  }
  let m = /^\+(\d+)\s*(min|m|h|d|w)$/.exec(s);
  if (m) {
    const n = +m[1];
    const x = m[2] === "h" ? addMinutes(now, n * 60) : m[2] === "d" ? addDays(now, n) : m[2] === "w" ? addDays(now, n * 7) : addMinutes(now, n);
    return mode === "date" ? startOfDay(x) : x;
  }
  let at: [number, number] | null = null;
  const clocked = /(?:^| )(\d{1,2}:\d{2}(?: ?(?:am|pm))?)$/.exec(s);
  const bare = /^(today|tomorrow|(?:next )?(?:mon|tue|wed|thu|fri|sat|sun)[a-z]*|\d{1,2} [a-z]{3}[a-z]*(?: \d{4})?) (\d{1,2}(?: ?(?:am|pm))?)$/.exec(s);
  if (clocked) { at = clock(clocked[1]); s = s.slice(0, clocked.index).trim(); if (!at) return null; }
  else if (bare) { at = clock(bare[2]); s = bare[1]; if (!at) return null; }
  const today = startOfDay(base);
  let day: Wall | null = null;
  if (s === "" || s === "today") day = s === "" && !at ? null : startOfDay(now);
  else if (s === "tomorrow") day = addDays(startOfDay(now), 1);
  else if ((m = /^(?:next )?(mon|tue|wed|thu|fri|sat|sun)[a-z]*$/.exec(s))) day = addDays(startOfDay(now), ((WD.indexOf(m[1]) - now.getUTCDay() + 6) % 7) + 1);
  else if ((m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s))) day = strict(+m[1], +m[2], +m[3]);
  else if ((m = /^(\d{1,2}) ([a-z]{3})[a-z]*(?: (\d{4}))?$/.exec(s)) && MON.includes(m[2])) day = strict(m[3] ? +m[3] : today.getUTCFullYear(), MON.indexOf(m[2]) + 1, +m[1]);
  else if ((m = /^(\d{1,2})[/.](\d{1,2})(?:[/.](\d{4}))?$/.exec(s))) day = strict(m[3] ? +m[3] : today.getUTCFullYear(), +m[2], +m[1]);
  if (!day) {
    // Only a clock typed ("14:30"): the field's own day.
    if (!at || s !== "") return null;
    day = today;
  }
  const back = wall(day.getUTCFullYear(), day.getUTCMonth() + 1, day.getUTCDate(), at?.[0] ?? base.getUTCHours(), at?.[1] ?? base.getUTCMinutes());
  return mode === "date" ? startOfDay(back) : back;
}

/** The length between two values: "24 h", "1 h 30 min", "2 d 4 h", or for dates "3 days". Null when the end is first. */
export function lengthText(from: string, to: string): string | null {
  const a = readValue(from), b = readValue(to);
  if (!a || !b) return null;
  if (!from.includes("T") && !to.includes("T")) {
    const n = Math.round((b.getTime() - a.getTime()) / DAY_MS) + 1;
    return n < 1 ? null : `${n} ${n === 1 ? "day" : "days"}`;
  }
  const mins = Math.round((b.getTime() - a.getTime()) / 60_000);
  if (mins < 0) return null;
  if (mins < 2880) {
    const h = Math.floor(mins / 60), r = mins % 60;
    return [h && `${h} h`, r && `${r} min`].filter(Boolean).join(" ") || "0 min";
  }
  const d = Math.floor(mins / 1440), h = Math.floor((mins % 1440) / 60);
  return `${d} d${h ? ` ${h} h` : ""}`;
}
