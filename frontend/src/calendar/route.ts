export interface CalendarLink { kind: "task" | "event" | "window"; id: string; /** An event link names its start day, so the calendar can go to that week. */ day?: string }

/** `#/calendar/<kind>/<id>` names a task, event or window to open; an event may end in `?day=YYYY-MM-DD`. */
export function parseCalendarHash(hash: string): CalendarLink | null {
  const m = /^#?\/calendar\/(task|event|window)\/([^?]+)(?:\?day=(\d{4}-\d\d-\d\d))?$/.exec(hash);
  if (!m) return null;
  try {
    return { kind: m[1] as CalendarLink["kind"], id: decodeURIComponent(m[2]), ...(m[3] ? { day: m[3] } : {}) };
  } catch {
    return null; // a link with a broken percent escape names nothing
  }
}
