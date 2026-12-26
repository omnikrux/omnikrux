import { describe, expect, it } from "vitest";
import * as when from "../../design/when";
import { readTask } from "./quickTask";

const NOW = new Date(2026, 11, 26, 0, 5); // Saturday 26 December, just after midnight
const read = (t: string, keep = false) => readTask(t, NOW, when, keep);

describe("readTask", () => {
  it("reads a date at the end, with its weekday", () => {
    expect(read("task call bank fri")).toEqual({ title: "call bank", due: "2027-01-01", label: "Friday 1 January 2027" });
  });
  it("saves no date when there is none", () => {
    expect(read("task call bank")).toEqual({ title: "call bank", due: null, label: "No date" });
  });
  it("reads only a tail that is one whole date", () => {
    expect(read("task buy sun cream")?.due).toBeNull();
    expect(read("task meet at 3 may street")?.due).toBeNull();
    expect(read("task pay rent 3 jan")).toMatchObject({ title: "pay rent", due: "2027-01-03", label: "Sunday 3 January 2027" });
    expect(read("task pay rent 3 jan 2026")?.due).toBe("2026-01-03"); // a year typed is kept
  });
  it("keeps at least one word as the title, and Tab keeps them all", () => {
    expect(read("task fri")).toEqual({ title: "fri", due: null, label: "No date" });
    expect(read("task call bank fri", true)).toEqual({ title: "call bank fri", due: null, label: "No date" });
  });
  it("a version number stays in the title", () => {
    expect(read("task upgrade grafana 11.3")).toEqual({ title: "upgrade grafana 11.3", due: null, label: "No date" });
    expect(read("task pay 11/3")?.due).not.toBeNull();
  });
  it("cuts the title to what the task form allows", () => {
    expect(read(`task ${"a".repeat(300)}`)?.title).toHaveLength(200);
  });
  it("takes the Friday of the person's own day, not a UTC one", () => {
    expect(read("task x today")?.due).toBe("2026-12-26");
  });
  it("is not a task without words after it", () => {
    expect(read("task")).toBeNull();
    expect(read("tasks call")).toBeNull();
  });
});
