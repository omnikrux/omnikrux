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
  it("leaves item links and nonsense alone", () => {
    expect(parseCalendarPlace("#/calendar/task/abc")).toBeNull();
    expect(parseCalendarPlace("#/calendar/year/2026-12-22")).toBeNull();
  });
});
