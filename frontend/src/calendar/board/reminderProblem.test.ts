import { describe, expect, it } from "vitest";
import { reminderProblem } from "./ReminderPicker";

const at = (v: string | null) => ({ when: "at" as const, time: "09:00", at: v, channels: null });
const now = new Date("2026-12-03T10:00:00Z");

describe("reminderProblem", () => {
  it("accepts no reminder and relative reminders", () => {
    expect(reminderProblem(null, now)).toBeNull();
    expect(reminderProblem({ when: "day_before", time: "09:00", at: null, channels: null }, now)).toBeNull();
  });
  it("refuses an empty or past date for a picked time", () => {
    expect(reminderProblem(at(null), now)?.field).toBe("rem-at");
    expect(reminderProblem(at("2026-12-03T09:00:00Z"), now)?.field).toBe("rem-at");
    expect(reminderProblem(at("2026-12-04T09:00:00Z"), now)).toBeNull();
  });
});
