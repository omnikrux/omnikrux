import { act, cleanup, render, screen } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import type { EventInfo } from "../../api/types";
import { EventsTable } from "./EventsTable";

afterEach(() => { cleanup(); vi.useRealTimers(); });

const event = (last_seen: string): EventInfo => ({ type: "Warning", reason: "BackOff", message: "x", count: 1, last_seen }) as EventInfo;

it("ages move on while the inspector stays open", () => {
  vi.useFakeTimers();
  vi.setSystemTime(new Date("2026-01-01T12:00:00Z"));
  render(<EventsTable events={[event("2026-01-01T11:58:00Z")]} error={null} />);
  const before = screen.getByTitle("2026-01-01T11:58:00Z").textContent;
  act(() => { vi.advanceTimersByTime(5 * 60_000); });
  expect(screen.getByTitle("2026-01-01T11:58:00Z").textContent).not.toBe(before);
});

it("names the event type for assistive technology", () => {
  render(<EventsTable events={[event("2026-01-01T11:58:00Z")]} error={null} />);
  expect(screen.getByRole("img", { name: "Warning" })).toBeTruthy();
});
