export interface CalendarLink { kind: "task" | "event" | "window"; id: string }

/** `#/calendar/<kind>/<id>` names a task, event or window to open. */
export function parseCalendarHash(hash: string): CalendarLink | null {
  const m = /^#?\/calendar\/(task|event|window)\/(.+)$/.exec(hash);
  return m ? { kind: m[1] as CalendarLink["kind"], id: decodeURIComponent(m[2]) } : null;
}
