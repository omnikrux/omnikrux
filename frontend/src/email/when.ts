export interface WhenOption { label: string; at: Date }
export type WhenKind = "snooze" | "later";
export const localZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone;

const at = (base: Date, days: number, hour: number) => {
  const d = new Date(base);
  d.setDate(d.getDate() + days);
  d.setHours(hour, 0, 0, 0);
  return d;
};

/** The quick choices of the picker, from the local clock of `now`. */
export function whenOptions(now: Date, kind: WhenKind): WhenOption[] {
  const day = now.getDay(); // 0 Sunday
  const toMonday = ((8 - day) % 7) || 7;
  if (kind === "later") {
    return [
      { label: "In one hour", at: new Date(now.getTime() + 3600_000) },
      { label: "Tomorrow morning", at: at(now, 1, 8) },
      { label: "Monday morning", at: at(now, toMonday, 8) },
    ];
  }
  const out: WhenOption[] = [];
  if (now.getHours() < 15) out.push({ label: "Later today", at: at(now, 0, 16) });
  out.push({ label: "Tomorrow", at: at(now, 1, 8) });
  // on a Friday "Tomorrow" is already the weekend: one choice, not two
  if (day >= 1 && day <= 4) out.push({ label: "This weekend", at: at(now, 6 - day, 9) });
  out.push({ label: "Next week", at: at(now, toMonday, 8) });
  return out;
}

const pad = (n: number) => String(n).padStart(2, "0");
export const clock = (d: Date) => `${pad(d.getHours())}:${pad(d.getMinutes())}`;
const SHORT_DAY = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const SHORT_MONTH = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
export const dayText = (d: Date) => `${SHORT_DAY[d.getDay()]} ${d.getDate()} ${SHORT_MONTH[d.getMonth()]}`;
/** The day and time; the year too when it is not this year, so a mistyped date shows. */
export const whenText = (d: Date) => `${dayText(d)}${d.getFullYear() === new Date().getFullYear() ? "" : ` ${d.getFullYear()}`}, ${clock(d)}`;

/** "2026-12-10" and "09:00" from a date input and a time input, in the local zone. */
export function fromInputs(date: string, time: string): Date | null {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(date);
  const t = /^(\d{2}):(\d{2})$/.exec(time);
  if (!m || !t) return null;
  const d = new Date(+m[1], +m[2] - 1, +m[3], +t[1], +t[2], 0, 0);
  return Number.isNaN(d.getTime()) ? null : d;
}
