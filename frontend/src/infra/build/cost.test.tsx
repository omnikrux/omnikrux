import { render } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { CostHead, about, lineText, signed } from "./Cost";
import type { Cost } from "./api";

const base: Cost = { monthly_usd: null, unpriced: 0, reason: null, link: null, usage_based: false, listed_at: null };
const text = (c: Cost, change = false) => render(<CostHead cost={c} change={change} />).container.textContent;

describe("what a cost line says", () => {
  it("prices one environment, and a change with its sign", () => {
    expect(about({ ...base, monthly_usd: 30.2, of: 2 })).toBe("About $30.20/mo");
    expect(text({ ...base, monthly_usd: 41.61, of: 2 }, true)).toContain("Monthly change: +$41.61 (estimate)");
    expect(text({ ...base, monthly_usd: -12, of: 2 }, true)).toContain("Monthly change: -$12.00 (estimate)");
  });
  it("never makes a total out of nothing priced", () => {
    expect(about({ ...base, monthly_usd: 0, unpriced: 3, of: 3 })).toBe("Price not known for 3 of 3 resources");
  });
  it("says what a partly known total leaves out", () => {
    expect(text({ ...base, monthly_usd: 30.2, unpriced: 1, of: 3 })).toContain("About $30.20/mo, 1 resource not priced");
  });
  it("shows a real zero as a zero, and a large total with separators", () => {
    expect(about({ ...base, monthly_usd: 0, of: 2 })).toBe("About $0.00/mo");
    expect(about({ ...base, monthly_usd: 1234567.891, of: 2 })).toBe("About $1,234,567.89/mo");
    expect(signed(0.001)).toBe("$0");
  });
  it("says usage and the reason a price is missing", () => {
    expect(about({ ...base, monthly_usd: 4, usage_based: true, of: 1 })).toBe("About $4.00/mo plus usage");
    expect(about({ ...base, reason: "type not priced yet" })).toBe("No price: type not priced yet");
    expect(lineText({ monthly_usd: null, usage_based: true, unit: "$0.023 per GB", reason: null } as never)).toBe("plus usage at $0.023 per GB");
  });
});
