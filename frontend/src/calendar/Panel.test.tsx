import { act, renderHook } from "@testing-library/react";
import { describe, expect, it } from "vitest";
import { askToDiscard, useDiscardGuard } from "./Panel";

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
