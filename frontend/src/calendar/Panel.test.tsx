import { act, render, renderHook, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";
import Panel, { askToDiscard, useDiscardGuard } from "./Panel";
import { DateField } from "./picker/DateField";

describe("date the box cannot read", () => {
  it("is never saved as the old date: nothing is sent and the box has the focus", async () => {
    const onSubmit = vi.fn();
    const view = render(<Panel label="Thing" title="Thing" onClose={() => {}} onSubmit={onSubmit} footer={<button type="submit">Save</button>}>
      <label htmlFor="d">Date</label><DateField id="d" mode="date" zone="UTC" value="2026-12-24" onChange={() => {}} />
    </Panel>);
    const box = screen.getByLabelText("Date");
    await userEvent.clear(box);
    await userEvent.type(box, "31 Feb 2026");
    await userEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(onSubmit).not.toHaveBeenCalled();
    expect(document.activeElement).toBe(box);
    view.unmount(); // the panel registry is shared with the next test
  });
});

describe("discard guard", () => {
  it("asks the newest form holding text first, and every form stays registered after another closes", () => {
    const older = renderHook(() => useDiscardGuard(true, () => {}));
    const newer = renderHook(() => useDiscardGuard(true, () => {}));
    let held = false;
    act(() => { held = askToDiscard(); });
    expect(held).toBe(true);
    expect(newer.result.current.asking).toBe(true);
    expect(older.result.current.asking).toBe(false);
    newer.unmount();
    act(() => { held = askToDiscard(); });
    expect(older.result.current.asking).toBe(true);
    older.unmount();
    expect(askToDiscard()).toBe(false);
  });

  it("skips a form with no typed text", () => {
    const older = renderHook(() => useDiscardGuard(true, () => {}));
    const newer = renderHook(() => useDiscardGuard(false, () => {}));
    act(() => { askToDiscard(); });
    expect(older.result.current.asking).toBe(true);
    expect(newer.result.current.asking).toBe(false);
    older.unmount(); newer.unmount();
  });
});
