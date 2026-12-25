import { describe, expect, it } from "vitest";
import { parseCalendarHash, parseCalendarPlace, placeHash } from "./route";

describe("parseCalendarHash", () => {
  it("reads a task link", () => {
    expect(parseCalendarHash("#/calendar/task/abc")).toEqual({ kind: "task", id: "abc" });
  });
  it("returns null for a broken percent escape", () => {
    expect(parseCalendarHash("#/calendar/task/%E0%A4%A")).toBeNull();
  });
});

describe("the place in the address", () => {
  it("writes and reads a view with its day, and the other tabs", () => {
    expect(placeHash("Calendar", "week", "2026-12-22")).toBe("#/calendar/week/2026-12-22");
    expect(parseCalendarPlace("#/calendar/week/2026-12-22")).toEqual({ tab: "Calendar", view: "week", day: "2026-12-22" });
    expect(placeHash("On call", "week", "2026-12-22")).toBe("#/calendar/on-call");
    expect(parseCalendarPlace("#/calendar/on-call")).toEqual({ tab: "On call" });
    expect(parseCalendarPlace("#/calendar")).toBeNull();
  });
  it("reads a link from Today to one person's days off", () => {
    expect(parseCalendarPlace("#/calendar/people")).toEqual({ tab: "People and PTO" });
    expect(parseCalendarPlace("#/calendar/people/3f2a-9b")).toEqual({ tab: "People and PTO", item: "3f2a-9b" });
    expect(parseCalendarPlace('#/calendar/people/a"]b')).toBeNull();
  });
  it("leaves item links and nonsense alone", () => {
    expect(parseCalendarPlace("#/calendar/task/abc")).toBeNull();
    expect(parseCalendarPlace("#/calendar/year/2026-12-22")).toBeNull();
  });
  it("accepts real days only", () => {
    for (const bad of ["2026-13-45", "2026-02-30", "2027-02-29", "2026-00-10", "2026-04-31"]) {
      expect(parseCalendarPlace(`#/calendar/week/${bad}`)).toBeNull();
      expect(parseCalendarHash(`#/calendar/event/e1?day=${bad}`)).toEqual({ kind: "event", id: "e1" });
    }
    expect(parseCalendarPlace("#/calendar/month/2028-02-29")).toEqual({ tab: "Calendar", view: "month", day: "2028-02-29" });
    expect(parseCalendarHash("#/calendar/event/e1?day=2028-02-29")).toEqual({ kind: "event", id: "e1", day: "2028-02-29" });
  });
});
