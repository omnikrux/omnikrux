import { describe, expect, it } from "vitest";
import type { EventOut } from "./api/types";
import { agoText, isStale, layoutLanes, monthGrid, onCallAt, placeEvent, weekStart } from "./time";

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
  });
  it("warns past three minutes", () => {
    expect(isStale("2026-12-02T10:00:00Z", new Date("2026-12-02T10:03:01Z"))).toBe(true);
    expect(isStale("2026-12-02T10:00:00Z", new Date("2026-12-02T10:02:59Z"))).toBe(false);
  });
  it("hands over on Monday 09:00 local", () => {
    const weeks = [{ week_start: "2026-11-30", name: "Maria" }, { week_start: "2026-12-07", name: "Dan" }];
    expect(onCallAt(weeks, new Date("2026-12-07T07:59:00Z"), "Europe/Berlin")?.name).toBe("Maria");
    expect(onCallAt(weeks, new Date("2026-12-07T08:00:00Z"), "Europe/Berlin")?.name).toBe("Dan");
    expect(onCallAt(weeks, new Date("2027-01-01T08:00:00Z"), "Europe/Berlin")).toBeNull();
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
  it("puts overlapping blocks side by side and leaves lone ones full width", () => {
    const l = layoutLanes([{ top: 60, height: 60 }, { top: 90, height: 60 }, { top: 300, height: 30 }]);
    expect(l).toEqual([{ lane: 0, lanes: 2 }, { lane: 1, lanes: 2 }, { lane: 0, lanes: 1 }]);
  });
  it("counts a short block by the height it is drawn with", () => {
    expect(layoutLanes([{ top: 0, height: 10 }, { top: 20, height: 10 }])).toEqual([{ lane: 0, lanes: 2 }, { lane: 1, lanes: 2 }]);
  });
});
