import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import CalendarApp from "../CalendarApp";

const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
let calls: { url: string; method: string }[];
let windows: object[];
let when = new Date("2026-12-22T12:00:00Z");

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(when);
  calls = [];
  windows = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, method: init?.method ?? "GET" });
    const answer = (v: unknown) => ({ ok: true, status: 200, json: async () => v, text: async () => "" }) as Response;
    if (url.startsWith("/api/calendar/events?")) return answer({ calendars: [], events: [] });
    if (url.startsWith("/api/calendar/tasks")) return answer({ tasks: [], labels: [] });
    if (url.startsWith("/api/calendar/windows")) return answer(windows);
    if (url.startsWith("/api/calendar/oncall")) return answer([{ week_start: "2026-12-21", name: "Mira" }]);
    if (url.startsWith("/api/calendar/checklists")) return answer([]);
    if (url.startsWith("/api/calendar/status")) return answer({ zone, dropped: [], reminder_problems: [] });
    if (url.startsWith("/api/calendar/channels")) return answer({ channels: [], default_id: null });
    return answer(null);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

async function open() {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CalendarApp onOpenSettings={vi.fn()} /></QueryClientProvider>);
  const user = userEvent.setup({ advanceTimers: ms => vi.advanceTimersByTime(ms) });
  await user.click(screen.getByRole("tab", { name: "On-call and windows" }));
  return user;
}

describe("On-call and windows", () => {
  it("refuses a non-Monday rota week before sending", async () => {
    const user = await open();
    await screen.findByText("Mira");
    await user.type(screen.getByLabelText("Week starting"), "2026-12-23");
    await user.type(screen.getByLabelText("Name on call"), "Ola");
    await user.click(screen.getByRole("button", { name: "Add week" }));
    expect(await screen.findByText(/Pick a Monday/)).toBeTruthy();
    expect(calls.some(c => c.method === "PUT" && c.url.includes("/oncall/"))).toBe(false);
  });

  it("labels a window by its time, not a stored status", async () => {
    windows = [
      { id: "w1", kind: "maintenance", title: "Past", notes: "", starts_at: "2026-12-20T22:00:00Z", ends_at: "2026-12-20T23:00:00Z", change_ref: null, systems: [], linked_task_id: null },
      { id: "w2", kind: "maintenance", title: "Later", notes: "", starts_at: "2026-12-30T22:00:00Z", ends_at: "2026-12-30T23:00:00Z", change_ref: null, systems: [], linked_task_id: null },
    ];
    await open();
    const past = (await screen.findByRole("button", { name: /Past/ }));
    expect(within(past).getByText("Ended")).toBeTruthy();
    expect(within(screen.getByRole("button", { name: /Later/ })).getByText("Planned")).toBeTruthy();
  });

  it("marks the freeze week on the rota", async () => {
    windows = [{ id: "f1", kind: "freeze", title: "Year end", notes: "", start_date: "2026-12-21", end_date: "2027-01-03", applies_to: null, exceptions: null }];
    await open();
    expect(await screen.findByText("Freeze week")).toBeTruthy();
    expect(screen.getByText("On call now")).toBeTruthy();
  });

  it("draws a freeze as a band on each day of the week", async () => {
    windows = [{ id: "f1", kind: "freeze", title: "Year end", notes: "", start_date: "2026-12-21", end_date: "2027-01-03", applies_to: null, exceptions: null }];
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CalendarApp onOpenSettings={vi.fn()} /></QueryClientProvider>);
    expect((await screen.findAllByRole("button", { name: "Freeze: Year end" })).length).toBe(7);
  });
});
