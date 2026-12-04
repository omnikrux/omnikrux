import { describe, expect, it } from "vitest";
import { clock, whenOptions } from "./when";

const show = (list: { label: string; at: Date }[]) => list.map((o) => `${o.label} ${o.at.getDate()} ${clock(o.at)}`);

describe("whenOptions", () => {
  it("on Wednesday 2 Dec 10:55", () => {
    const now = new Date(2026, 11, 2, 10, 55);
    expect(show(whenOptions(now, "snooze"))).toEqual(["Later today 2 16:00", "Tomorrow 3 08:00", "This weekend 5 09:00", "Next week 7 08:00"]);
    expect(show(whenOptions(now, "later"))).toEqual(["In one hour 2 11:55", "Tomorrow morning 3 08:00", "Monday morning 7 08:00"]);
  });
  it("after 15:00 there is no Later today", () => {
    expect(whenOptions(new Date(2026, 11, 2, 15, 0), "snooze").map((o) => o.label)).toEqual(["Tomorrow", "This weekend", "Next week"]);
  });
  it("on Saturday there is no Later today after 15:00 and no This weekend", () => {
    expect(whenOptions(new Date(2026, 11, 5, 16, 0), "snooze").map((o) => o.label)).toEqual(["Tomorrow", "Next week"]);
  });
  it("on Sunday Next week is the next day", () => {
    expect(show(whenOptions(new Date(2026, 11, 6, 9, 0), "snooze")).at(-1)).toBe("Next week 7 08:00");
  });
});

describe("whenOptions on a Friday", () => {
  it("never offers Tomorrow and This weekend at the same time", () => {
    const list = whenOptions(new Date(2026, 11, 4, 10, 0), "snooze");
    expect(list.map((o) => o.label)).toEqual(["Later today", "Tomorrow", "Next week"]);
    expect(new Set(list.map((o) => o.at.getTime())).size).toBe(list.length);
  });
});
