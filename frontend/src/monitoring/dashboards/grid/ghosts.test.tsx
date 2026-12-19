import { afterEach, describe, expect, it } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { Ghosts, fieldChanges } from "./Ghosts";

afterEach(cleanup);

const p1 = { id: "p-1", title: "CPU", layout: { x: 0, y: 0, w: 12, h: 6 }, alert: { threshold: 80 } };
const proposal = {
  id: "x", app: "monitoring", kind: "dashboard_save", title: "Save",
  before: { panels: [p1] },
  after: { panels: [{ ...p1, alert: { threshold: 90 } }, { id: "p-2", title: "Memory", layout: { x: 12, y: 0, w: 12, h: 6 } }] },
};

describe("Ghosts", () => {
  it("draws a new panel dashed and a changed field beside the old one", () => {
    render(<Ghosts proposals={[proposal]} />);
    expect(screen.getByLabelText("Proposed new panel: Memory").getAttribute("data-ghost")).toBe("new");
    const changed = screen.getByLabelText("Proposed changes to CPU");
    expect(changed.textContent).toContain("alert.threshold");
    expect(changed.textContent).toContain("80 90");
  });
  it("draws nothing for a plan that changes no panel", () => {
    const { container } = render(<Ghosts proposals={[{ ...proposal, after: proposal.before }]} />);
    expect(container.innerHTML).toBe("");
  });
  it("lists leaf differences", () => {
    expect(fieldChanges({ a: { b: 1 }, c: 2 }, { a: { b: 1 }, c: 3 })).toEqual([{ path: "c", old: 2, now: 3 }]);
  });
});

describe("Ghosts, removals and moves", () => {
  it("shows a removed panel and the new place of a moved one", () => {
    const moved = { ...p1, layout: { x: 6, y: 0, w: 12, h: 6 } };
    const gone = { id: "p-3", title: "Disk", layout: { x: 0, y: 6, w: 12, h: 6 } };
    render(<Ghosts proposals={[{ ...proposal, before: { panels: [p1, gone] }, after: { panels: [moved] } }]} />);
    expect(screen.getByLabelText("Proposed removal: Disk").getAttribute("data-ghost")).toBe("removed");
    expect(screen.getByLabelText("Proposed place for CPU").getAttribute("data-ghost")).toBe("moved");
  });
});
