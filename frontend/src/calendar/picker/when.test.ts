import { describe, expect, it } from "vitest";
import { lengthText, parseWhen, readValue, wall, writeValue } from "./when";

const now = wall(2026, 12, 4, 10, 12); // a Friday
const base = wall(2026, 12, 4, 15, 30);
const read = (text: string, mode: "date" | "datetime" | "time" = "datetime") => { const w = parseWhen(text, base, now, mode); return w && writeValue(w, mode); };

describe("typed dates and times", () => {
  it("keeps the field's own day when only a time is typed", () => {
    const w = parseWhen("14:30", wall(2026, 12, 10, 9, 0), now, "datetime");
    expect(w && writeValue(w, "datetime")).toBe("2026-12-10T14:30");
  });

  it("reads the forms the field promises", () => {
    expect(read("3 Dec 09:00")).toBe("2026-12-03T09:00");
    expect(read("2026-12-03")).toBe("2026-12-03T15:30"); // no time typed: the field keeps its own
    expect(read("2026-12-03 14:30")).toBe("2026-12-03T14:30");
    expect(read("tomorrow 9")).toBe("2026-12-05T09:00");
    expect(read("next mon")).toBe("2026-12-07T15:30");
    expect(read("+2h")).toBe("2026-12-04T12:12");
    expect(read("+3d", "date")).toBe("2026-12-07");
    expect(read("14:30")).toBe("2026-12-04T14:30");
    expect(read("9pm", "time")).toBe("21:00");
    expect(read("0930", "time")).toBe("09:30");
  });
  it("refuses what it cannot read", () => {
    for (const bad of ["", "soon", "32 Dec", "31 Nov", "tomorrow 25", "25:00", "32 Dec 09:00"]) expect(read(bad)).toBeNull();
    expect(read("99", "time")).toBeNull();
  });
});

describe("length and values", () => {
  it("writes and reads a value back", () => {
    expect(writeValue(readValue("2026-12-03T09:05")!, "datetime")).toBe("2026-12-03T09:05");
    expect(readValue("nonsense")).toBeNull();
  });
  it("tells the length of a range", () => {
    expect(lengthText("2026-12-03T09:00", "2026-12-04T09:00")).toBe("24 h");
    expect(lengthText("2026-12-03T09:00", "2026-12-03T10:30")).toBe("1 h 30 min");
    expect(lengthText("2026-12-03T09:00", "2026-12-06T13:00")).toBe("3 d 4 h");
    expect(lengthText("2026-12-21", "2027-01-03")).toBe("14 days");
    expect(lengthText("2026-12-03T10:00", "2026-12-03T09:00")).toBeNull();
  });
});
