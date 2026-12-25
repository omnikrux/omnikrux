/** A real calendar day: 2026-02-30 and month 13 are not. */
export const realDay = (s: string) => { const d = new Date(`${s}T00:00:00Z`); return /^\d{4}-\d\d-\d\d$/.test(s) && !Number.isNaN(d.getTime()) && d.toISOString().slice(0, 10) === s; };

export interface CalendarLink { kind: "task" | "event" | "window"; id: string; /** An event link names its start day, so the calendar can go to that week. */ day?: string }

const SLUGS: Record<string, string> = { Board: "board", Checklists: "checklists", "On call": "on-call", "Key dates": "key-dates", "People and PTO": "people" };
export interface CalendarPlace { tab: string; view?: string; day?: string; /** Days off to point at, from Today: `#/calendar/people/<id>`. */ item?: string }
/** Where you are: `#/calendar/<view>/<day>` on the Calendar tab, `#/calendar/<tab>` on the others, so Back, Forward and a shared link keep the place. */
export const placeHash = (tab: string, view: string, day: string) => (SLUGS[tab] ? `#/calendar/${SLUGS[tab]}` : `#/calendar/${view}/${day}`);
export function parseCalendarPlace(hash: string): CalendarPlace | null {
  const v = /^#?\/calendar\/(day|week|month|agenda)\/(\d{4}-\d\d-\d\d)$/.exec(hash);
  if (v && realDay(v[2])) return { tab: "Calendar", view: v[1], day: v[2] };
  const off = /^#?\/calendar\/people\/([\w-]+)$/.exec(hash);
  if (off) return { tab: "People and PTO", item: off[1] };
  const t = /^#?\/calendar\/([a-z-]+)$/.exec(hash);
  const tab = t && Object.keys(SLUGS).find(k => SLUGS[k] === t[1]);
  return tab ? { tab } : null;
}

/** `#/calendar/<kind>/<id>` names a task, event or window to open; an event may end in `?day=YYYY-MM-DD`. */
export function parseCalendarHash(hash: string): CalendarLink | null {
  const m = /^#?\/calendar\/(task|event|window)\/([^?]+)(?:\?day=(\d{4}-\d\d-\d\d))?$/.exec(hash);
  if (!m) return null;
  try {
    return { kind: m[1] as CalendarLink["kind"], id: decodeURIComponent(m[2]), ...(m[3] && realDay(m[3]) ? { day: m[3] } : {}) };
  } catch {
    return null; // a link with a broken percent escape names nothing
  }
}
