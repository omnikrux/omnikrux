import type { AwayOut, PtoKind, PtoOut, Role } from "../api/types";
import { addDays, fromZoned } from "../time";

/** The fields the rota logic reads; old fixtures without a role or override are Primary shifts. */
export interface Shift { id?: string; person_id?: string | null; name: string; role?: Role; override_of?: string | null; starts_at: string; ends_at: string; added_at: string }
/** A run of time in which one shift is the one that counts. */
export interface Segment<S extends Shift = Shift> { shift: S; start: Date; end: Date }

const roleOf = (s: Shift) => s.role ?? "primary";
const ms = (t: string) => new Date(t).getTime();

/** The shift that counts for a role at an instant: the one added last. An override is always added after the shift it covers, so it wins there. */
export function winner<S extends Shift>(shifts: S[], role: Role, at: Date): S | null {
  const t = at.getTime();
  let best: S | null = null;
  for (const s of shifts) {
    if (roleOf(s) !== role || ms(s.starts_at) > t || t >= ms(s.ends_at)) continue;
    if (!best || s.added_at >= best.added_at) best = s;
  }
  return best;
}

/** Who counts for a role from `from` to `to`, as runs with no gap between the same shift. */
export function segments<S extends Shift>(shifts: S[], role: Role, from: Date, to: Date): Segment<S>[] {
  const lo = from.getTime(), hi = to.getTime();
  const mine = shifts.filter(s => roleOf(s) === role && ms(s.starts_at) < hi && ms(s.ends_at) > lo);
  const cuts = [...new Set([lo, hi, ...mine.flatMap(s => [ms(s.starts_at), ms(s.ends_at)]).filter(t => t > lo && t < hi)])].sort((a, b) => a - b);
  const out: Segment<S>[] = [];
  for (let i = 0; i + 1 < cuts.length; i++) {
    const w = winner(mine, role, new Date((cuts[i] + cuts[i + 1]) / 2));
    if (!w) continue;
    const last = out[out.length - 1];
    if (last && last.shift === w && last.end.getTime() === cuts[i]) last.end = new Date(cuts[i + 1]);
    else out.push({ shift: w, start: new Date(cuts[i]), end: new Date(cuts[i + 1]) });
  }
  return out;
}

/** The parts of a shift where someone else counts (an override or a later shift): drawn greyed. */
export function covered(shifts: Shift[], s: Shift): { start: Date; end: Date }[] {
  const from = new Date(s.starts_at), to = new Date(s.ends_at);
  const own = segments(shifts, roleOf(s), from, to).filter(x => x.shift === s);
  const out: { start: Date; end: Date }[] = [];
  let at = from.getTime();
  for (const x of own) {
    if (x.start.getTime() > at) out.push({ start: new Date(at), end: x.start });
    at = x.end.getTime();
  }
  if (at < to.getTime()) out.push({ start: new Date(at), end: to });
  return out;
}

/** Times from `from` to `to` with no Primary. Nothing when there is no shift at all: an empty rota is not a gap. */
export function gaps(shifts: Shift[], from: Date, to: Date): { start: Date; end: Date }[] {
  if (from >= to || !shifts.some(s => roleOf(s) === "primary")) return [];
  const out: { start: Date; end: Date }[] = [];
  let at = from.getTime();
  for (const x of segments(shifts, "primary", from, to)) {
    if (x.start.getTime() > at) out.push({ start: new Date(at), end: x.start });
    at = x.end.getTime();
  }
  if (at < to.getTime()) out.push({ start: new Date(at), end: to });
  return out;
}

/** Who is on call at an instant (Primary unless asked), and until when, overrides counted. */
export function onCallAt<S extends Shift>(shifts: S[], at: Date, role: Role = "primary"): { name: string; until: Date; shift: S } | null {
  const w = winner(shifts, role, at);
  if (!w) return null;
  const seg = segments(shifts, role, at, new Date(ms(w.ends_at))).find(x => x.shift === w);
  return { name: w.name, until: seg?.end ?? new Date(w.ends_at), shift: w };
}

const dayStart = (day: string, zone: string) => { const [y, m, d] = day.split("-").map(Number); return fromZoned(y, m, d, 0, 0, zone); };

/** The Primary names on call during any part of a local day, in the order they start. */
export function onCallOnDay(shifts: Shift[], day: string, zone: string): string[] {
  const names: string[] = [];
  for (const x of segments(shifts, "primary", dayStart(day, zone), dayStart(addDays(day, 1), zone))) if (!names.includes(x.shift.name)) names.push(x.shift.name);
  return names;
}

// ---- days off

const weekday = (day: string) => { const w = new Date(`${day}T00:00:00Z`).getUTCDay(); return w !== 0 && w !== 6; };

/** Working days (Monday to Friday) from `start` to `end`, both included, by year: a stretch across New Year counts in each. */
export function workdaysByYear(start: string, end: string): Record<string, number> {
  const out: Record<string, number> = {};
  for (let d = start; d <= end; d = addDays(d, 1)) if (weekday(d)) out[d.slice(0, 4)] = (out[d.slice(0, 4)] ?? 0) + 1;
  return out;
}
export const workdays = (start: string, end: string) => Object.values(workdaysByYear(start, end)).reduce((a, b) => a + b, 0);

/** Each type is counted apart: Vacation and National days have an allowance, Sick and Other are only counted. Taken is up to yesterday. Requests wait apart from what is left. */
export function balance(pto: Pick<PtoOut, "kind" | "state" | "start_date" | "end_date">[], year: number, allowed: number, today: string, kind: PtoKind = "vacation") {
  let taken = 0, planned = 0, waiting = 0;
  for (const p of pto) {
    if (p.kind !== kind || p.state === "rejected") continue;
    const y = String(year);
    const from = p.start_date > `${y}-01-01` ? p.start_date : `${y}-01-01`, to = p.end_date < `${y}-12-31` ? p.end_date : `${y}-12-31`;
    if (from > to) continue;
    if (p.state === "requested") { waiting += workdays(from, to); continue; }
    const split = addDays(today, -1);
    taken += split < from ? 0 : workdays(from, split < to ? split : to);
    planned += today > to ? 0 : workdays(today > from ? today : from, to);
  }
  return { allowed, taken, planned, waiting, used: taken + planned, left: allowed - taken - planned };
}

/** Whether a row says more than that someone is away. */
export const isFull = (p: AwayOut | PtoOut): p is PtoOut => "state" in p;
/** Others only ever get approved rows; the person, the approver and admins also get what waits or was rejected. */
export const isAway = (p: AwayOut | PtoOut) => !isFull(p) || p.state === "approved";

export const ptoStatus = (p: PtoOut, today: string) => (p.state === "requested" ? "Waiting" : p.state === "rejected" ? "Rejected" : p.end_date < today ? "Taken" : p.start_date > today ? "Planned" : "Now");

/** The person's days off on which they still count as on call (either role). An override that covers the time clears it. */
export function ptoClashes<S extends Shift, P extends AwayOut>(shifts: S[], pto: P[], meId: string | null, zone: string): { pto: P; shift: S; start: Date; end: Date }[] {
  if (!meId) return [];
  const out: { pto: P; shift: S; start: Date; end: Date }[] = [];
  for (const p of pto) {
    if (p.person_id !== meId) continue;
    const from = dayStart(p.start_date, zone), to = dayStart(addDays(p.end_date, 1), zone);
    for (const role of ["primary", "secondary"] as const) {
      for (const x of segments(shifts, role, from, to)) if (x.shift.person_id === meId) out.push({ pto: p, shift: x.shift, start: x.start, end: x.end });
    }
  }
  return out;
}
