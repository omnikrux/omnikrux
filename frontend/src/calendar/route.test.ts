import { describe, expect, it } from "vitest";
import { parseCalendarHash } from "./route";

describe("parseCalendarHash", () => {
  it("reads a task link", () => {
    expect(parseCalendarHash("#/calendar/task/abc")).toEqual({ kind: "task", id: "abc" });
  });
  it("returns null for a broken percent escape", () => {
    expect(parseCalendarHash("#/calendar/task/%E0%A4%A")).toBeNull();
  });
});
