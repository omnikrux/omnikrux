import { describe, expect, it } from "vitest";
import { dataStarts } from "./dataStart";

const range = { start: 1000, end: 5000 };
const s = (...points: Array<[number, number | null]>) => ({ points });

describe("dataStarts", () => {
  it("names the start when every series begins after the first quarter", () => {
    expect(dataStarts([s([3000, 1], [4000, 2]), s([3500, 1])], range)).toMatch(/^Data starts .+\.$/);
  });
  it("is silent when one series starts early, or the data starts in the first quarter", () => {
    expect(dataStarts([s([3000, 1]), s([1200, 1], [1300, 1])], range)).toBeNull();
    expect(dataStarts([s([2000, 1])], range)).toBeNull();
  });
  it("ignores gaps and empty answers", () => {
    expect(dataStarts([], range)).toBeNull();
    expect(dataStarts([s([1000, null], [1100, 1])], range)).toBeNull();
  });
});
