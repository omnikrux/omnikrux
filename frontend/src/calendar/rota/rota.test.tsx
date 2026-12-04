import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const typeDate = (el: HTMLElement, text: string) => { fireEvent.change(el, { target: { value: text } }); fireEvent.blur(el); };
import { FOUR_COLUMNS } from "../testColumns";
import CalendarApp from "../CalendarApp";

const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
let calls: { url: string; method: string; body?: Record<string, unknown> }[];
let windows: object[];
let when = new Date("2026-12-22T12:00:00Z");

beforeEach(() => {
  localStorage.clear();
  vi.useFakeTimers({ toFake: ["Date"] });
  vi.setSystemTime(when);
  calls = [];
  windows = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    calls.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (v: unknown) => ({ ok: true, status: 200, json: async () => v, text: async () => "" }) as Response;
    if (url.startsWith("/api/calendar/events?")) return answer({ calendars: [], events: [] });
    if (url === "/api/calendar/columns") return answer(FOUR_COLUMNS);
    if (url.startsWith("/api/calendar/tasks")) return answer({ tasks: [], labels: [] });
    if (url.startsWith("/api/calendar/windows")) return answer(windows);
    if (url.startsWith("/api/calendar/oncall")) return answer([{ id: "o_1", name: "Mira", starts_at: "2026-12-21T09:00:00Z", ends_at: "2026-12-28T09:00:00Z", added_at: "2026-12-01T00:00:00Z" }]);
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
  await user.click(screen.getByRole("tab", { name: "On call" }));
  return user;
}

describe("On call", () => {
  it("adds a shift that starts on a Tuesday and lasts one day", async () => {
    const user = await open();
    await screen.findAllByText("Mira");
    await user.click(screen.getByRole("button", { name: "Add shift" }));
    const drawer = within(screen.getByRole("dialog", { name: "Add shift" }));
    await user.type(drawer.getByLabelText("Names on call"), "Ola");
    typeDate(drawer.getByLabelText("Shift starts"), "2026-12-22T09:00");
    await user.click(drawer.getByRole("button", { name: /One day/ }));
    await user.click(drawer.getByRole("button", { name: "Add shift" }));
    await waitFor(() => expect(calls.some(c => c.method === "POST" && c.url === "/api/calendar/oncall")).toBe(true));
    const sent = calls.find(c => c.method === "POST" && c.url === "/api/calendar/oncall")!.body!;
    expect(sent.names).toEqual(["Ola"]);
    expect(new Date(sent.ends_at as string).getTime() - new Date(sent.starts_at as string).getTime()).toBe(24 * 3600 * 1000);
    expect(screen.queryByText(/Pick a Monday/)).toBeNull();
  });

  it("refuses a shift that ends before it starts", async () => {
    const user = await open();
    await screen.findAllByText("Mira");
    await user.click(screen.getByRole("button", { name: "Add shift" }));
    const drawer = within(screen.getByRole("dialog", { name: "Add shift" }));
    await user.type(drawer.getByLabelText("Names on call"), "Ola");
    typeDate(drawer.getByLabelText("Shift starts"), "2026-12-22T09:00");
    typeDate(drawer.getByLabelText("Shift ends"), "2026-12-21T09:00");
    await user.click(drawer.getByRole("button", { name: "Add shift" }));
    expect(await screen.findByText(/end must be after the start/)).toBeTruthy();
    expect(calls.some(c => c.method === "POST")).toBe(false);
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
    windows = [{ id: "f1", kind: "code_freeze", title: "Year end", notes: "", start_date: "2026-12-21", end_date: "2027-01-03", applies_to: null, exceptions: null }];
    await open();
    expect(await screen.findByText("Freeze")).toBeTruthy();
    expect(screen.getByText("On call now")).toBeTruthy();
  });

  it("draws a freeze as a band on each day of the week", async () => {
    windows = [{ id: "f1", kind: "code_freeze", title: "Year end", notes: "", start_date: "2026-12-21", end_date: "2027-01-03", applies_to: null, exceptions: null }];
    render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CalendarApp onOpenSettings={vi.fn()} /></QueryClientProvider>);
    expect((await screen.findAllByRole("button", { name: "Code freeze: Year end" })).length).toBe(7);
  });

  it("adds a maintenance freeze with its own name and a whole-day range", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "New maintenance freeze" }));
    const panel = within(await screen.findByRole("dialog", { name: /New maintenance freeze/ }));
    expect(panel.getByText(/No planned maintenance while this is on/)).toBeTruthy();
    expect(panel.getByLabelText("First day")).toBeTruthy();
    expect(panel.getByLabelText("Last day")).toBeTruthy();
  });

  it("moves the end of a window along with its start", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "New window" }));
    const panel = within(await screen.findByRole("dialog", { name: /New/ }));
    typeDate(panel.getByLabelText("Starts"), "2026-12-10T10:00");
    typeDate(panel.getByLabelText("Ends"), "2026-12-10T12:30");
    typeDate(panel.getByLabelText("Starts"), "2026-12-11T09:00");
    expect((panel.getByLabelText("Ends") as HTMLInputElement).value).toContain("11 Dec");
    expect((panel.getByLabelText("Ends") as HTMLInputElement).value).toContain("11:30");
  });
});
