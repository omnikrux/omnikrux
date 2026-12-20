import { act, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { PanelLoading } from "./PanelState";

afterEach(() => vi.useRealTimers());

it("a panel that loads for a few seconds says a shorter time range is faster", () => {
  vi.useFakeTimers();
  render(<PanelLoading />);
  expect(screen.getByText("Loading…")).toBeTruthy();
  act(() => { vi.advanceTimersByTime(6000); });
  expect(screen.getByText("Still loading. A shorter time range is faster.")).toBeTruthy();
});
