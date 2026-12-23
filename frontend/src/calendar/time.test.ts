import { describe, expect, it } from "vitest";
import type { EventOut } from "./api/types";
import { threeDays, agoText, fromZoned, isStale, layoutLanes, monthGrid, packRows, nextSlot, nextWorkHour, placeEvent, plusMinutes, shiftedTimes, snapDelta, snapResize, snapResizeStart, snapStep, weekStart } from "./time";

const base = { key: "a/b/c", calendar: "a/b", id: "c", series_id: null, title: "x", description: null };
const allDay = (start: string, end: string): EventOut => ({ ...base, start, end, all_day: true });
const timed = (start: string, end: string): EventOut => ({ ...base, start, end, all_day: false });

describe("calendar time", () => {
  it("keeps an all-day event on its date in every zone", () => {
    const e = allDay("2026-12-08", "2026-12-09");
    expect(placeEvent(e, "Pacific/Auckland").map(p => p.day)).toEqual(["2026-12-08"]);
    expect(placeEvent(e, "America/Los_Angeles").map(p => p.day)).toEqual(["2026-12-08"]);
  });
  it("places a timed event in the viewer's zone", () => {
    const e = timed("2026-12-02T23:30:00Z", "2026-12-03T00:30:00Z");
    expect(placeEvent(e, "Europe/Berlin")[0].day).toBe("2026-12-03");
    expect(placeEvent(e, "America/Los_Angeles")[0].day).toBe("2026-12-02");
  });
  it("splits an event across local midnight", () => {
    const parts = placeEvent(timed("2026-12-05T21:00:00Z", "2026-12-06T01:00:00Z"), "Europe/Berlin");
    expect(parts.map(p => p.day)).toEqual(["2026-12-05", "2026-12-06"]);
    expect(parts[0]).toMatchObject({ top: 22 * 60, height: 120 });
    expect(parts[1]).toMatchObject({ top: 0, height: 120 });
  });
  it("says how old", () => {
    expect(agoText(40)).toBe("Updated 40 s ago");
    expect(agoText(125)).toBe("Updated 2 min ago");
    expect(agoText(321 * 60)).toBe("Updated 5 h ago");
    expect(agoText(3 * 86_400)).toBe("Updated 3 days ago");
  });
  it("warns past three minutes", () => {
    expect(isStale("2026-12-02T10:00:00Z", new Date("2026-12-02T10:03:01Z"))).toBe(true);
    expect(isStale("2026-12-02T10:00:00Z", new Date("2026-12-02T10:02:59Z"))).toBe(false);
  });
  it("opens a new event at the next half hour", () => {
    expect(nextSlot(new Date("2026-12-03T11:37:00Z"), "UTC")).toEqual({ day: "2026-12-03", time: "12:00" });
    expect(nextSlot(new Date("2026-12-03T11:00:00Z"), "UTC")).toEqual({ day: "2026-12-03", time: "11:30" });
    expect(nextSlot(new Date("2026-12-03T23:45:00Z"), "UTC")).toEqual({ day: "2026-12-04", time: "00:00" });
    expect(nextWorkHour(new Date("2026-12-03T11:37:00Z"), "UTC")).toEqual({ day: "2026-12-03", time: "12:00" });
    expect(nextWorkHour(new Date("2026-12-03T05:10:00Z"), "UTC")).toEqual({ day: "2026-12-03", time: "09:00" });
    expect(nextWorkHour(new Date("2026-12-03T22:10:00Z"), "UTC")).toEqual({ day: "2026-12-04", time: "09:00" });
    expect(nextWorkHour(new Date("2026-12-03T15:59:00Z"), "UTC")).toEqual({ day: "2026-12-03", time: "16:00" });
    expect(nextWorkHour(new Date("2026-12-03T16:30:00Z"), "UTC")).toEqual({ day: "2026-12-04", time: "09:00" });
    expect(nextWorkHour(new Date("2026-12-04T18:00:00Z"), "UTC")).toEqual({ day: "2026-12-07", time: "09:00" });
    expect(nextWorkHour(new Date("2026-12-05T10:00:00Z"), "UTC")).toEqual({ day: "2026-12-07", time: "09:00" });
    expect(nextWorkHour(new Date("2026-12-06T20:00:00Z"), "UTC")).toEqual({ day: "2026-12-07", time: "09:00" });
    expect(plusMinutes("2026-12-03", "12:00", 60)).toEqual({ day: "2026-12-03", time: "13:00" });
    expect(plusMinutes("2026-12-03", "23:30", 60)).toEqual({ day: "2026-12-04", time: "00:30" });
  });
  it("moves and resizes by whole days and minutes", () => {
    const e = { start: "2026-12-03T10:00:00Z", end: "2026-12-03T11:00:00Z", all_day: false };
    expect(shiftedTimes(e, 1, 30, false, "UTC")).toEqual({ start: "2026-12-04T10:30:00Z", end: "2026-12-04T11:30:00Z" });
    expect(shiftedTimes(e, 0, 45, true, "UTC")).toEqual({ start: "2026-12-03T10:00:00Z", end: "2026-12-03T11:45:00Z" });
    expect(shiftedTimes(e, 0, -90, true, "UTC")).toEqual({ start: "2026-12-03T10:00:00Z", end: "2026-12-03T10:15:00Z" });
    expect(shiftedTimes({ start: "2026-12-03", end: "2026-12-04", all_day: true }, 2, 0, false, "UTC")).toEqual({ start: "2026-12-05", end: "2026-12-06" });
    // The wall clock stays the same across the end of summer time in Berlin.
    expect(shiftedTimes({ start: "2026-10-24T08:00:00Z", end: "2026-10-24T09:00:00Z", all_day: false }, 2, 0, false, "Europe/Berlin").start).toBe("2026-10-26T09:00:00Z");
  });
  it("snaps moves and resizes to the clock's :00 and :30", () => {
    const at1137 = 11 * 60 + 37;
    expect(at1137 + snapDelta(at1137, 20)).toBe(12 * 60);
    expect(at1137 + snapDelta(at1137, 40)).toBe(12 * 60 + 30);
    expect(snapDelta(10 * 60, 14)).toBe(0);
    expect(at1137 + snapStep(at1137, 1)).toBe(12 * 60);
    expect(at1137 + snapStep(at1137, -1)).toBe(11 * 60 + 30);
    expect(snapStep(12 * 60, 1)).toBe(30);
    expect(snapStep(12 * 60, -1)).toBe(-30);
    // A resize ends on :00 or :30, and never closer than 15 minutes to the start.
    expect(snapResize(11 * 60 + 50, 12 * 60 + 50, 20)).toBe(10);
    expect(snapResize(11 * 60 + 50, 12 * 60 + 50, -120)).toBe(-20);
  });
  it("lays out weeks Monday first", () => {
    expect(weekStart("2026-12-02")).toBe("2026-11-30");
    const grid = monthGrid("2026-12");
    expect(grid[0]).toBe("2026-11-30");
    expect(grid).toHaveLength(35);
    expect(grid.at(-1)).toBe("2027-01-03");
  });
});

describe("layoutLanes", () => {
  const L = (lane: number, lanes: number, group: number, hidden = false) => ({ lane, lanes, group, hidden });
  it("puts overlapping blocks side by side and leaves lone ones full width", () => {
    const l = layoutLanes([{ top: 60, height: 60 }, { top: 90, height: 60 }, { top: 300, height: 30 }]);
    expect(l).toEqual([L(0, 2, 0), L(1, 2, 0), L(0, 1, 1)]);
  });
  it("lets a short block share a column only with what it really overlaps", () => {
    // Standup 10:30 to 10:45 is drawn one slot tall (to 11:00): Quick sync at 11:00 has its own full width.
    expect(layoutLanes([{ top: 630, height: 15 }, { top: 660, height: 30 }])).toEqual([L(0, 1, 0), L(0, 1, 1)]);
    expect(layoutLanes([{ top: 0, height: 10 }, { top: 20, height: 10 }])).toEqual([L(0, 2, 0), L(1, 2, 0)]);
  });
  it("shows two lanes at most and hides the rest of a group behind a chip", () => {
    const l = layoutLanes([{ top: 720, height: 60 }, { top: 720, height: 60 }, { top: 720, height: 60 }]);
    expect(l.map(x => x.hidden)).toEqual([false, false, true]);
    expect(l.every(x => x.lanes === 2 && x.group === 0)).toBe(true);
  });
  it("shows one lane when the column is narrow", () => {
    expect(layoutLanes([{ top: 0, height: 60 }, { top: 0, height: 60 }], 1).map(x => x.hidden)).toEqual([false, true]);
  });
  it("a group that ends exactly when the next event begins stays a group of its own", () => {
    const l = layoutLanes([{ top: 0, height: 60 }, { top: 0, height: 60 }, { top: 0, height: 60 }, { top: 60, height: 60 }]);
    expect(l.map(x => x.group)).toEqual([0, 0, 0, 1]);
    expect(l.map(x => x.hidden)).toEqual([false, false, true, false]);
    expect(l[3].lanes).toBe(1);
  });
});

describe("threeDays", () => {
  it("is the date and the two after it, across a month end", () => {
    expect(threeDays("2026-12-30")).toEqual(["2026-12-30", "2026-12-31", "2027-01-01"]);
  });
});

describe("clock changes", () => {
  it("takes the first time round for a time in the repeated hour, in any zone", () => {
    expect(fromZoned(2026, 10, 25, 2, 30, "Europe/Berlin").toISOString()).toBe("2026-10-25T00:30:00.000Z");
    expect(fromZoned(2026, 11, 1, 1, 30, "America/New_York").toISOString()).toBe("2026-11-01T05:30:00.000Z");
    expect(fromZoned(2026, 10, 25, 3, 0, "Europe/Berlin").toISOString()).toBe("2026-10-25T02:00:00.000Z");
  });
  it("moves a time in a skipped hour forward and keeps ordinary times as they were", () => {
    expect(fromZoned(2026, 3, 29, 2, 30, "Europe/Berlin").toISOString()).toBe("2026-03-29T01:30:00.000Z");
    expect(fromZoned(2026, 12, 3, 9, 15, "Europe/Berlin").toISOString()).toBe("2026-12-03T08:15:00.000Z");
    expect(fromZoned(2026, 7, 3, 9, 15, "America/New_York").toISOString()).toBe("2026-07-03T13:15:00.000Z");
  });
  it("never gives a moved event a zero length across a clock change", () => {
    // 02:30 summer time to 02:30 winter time in Berlin: the same wall clock at both ends.
    const e = { start: "2026-10-25T00:30:00Z", end: "2026-10-25T01:30:00Z", all_day: false };
    for (const [days, minutes] of [[0, 0], [0, 30], [0, -30], [1, 0], [-1, 0]]) {
      const t = shiftedTimes(e, days, minutes, false, "Europe/Berlin");
      expect(new Date(t.end).getTime()).toBeGreaterThan(new Date(t.start).getTime());
    }
    const same = shiftedTimes(e, 0, 30, false, "Europe/Berlin");
    expect(new Date(same.end).getTime() - new Date(same.start).getTime()).toBe(3600_000);
  });
});

describe("resizing from the top edge", () => {
  it("snaps the new start to :00 or :30 and keeps the minimum length", () => {
    expect(snapResizeStart(11 * 60, 12 * 60, -50)).toBe(-60);
    expect(snapResizeStart(11 * 60, 12 * 60, 20)).toBe(30);
    expect(snapResizeStart(11 * 60, 12 * 60, 300)).toBe(30); // 11:30 is the latest, 15 minutes before the end
    expect(snapResizeStart(30, 120, -180)).toBe(-30); // never into the day before
    expect(snapResizeStart(11 * 60 + 30, 11 * 60 + 45, 60)).toBe(0); // already as short as it goes
  });
  it("moves only the start", () => {
    const e = { start: "2026-12-03T10:00:00Z", end: "2026-12-03T11:00:00Z", all_day: false };
    expect(shiftedTimes(e, 0, -30, "start", "UTC")).toEqual({ start: "2026-12-03T09:30:00Z", end: "2026-12-03T11:00:00Z" });
    expect(shiftedTimes(e, 0, 120, "start", "UTC")).toEqual({ start: "2026-12-03T10:45:00Z", end: "2026-12-03T11:00:00Z" });
  });
});

describe("packRows", () => {
  it("gives overlapping spans their own row and reuses a row once its span ended", () => {
    expect(packRows([{ from: 0, to: 5 }, { from: 2, to: 6 }, { from: 3, to: 4 }, { from: 5, to: 9 }, { from: 6, to: 8 }])).toEqual([0, 1, 2, 0, 1]);
    expect(packRows([])).toEqual([]);
  });
});
