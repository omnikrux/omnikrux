import { describe, expect, it } from "vitest";
import { dayItems, hasItems, onCallLine, type ViewData } from "./items";

const view = (query: string) => ({
  zone: "UTC", today: "2026-12-07", query, events: [], tasks: [], windows: [],
  show: { events: true, tasks: true, checklists: true, windows: true, oncall: true },
  pto: [{ id: "p1", person_id: "me", kind: "vacation", state: "approved", mine: true, start_date: "2026-12-07", end_date: "2026-12-08", note: "With Ana" }],
  rota: [{ name: "Bob", starts_at: "2026-12-07T00:00:00Z", ends_at: "2026-12-08T00:00:00Z" }],
}) as unknown as ViewData;

describe("days off of others", () => {
  const off = { person_id: "bo", start_date: "2026-12-07", end_date: "2026-12-08" };
  // The approver's own answer from the server holds the type and the note; the shared calendar shows neither.
  const d = (query: string) => ({ ...view(query), peopleNames: { bo: "Bo" }, pto: [{ id: "a", ...off }, { id: "b", ...off, kind: "sick", state: "approved", note: "flu", mine: false }] }) as unknown as ViewData;
  it("say only who is away, and search finds nothing more", () => {
    expect(dayItems(d(""), "2026-12-07").pto.map(p => [p.text, p.note])).toEqual([["Bo away", undefined], ["Bo away", undefined]]);
    expect(dayItems(d("bo"), "2026-12-07").pto).toHaveLength(2);
    for (const q of ["flu", "sick"]) expect(dayItems(d(q), "2026-12-07").pto).toHaveLength(0);
  });
});

describe("calendar search", () => {
  it("filters days off and the on call line", () => {
    expect(dayItems(view(""), "2026-12-07").pto).toHaveLength(1);
    expect(dayItems(view("ana"), "2026-12-07").pto).toHaveLength(1);
    expect(dayItems(view("zzz"), "2026-12-07").pto).toHaveLength(0);
    expect(onCallLine(view("bob"), "2026-12-07")).toBe("Bob");
    expect(onCallLine(view("zzz"), "2026-12-07")).toBeNull();
    // a day off or an on call match is a result, so no "nothing matched" next to it
    expect(hasItems(view("ana"), "2026-12-07")).toBe(true);
    expect(hasItems(view("bob"), "2026-12-07")).toBe(true);
    expect(hasItems(view("zzz"), "2026-12-07")).toBe(false);
    expect(hasItems(view(""), "2026-12-07")).toBe(false);
  });
});
