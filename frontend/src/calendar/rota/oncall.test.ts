import { describe, expect, it } from "vitest";
import type { PtoOut } from "../api/types";
import { balance, covered, gaps, isAway, onCallAt, onCallOnDay, ptoClashes, ptoStatus, segments, workdays, workdaysByYear } from "./oncall";

const at = (t: string) => new Date(t);
// Maria Primary for a week from Mon 7 Dec 09:00 (UTC zone), Andrei Secondary for one day, Elena overrides Wednesday.
const maria = { id: "s1", person_id: "pm", name: "Maria", role: "primary" as const, override_of: null, starts_at: "2026-12-07T09:00:00Z", ends_at: "2026-12-14T09:00:00Z", added_at: "2026-12-01T00:00:00Z" };
const andrei = { id: "s2", person_id: "pa", name: "Andrei", role: "secondary" as const, override_of: null, starts_at: "2026-12-09T09:00:00Z", ends_at: "2026-12-10T09:00:00Z", added_at: "2026-12-01T00:00:00Z" };
const elena = { id: "s3", person_id: "pe", name: "Elena", role: "primary" as const, override_of: "s1", starts_at: "2026-12-09T09:00:00Z", ends_at: "2026-12-10T09:00:00Z", added_at: "2026-12-02T00:00:00Z" };
const rota = [maria, andrei, elena];

describe("override resolution", () => {
  it("lets an override win over the shift it covers", () => {
    expect(onCallAt(rota, at("2026-12-09T12:00:00Z"))?.name).toBe("Elena");
    expect(onCallAt(rota, at("2026-12-09T12:00:00Z"))?.until).toEqual(at("2026-12-10T09:00:00Z"));
    expect(onCallAt(rota, at("2026-12-08T12:00:00Z"))?.until).toEqual(at("2026-12-09T09:00:00Z"));
    expect(onCallAt(rota, at("2026-12-10T09:00:00Z"))?.name).toBe("Maria");
    expect(onCallAt(rota, at("2026-12-07T08:59:00Z"))).toBeNull();
  });
  it("keeps the latest added shift winning between plain shifts and keeps roles apart", () => {
    const dan = { ...maria, id: "s4", name: "Dan", starts_at: "2026-12-08T00:00:00Z", ends_at: "2026-12-09T00:00:00Z", added_at: "2026-12-02T00:00:00Z" };
    expect(onCallAt([maria, dan], at("2026-12-08T12:00:00Z"))?.name).toBe("Dan");
    expect(segments(rota, "secondary", at("2026-12-01T00:00:00Z"), at("2026-12-31T00:00:00Z")).map(s => s.shift.name)).toEqual(["Andrei"]);
    expect(onCallOnDay(rota, "2026-12-09", "UTC")).toEqual(["Maria", "Elena"]);
  });
  it("greys the overridden part of the original shift", () => {
    expect(covered(rota, maria)).toEqual([{ start: at("2026-12-09T09:00:00Z"), end: at("2026-12-10T09:00:00Z") }]);
    expect(covered(rota, elena)).toEqual([]);
  });
});

describe("gaps", () => {
  it("finds times with no Primary, and none on an empty rota", () => {
    expect(gaps(rota, at("2026-12-06T00:00:00Z"), at("2026-12-15T00:00:00Z"))).toEqual([
      { start: at("2026-12-06T00:00:00Z"), end: at("2026-12-07T09:00:00Z") },
      { start: at("2026-12-14T09:00:00Z"), end: at("2026-12-15T00:00:00Z") },
    ]);
    expect(gaps([andrei], at("2026-12-06T00:00:00Z"), at("2026-12-15T00:00:00Z"))).toEqual([]);
    expect(gaps(rota, at("2026-12-08T00:00:00Z"), at("2026-12-12T00:00:00Z"))).toEqual([]);
  });
});

const pto = (start_date: string, end_date: string, kind: PtoOut["kind"] = "vacation"): PtoOut => ({ id: start_date, person_id: "pm", kind, start_date, end_date, note: "", version: "v1", state: "approved", reason: "", decided_by: null, mine: true });

describe("days off", () => {
  it("counts weekdays only and splits at the year end", () => {
    expect(workdays("2026-12-24", "2026-12-31")).toBe(6);
    expect(workdaysByYear("2026-12-28", "2027-01-05")).toEqual({ "2026": 4, "2027": 3 });
    expect(workdays("2026-12-26", "2026-12-27")).toBe(0);
  });
  it("counts each type apart: Vacation and National days have their own balance, Sick and Other none", () => {
    const rows = [pto("2026-12-24", "2026-12-31"), pto("2026-11-09", "2026-11-09", "sick"), pto("2026-06-02", "2026-06-02", "other"), pto("2026-12-30", "2027-01-04")];
    // 24 to 31 Dec: 6; 30 and 31 Dec of the last one: 2 (its 1 and 4 Jan count in 2027). Other and Sick stay out.
    expect(balance(rows, 2026, 25, "2026-12-04")).toEqual({ allowed: 25, taken: 0, planned: 8, waiting: 0, used: 8, left: 17 });
    const nat = [...rows, pto("2026-12-07", "2026-12-12", "national")];
    expect(balance(nat, 2026, 25, "2026-12-04").used).toBe(8);
    expect(balance(nat, 2026, 10, "2026-12-04", "national")).toEqual({ allowed: 10, taken: 0, planned: 5, waiting: 0, used: 5, left: 5 });
    expect(balance(rows, 2026, 0, "2026-12-04", "other").taken).toBe(1);
    expect(balance(rows, 2027, 25, "2026-12-04").used).toBe(2);
    expect(balance([pto("2026-12-01", "2026-12-08")], 2026, 25, "2026-12-04")).toMatchObject({ taken: 3, planned: 3 });
  });
  it("counts what waits apart from what is left, and what was rejected not at all", () => {
    const rows: PtoOut[] = [pto("2026-12-07", "2026-12-08"), { ...pto("2026-12-14", "2026-12-16"), state: "requested" }, { ...pto("2026-12-21", "2026-12-22"), state: "rejected" }];
    expect(balance(rows, 2026, 25, "2026-12-04")).toEqual({ allowed: 25, taken: 0, planned: 2, waiting: 3, used: 2, left: 23 });
    expect(rows.map(r => ptoStatus(r, "2026-12-07"))).toEqual(["Now", "Waiting", "Rejected"]);
    expect(rows.filter(isAway)).toHaveLength(1);
    expect(isAway({ id: "x", person_id: "p", start_date: "2026-12-07", end_date: "2026-12-08" })).toBe(true); // all a stranger gets
  });
  it("warns when Me is on call during days off, for the part nobody covers", () => {
    const off = [pto("2026-12-09", "2026-12-09")];
    expect(ptoClashes([maria], off, "pm", "UTC").map(c => c.shift.id)).toEqual(["s1"]);
    // Elena covers from 09:00, so only the morning of that day still clashes.
    expect(ptoClashes(rota, off, "pm", "UTC").map(c => [c.start, c.end])).toEqual([[at("2026-12-09T00:00:00Z"), at("2026-12-09T09:00:00Z")]]);
    expect(ptoClashes([maria], off, null, "UTC")).toEqual([]);
  });
});

describe("names", () => {
  it("gives initials that ignore tags and symbols", async () => {
    const { initials, overlapList } = await import("./bits");
    expect(initials("Ben <b>")).toBe("B");
    expect(initials("Ana-Maria Popescu")).toBe("AP");
    expect(initials("  ")).toBe("");
    const o = (d: number) => ({ role: "primary" as const, start: new Date(Date.UTC(2026, 11, d, 9)), end: new Date(Date.UTC(2026, 11, d, 18)) });
    expect(overlapList([o(1)], "UTC")).toBe("Primary Tue 1 Dec 09:00 to Tue 1 Dec 18:00");
    expect(overlapList([o(1), o(2), o(3), o(4), o(5)], "UTC")).toMatch(/Tue 1 Dec 09:00.*, Primary Wed 2 Dec.*, Primary Thu 3 Dec.* and 2 more$/);
  });
});
