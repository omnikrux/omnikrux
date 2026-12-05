import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { useState } from "react";
import { afterEach, describe, expect, it } from "vitest";

afterEach(cleanup);
import { DateField } from "./DateField";

function Host({ mode = "datetime", start = "2026-12-03T09:00" }: { mode?: "date" | "datetime" | "time"; start?: string }) {
  const [v, setV] = useState(start);
  return <><label htmlFor="f">When</label><DateField id="f" mode={mode} value={v} onChange={setV} zone="UTC" /><output data-testid="out">{v}</output></>;
}
const out = () => screen.getByTestId("out").textContent;

describe("DateField", () => {
  it("takes a typed date on Enter", async () => {
    render(<Host />);
    const box = screen.getByLabelText("When");
    await userEvent.clear(box);
    await userEvent.type(box, "2026-12-10 14:30{Enter}");
    expect(out()).toBe("2026-12-10T14:30");
  });
  it("flags what it cannot read and keeps the value", async () => {
    render(<Host />);
    const box = screen.getByLabelText("When");
    await userEvent.clear(box);
    await userEvent.type(box, "whenever{Enter}");
    expect(screen.getByRole("alert").textContent).toMatch(/Not a date/);
    expect(out()).toBe("2026-12-03T09:00");
  });
  it("picks by keyboard alone: open, arrows, Enter, Escape returns focus", async () => {
    render(<Host />);
    const box = screen.getByLabelText("When");
    box.focus();
    await userEvent.keyboard("{ArrowDown}");
    const dlg = screen.getByRole("dialog");
    expect(dlg).toBeTruthy();
    expect(document.activeElement?.getAttribute("aria-label")).toBe("Thursday 3 December 2026");
    await userEvent.keyboard("{ArrowRight}{ArrowDown}{Enter}");
    expect(out()).toBe("2026-12-11T09:00"); // keeps the time
    fireEvent.keyDown(document.activeElement!, { key: "Escape" });
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(document.activeElement).toBe(box);
  });
  it("steps the time by 30 minutes and picks from the list", async () => {
    render(<Host />);
    await userEvent.click(screen.getByLabelText("Choose date and time"));
    await userEvent.click(screen.getByLabelText("30 minutes later"));
    expect(out()).toBe("2026-12-03T09:30");
    await userEvent.click(screen.getByRole("option", { name: "14:00" }));
    expect(out()).toBe("2026-12-03T14:00");
  });
  it("date only closes after a day is chosen", async () => {
    render(<Host mode="date" start="2026-12-03" />);
    await userEvent.click(screen.getByLabelText("Choose date"));
    await userEvent.click(screen.getByLabelText("Friday 4 December 2026"));
    expect(out()).toBe("2026-12-04");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("counts +2h from the partner start, not from now", async () => {
    function Pair() {
      const [v, setV] = useState("2026-12-03T10:00");
      return <><label htmlFor="e">End</label><DateField id="e" mode="datetime" value={v} onChange={setV} zone="UTC" partner="2026-12-03T09:00" /><output data-testid="out">{v}</output></>;
    }
    render(<Pair />);
    const box = screen.getByLabelText("End");
    await userEvent.clear(box);
    await userEvent.type(box, "+2h{Enter}");
    expect(out()).toBe("2026-12-03T11:00");
  });
});
