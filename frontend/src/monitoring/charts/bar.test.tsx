import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import ChartView from "./index";
import { dataOf, panelOf, RANGE, series } from "./panelFixtures";

afterEach(cleanup);

describe("bar panel", () => {
  const s = [series("web", [2, 4]), series("db", [1, 8])];
  it("labels bars with their names and values", () => {
    render(<ChartView panel={panelOf("bar", { unit: "bytes" })} data={dataOf(s)} range={RANGE} animate={false} changeId={0} />);
    expect(screen.getByText("web")).toBeTruthy();
    expect(screen.getByText("4 B")).toBeTruthy();
    expect(screen.getByText("db")).toBeTruthy();
    expect(screen.getByText("8 B")).toBeTruthy();
    expect(document.querySelectorAll("svg")).toHaveLength(2);
  });

  it("shows only the value when every row carries the same single label", () => {
    const phases = [series("phase=Pending", [2]), series("phase=Running", [9])];
    const { unmount } = render(<ChartView panel={panelOf("bar")} data={dataOf(phases)} range={RANGE} animate={false} changeId={0} />);
    expect(screen.getByText("Pending").getAttribute("title")).toBe("phase=Pending");
    expect(screen.queryByText("phase=Pending")).toBeNull();
    unmount();
    const mixed = [series("phase=Pending", [2]), series("ns=web", [9])];
    render(<ChartView panel={panelOf("bar")} data={dataOf(mixed)} range={RANGE} animate={false} changeId={0} />);
    expect(screen.getByText("phase=Pending")).toBeTruthy();
  });

  it("gives each bar its own series colour", () => {
    const five = ["a", "b", "c", "d", "e"].map((n) => series(n, [1]));
    render(<ChartView panel={panelOf("bar")} data={dataOf(five)} range={RANGE} animate={false} changeId={0} />);
    const colors = [...document.querySelectorAll<HTMLElement>('[data-tone="none"]')].map((li) => li.style.color);
    expect(colors).toHaveLength(5);
    expect(new Set(colors).size).toBe(5);
    expect(colors).not.toContain("var(--ok)");
    expect(colors).not.toContain("var(--warn)");
  });

  it("draws vertical bars and threshold colours", () => {
    render(
      <ChartView
        panel={panelOf("bar", { orientation: "vertical", thresholds: [{ value: 5, color: "bad" }] })}
        data={dataOf(s)}
        range={RANGE}
        animate={false}
        changeId={0}
      />,
    );
    expect(document.querySelectorAll('[data-tone="bad"]')).toHaveLength(1);
  });

  it("scales all-negative values from zero and mixed signs either side of it", () => {
    const rect = () => [...document.querySelectorAll("rect")].filter((r) => r.getAttribute("class")?.includes("barFill"));
    render(<ChartView panel={panelOf("bar")} data={dataOf([series("a", [-2]), series("b", [-8])])} range={RANGE} animate={false} changeId={0} />);
    const [a, b] = rect();
    expect(Number(b.getAttribute("width"))).toBeCloseTo(100);
    expect(Number(a.getAttribute("width"))).toBeCloseTo(25);
    expect(Number(a.getAttribute("x"))).toBeCloseTo(75);
    cleanup();
    render(<ChartView panel={panelOf("bar")} data={dataOf([series("p", [6]), series("n", [-2])])} range={RANGE} animate={false} changeId={0} />);
    const [p, n] = rect();
    expect(Number(p.getAttribute("x"))).toBeCloseTo(25);
    expect(Number(p.getAttribute("width"))).toBeCloseTo(75);
    expect(Number(n.getAttribute("x"))).toBeCloseTo(0);
    expect(Number(n.getAttribute("width"))).toBeCloseTo(25);
  });
});

describe("percent bars", () => {
  it("a percent bar at 8.88 % fills under a tenth of the track", () => {
    const fills = () => [...document.querySelectorAll("rect")].filter((r) => r.getAttribute("class")?.includes("barFill"));
    render(<ChartView panel={panelOf("bar", { unit: "percentunit" })} data={dataOf([series("n1", [0.0888]), series("n2", [0.05])])} range={RANGE} animate={false} changeId={0} />);
    const [n1, n2] = fills();
    expect(Number(n1.getAttribute("width"))).toBeCloseTo(8.88);
    expect(Number(n1.getAttribute("width"))).toBeLessThan(10);
    expect(Number(n2.getAttribute("width"))).toBeCloseTo(5);
    expect(screen.getByText("8.88%")).toBeTruthy();
    // Over 100 %, the scale grows with the value.
    cleanup();
    render(<ChartView panel={panelOf("bar", { unit: "percentunit" })} data={dataOf([series("a", [2]), series("b", [1])])} range={RANGE} animate={false} changeId={0} />);
    const [a, b] = fills();
    expect(Number(a.getAttribute("width"))).toBeCloseTo(100);
    expect(Number(b.getAttribute("width"))).toBeCloseTo(50);
  });

  it("shows the 50 biggest bars of a huge panel and counts the rest", () => {
    const many = Array.from({ length: 5000 }, (_, i) => series(`s${i}`, [i]));
    render(<ChartView panel={panelOf("bar")} data={dataOf(many)} range={RANGE} animate={false} changeId={0} />);
    expect(document.querySelectorAll("li[data-tone]")).toHaveLength(50);
    expect(screen.getByText("s4999")).toBeTruthy();
    expect(screen.queryByText("s0")).toBeNull();
    expect(screen.getByText("and 4950 more")).toBeTruthy();
  });
});
