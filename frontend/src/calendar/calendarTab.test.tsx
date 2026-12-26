import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { grantsFixture } from "../test/grants";
import { browserZone } from "./api/hooks";
import CalendarApp from "./CalendarApp";
import { label, readValue } from "../design/when";
import { FOUR_COLUMNS } from "./testColumns";
import { dayOf, fromZoned, zonedParts } from "./time";

const zone = browserZone();
const today = dayOf(new Date(), zone);
const noon = () => { const p = zonedParts(new Date(), zone); return fromZoned(p.y, p.m, p.d, 12, 0, zone); };
const iso = (d: Date) => d.toISOString().replace(/\.\d{3}Z$/, "Z");

const cal = (over: object = {}) => ({
  key: "acc_g/ops", account_id: "acc_g", name: "Ops", provider: "google", address: "a@example.com", colour: null,
  writable: true, state: "ok", message: null, updated_at: iso(new Date()), ...over,
});
const task = { id: "t1", title: "Patch the gateway", column: "todo", done: false, position: 1, due_date: today, label: null, notes: "", steps: [], checklist: null, reminder: null };

interface World { events: object; tasks: object }
let calls: { url: string; method: string; body?: unknown }[];
let failing: string[] = []; // url prefixes that answer 500
function serve(world: World) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value, text: async () => JSON.stringify(value) }) as Response;
    if (url === "/api/hub/me") return answer({ grants: grantsFixture.current });
    if (failing.some(f => url.startsWith(f))) return answer({ detail: "The server could not read it." }, 500);
    if (url.startsWith("/api/calendar/events?")) return answer(world.events);
    if (url.startsWith("/api/calendar/events")) return answer(method === "PUT" ? { ...(world.events as { events: object[] }).events[0] } : {});
    if (url === "/api/calendar/columns") return answer(FOUR_COLUMNS);
    if (url.startsWith("/api/calendar/tasks")) return answer(world.tasks);
    if (url.startsWith("/api/calendar/windows")) return answer([]);
    if (url === "/api/calendar/oncall-settings") return answer({ handover: "09:00", pto_days: 25 });
    if (url === "/api/calendar/people" || url === "/api/calendar/pto") return answer([]);
    if (url.startsWith("/api/calendar/oncall")) return answer([]);
    if (url.startsWith("/api/calendar/status")) return answer({ zone, dropped: [], reminder_problems: [] });
    if (url.startsWith("/api/calendar/channels")) return answer({ channels: [], default_id: null });
    if (url.startsWith("/api/calendar/reminders")) return answer(null);
    if (url.startsWith("/api/calendar/checklists")) return answer([]);
    if (url.startsWith("/api/calendar/notes")) return answer({ text: "", updated_at: null });
    return answer({});
  }));
}

function show(onOpenSettings = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><CalendarApp onOpenSettings={onOpenSettings} /></QueryClientProvider>);
  return onOpenSettings;
}

beforeEach(() => { localStorage.clear(); failing = []; });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("a list that failed to load", () => {
  it("is named on the board, the checklists and the on-call page, never drawn as empty", async () => {
    failing = ["/api/calendar/tasks", "/api/calendar/checklists", "/api/calendar/windows"];
    serve({ events: { calendars: [cal()], events: [] }, tasks: { tasks: [], labels: [] } });
    show();
    await userEvent.click(screen.getByRole("tab", { name: "Board" }));
    expect((await screen.findAllByText("Tasks could not be loaded")).length).toBeGreaterThan(0);
    expect(screen.queryByText("Nothing here.")).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "Checklists" }));
    expect((await screen.findAllByText("Checklists could not be loaded")).length).toBeGreaterThan(0);
    expect(screen.queryByText(/No checklists yet/)).toBeNull();
    await userEvent.click(screen.getByRole("tab", { name: "On call" }));
    expect((await screen.findAllByText("Freezes and maintenance could not be loaded")).length).toBeGreaterThan(0);
    expect(screen.queryByText("No windows or freezes planned.")).toBeNull();
  });
});

describe("Calendar tab", () => {
  it("shows the expired sign-in alert and opens Settings", async () => {
    serve({ events: { calendars: [cal({ name: "Corporate", provider: "microsoft", state: "sign_in_expired" })], events: [] }, tasks: { tasks: [], labels: [] } });
    const open = show();
    expect(await screen.findByText("Corporate (Microsoft 365): sign-in expired")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Sign in again in Settings" }));
    expect(open).toHaveBeenCalledWith("mail-accounts");
    expect(screen.queryByText("Standup")).toBeNull();
  });

  it("shows the empty state with tasks still on the calendar", async () => {
    serve({ events: { calendars: [], events: [] }, tasks: { tasks: [task], labels: [] } });
    show();
    expect(await screen.findByText("No calendars connected yet")).toBeTruthy();
    expect(await screen.findByRole("button", { name: /Task: Patch the gateway/ })).toBeTruthy();
  });

  it("fetches the weeks either side ahead, so Next shows a week already loaded", async () => {
    serve({ events: { calendars: [cal()], events: [] }, tasks: { tasks: [], labels: [] } });
    show();
    await screen.findByRole("group", { name: "View" });
    const loads = () => calls.filter(c => c.url.startsWith("/api/calendar/events?")).map(c => c.url);
    await waitFor(() => expect(new Set(loads()).size).toBe(3));
    const [shown, ...near] = loads();
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    // Only the week after the new one is new; the one shown was loaded before the click.
    await waitFor(() => expect(new Set(loads()).size).toBe(4));
    expect(near).not.toContain(shown);
    expect(loads().filter(u => near.includes(u))).toHaveLength(2);
  });

  it("a second New event with typed text asks, and discarding empties the form and the question", async () => {
    serve({ events: { calendars: [cal()], events: [] }, tasks: { tasks: [], labels: [] } });
    show();
    const add = await screen.findByRole("button", { name: "New event" });
    await waitFor(() => expect((add as HTMLButtonElement).disabled).toBe(false));
    await userEvent.click(add);
    await userEvent.type(await screen.findByLabelText("Title"), "Half typed");
    await userEvent.click(add);
    await userEvent.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog", { name: "Unsaved changes" })).toBeNull());
    expect((screen.getByLabelText("Title") as HTMLInputElement).value).toBe("");
  });

  it("asks this or all for a recurring occurrence", async () => {
    const start = noon();
    const event = { key: "acc_g/ops/e1", calendar: "acc_g/ops", id: "e1", series_id: "s1", title: "Standup", start: iso(start), end: iso(new Date(start.getTime() + 3_600_000)), all_day: false, description: null };
    serve({ events: { calendars: [cal()], events: [event] }, tasks: { tasks: [], labels: [] } });
    show();
    await userEvent.click(await screen.findByRole("button", { name: /Standup/ }));
    const panel = await screen.findByRole("dialog", { name: "Event" });
    await userEvent.click(within(panel).getByRole("button", { name: "Save changes" }));
    expect(await screen.findByText("Change only this event, this and the events after it, or all events in the series?")).toBeTruthy();
    expect(document.activeElement).toBe(screen.getByRole("button", { name: "Cancel" }));
    await userEvent.click(screen.getByRole("button", { name: "All events" }));
    await waitFor(() => expect(calls.some(c => c.method === "PUT")).toBe(true));
    expect(calls.find(c => c.method === "PUT")?.body).toMatchObject({ scope: "all", event_id: "e1", account_id: "acc_g", calendar_id: "ops" });
  });
});

const ev = (over: object = {}) => ({
  key: "acc_g/ops/e1", calendar: "acc_g/ops", id: "e1", series_id: null, title: "Standup",
  start: iso(new Date(noon().getTime() - 3600_000)), end: iso(noon()), all_day: false, description: null, status: null, ...over,
});

describe("Calendar defaults, filters and moving", () => {
  it("opens a new event at the next full hour for one hour", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    // A fixed Wednesday, so the weekend rule never changes the answer.
    vi.setSystemTime(fromZoned(2026, 12, 23, 11, 37, zone));
    serve({ events: { calendars: [cal()], events: [] }, tasks: { tasks: [], labels: [] } });
    show();
    await userEvent.click(await screen.findByRole("button", { name: "New event" }));
    expect((await screen.findByLabelText("Starts") as HTMLInputElement).value).toBe(label(readValue("2026-12-23T12:00")!, "datetime"));
    expect((screen.getByLabelText("Ends") as HTMLInputElement).value).toBe(label(readValue("2026-12-23T13:00")!, "datetime"));
    vi.useRealTimers();
  });

  it("a Viewer cannot start a new event, by button or by the c key, and is told why", async () => {
    grantsFixture.current = [{ app: "calendar", role: "viewer", scope: {} }];
    serve({ events: { calendars: [cal()], events: [] }, tasks: { tasks: [], labels: [] } });
    show();
    const button = await screen.findByRole("button", { name: "New event" }) as HTMLButtonElement;
    await waitFor(() => expect(button.disabled).toBe(true));
    expect(button.title).toContain("This needs Operator");
    fireEvent.keyDown(document.body, { key: "c" });
    expect(screen.queryByLabelText("Starts")).toBeNull();
    grantsFixture.current = [{ app: "calendar", role: "admin", scope: {} }];
  });

  it("hides declined events and searches by title, and remembers both", async () => {
    serve({ events: { calendars: [cal()], events: [ev(), ev({ key: "acc_g/ops/e2", id: "e2", title: "Lunch", status: "declined" })] }, tasks: { tasks: [], labels: [] } });
    show();
    expect(await screen.findByRole("button", { name: /Lunch/ })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /^Show/ }));
    await userEvent.click(screen.getByLabelText("Hide declined"));
    expect(screen.queryByRole("button", { name: /Lunch/ })).toBeNull();
    await userEvent.type(screen.getByLabelText("Search calendar"), "zzz");
    expect(screen.queryByRole("button", { name: /Standup/ })).toBeNull();
    cleanup();
    show();
    await userEvent.click(await screen.findByRole("button", { name: /^Show/ }));
    expect((await screen.findByLabelText("Hide declined") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText("Search calendar") as HTMLInputElement).value).toBe("zzz");
    // The kept search is said on the grid, not only in the side panel (R2).
    expect(await screen.findByText(/Nothing matches "zzz"/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Clear search" }));
    expect(await screen.findByRole("button", { name: /Standup/ })).toBeTruthy();
  });

  it("turns events and tasks off by type", async () => {
    serve({ events: { calendars: [cal()], events: [ev()] }, tasks: { tasks: [task], labels: [] } });
    show();
    expect(await screen.findByRole("button", { name: /Standup/ })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /^Show/ }));
    await userEvent.click(screen.getByLabelText("Events"));
    await userEvent.click(screen.getByLabelText("Tasks"));
    expect(screen.queryByRole("button", { name: /Standup/ })).toBeNull();
    expect(screen.queryByRole("button", { name: /Task: Patch/ })).toBeNull();
  });

  it("moves an event a day with Alt and the arrow keys, sends what it saw, and offers Undo", async () => {
    const e = ev();
    serve({ events: { calendars: [cal()], events: [e] }, tasks: { tasks: [], labels: [] } });
    show();
    const chip = await screen.findByRole("button", { name: /Standup/ });
    chip.focus();
    await userEvent.keyboard("{Alt>}{ArrowRight}{/Alt}");
    await waitFor(() => expect(calls.some(c => c.method === "PUT" && c.url === "/api/calendar/events")).toBe(true));
    const sent = calls.find(c => c.method === "PUT" && c.url === "/api/calendar/events")!.body as { event: { start: string }; seen: { start: string; end: string }; scope: string };
    expect(sent.seen).toEqual({ start: e.start, end: e.end });
    expect(new Date(sent.event.start).getTime() - new Date(e.start).getTime()).toBeGreaterThanOrEqual(23 * 3600_000);
    expect(sent.scope).toBe("this");
    expect(await screen.findByRole("button", { name: "Undo" })).toBeTruthy();
  });

  it("asks which events when a recurring event is moved", async () => {
    serve({ events: { calendars: [cal()], events: [ev({ series_id: "s1" })] }, tasks: { tasks: [], labels: [] } });
    show();
    const chip = await screen.findByRole("button", { name: /Standup/ });
    chip.focus();
    await userEvent.keyboard("{Alt>}{ArrowRight}{/Alt}");
    expect(await screen.findByRole("alertdialog", { name: "Which events?" })).toBeTruthy();
    expect(calls.some(c => c.method === "PUT")).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "This event" }));
    await waitFor(() => expect(calls.find(c => c.method === "PUT")?.body).toMatchObject({ scope: "this" }));
  });

  it("does not offer to move an event of a read only calendar", async () => {
    serve({ events: { calendars: [cal({ writable: false })], events: [ev()] }, tasks: { tasks: [], labels: [] } });
    show();
    const chip = await screen.findByRole("button", { name: /Standup/ });
    chip.focus();
    await userEvent.keyboard("{Alt>}{ArrowRight}{/Alt}");
    expect(calls.some(c => c.method === "PUT")).toBe(false);
  });

  it("lands a drag on the time under the pointer when the grid scrolls during it", async () => {
    serve({ events: { calendars: [cal()], events: [ev()] }, tasks: { tasks: [], labels: [] } });
    show();
    const chip = await screen.findByRole("button", { name: /Standup/ });
    const lane = chip.parentElement!;
    const scroller = lane.parentElement!.parentElement!.parentElement!;
    let top = 416;
    Object.defineProperty(scroller, "scrollTop", { configurable: true, get: () => top, set: v => { top = v; } });
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ width: 100, height: 0, top: 0, left: 0, right: 100, bottom: 0, x: 0, y: 0, toJSON: () => ({}) });
    fireEvent.pointerDown(lane, { button: 0, clientX: 50, clientY: 200, pointerId: 1 });
    fireEvent.pointerMove(lane, { clientX: 50, clientY: 226, pointerId: 1, buttons: 1 }); // half an hour down
    top += 52; // the wheel scrolls the grid an hour while the pointer stays still
    fireEvent.scroll(scroller);
    fireEvent.pointerUp(lane, { clientX: 50, clientY: 226, pointerId: 1, buttons: 1 });
    await waitFor(() => expect(calls.some(c => c.method === "PUT")).toBe(true));
    const sent = calls.find(c => c.method === "PUT")!.body as { event: { start: string; end: string } };
    const e = ev();
    expect(new Date(sent.event.start).getTime() - new Date(e.start).getTime()).toBe(90 * 60_000);
    expect(new Date(sent.event.end).getTime() - new Date(e.end).getTime()).toBe(90 * 60_000);
    vi.restoreAllMocks();
  });

  it("resizes from the bottom handle without opening the editor, even when the pointer leaves the handle", async () => {
    serve({ events: { calendars: [cal()], events: [ev()] }, tasks: { tasks: [], labels: [] } });
    show();
    const chip = await screen.findByRole("button", { name: /Standup/ });
    const lane = chip.parentElement!;
    const handle = lane.querySelector<HTMLElement>("[class*=handle]:not([class*=handleTop])")!;
    const capture = vi.fn();
    lane.setPointerCapture = capture;
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ width: 100, height: 0, top: 0, left: 0, right: 100, bottom: 0, x: 0, y: 0, toJSON: () => ({}) });
    fireEvent.pointerDown(handle, { button: 0, clientX: 50, clientY: 100, pointerId: 1 });
    expect(capture).toHaveBeenCalledWith(1); // taken on press: a quick drag leaves the 6 px handle
    fireEvent.pointerMove(lane, { clientX: 50, clientY: 152, pointerId: 1, buttons: 1 }); // an hour down
    fireEvent.pointerUp(lane, { clientX: 50, clientY: 152, pointerId: 1, buttons: 1 });
    fireEvent.click(lane);
    await waitFor(() => expect(calls.some(c => c.method === "PUT")).toBe(true));
    const sent = calls.find(c => c.method === "PUT")!.body as { event: { start: string; end: string } };
    expect(new Date(sent.event.end).getTime() - new Date(ev().end).getTime()).toBe(3600_000);
    expect(sent.event.start).toBe(ev().start);
    expect(screen.queryByRole("dialog")).toBeNull();
    vi.restoreAllMocks();
  });

  it("resizes from the top handle: the start moves, the end stays", async () => {
    serve({ events: { calendars: [cal()], events: [ev()] }, tasks: { tasks: [], labels: [] } });
    show();
    const chip = await screen.findByRole("button", { name: /Standup/ });
    const lane = chip.parentElement!;
    const handle = lane.querySelector<HTMLElement>("[class*=handleTop]")!;
    lane.setPointerCapture = vi.fn();
    vi.spyOn(HTMLElement.prototype, "getBoundingClientRect").mockReturnValue({ width: 100, height: 0, top: 0, left: 0, right: 100, bottom: 0, x: 0, y: 0, toJSON: () => ({}) });
    fireEvent.pointerDown(handle, { button: 0, clientX: 50, clientY: 100, pointerId: 1 });
    fireEvent.pointerMove(lane, { clientX: 50, clientY: 48, pointerId: 1, buttons: 1 }); // an hour up
    fireEvent.pointerUp(lane, { clientX: 50, clientY: 48, pointerId: 1, buttons: 1 });
    await waitFor(() => expect(calls.some(c => c.method === "PUT")).toBe(true));
    const sent = calls.find(c => c.method === "PUT")!.body as { event: { start: string; end: string } };
    expect(new Date(ev().start).getTime() - new Date(sent.event.start).getTime()).toBe(3600_000);
    expect(sent.event.end).toBe(ev().end);
    expect(await screen.findByText(/Resized "Standup"/)).toBeTruthy();
    vi.restoreAllMocks();
  });

  it("moves at once, then puts the event back and says why when the calendar refuses", async () => {
    serve({ events: { calendars: [cal()], events: [ev()] }, tasks: { tasks: [], labels: [] } });
    const real = globalThis.fetch;
    let refuse!: () => void;
    const refused = new Promise<Response>(done => { refuse = () => done({ ok: false, status: 409, json: async () => ({ detail: { code: "conflict", message: "This event changed in the calendar since it was loaded." } }), text: async () => "" } as Response); });
    vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
      if (init?.method === "PUT" && url === "/api/calendar/events") { calls.push({ url, method: "PUT" }); return refused; }
      return real(url, init);
    }));
    show();
    const chip = await screen.findByRole("button", { name: /Standup/ });
    expect(chip.title).toContain("11:00 to 12:00");
    chip.focus();
    await userEvent.keyboard("{Alt>}{ArrowDown}{/Alt}");
    // Shown at its new place, on the next :30, before the calendar has answered.
    expect(await screen.findByTitle(/11:30 to 12:30/)).toBeTruthy();
    expect(screen.getByRole("status").textContent).toContain('Moved "Standup"');
    await waitFor(() => expect(calls.some(c => c.method === "PUT")).toBe(true));
    const loads = calls.filter(c => c.url.startsWith("/api/calendar/events?")).length;
    refuse();
    expect((await screen.findByRole("alert")).textContent).toContain("was not moved. This event changed in the calendar");
    expect(await screen.findByTitle(/11:00 to 12:00/)).toBeTruthy();
    await waitFor(() => expect(calls.filter(c => c.url.startsWith("/api/calendar/events?")).length).toBeGreaterThan(loads));
  });
});

describe("Calendar C13: requests, remembered tab, delete toast", () => {
  const world = () => ({ events: { calendars: [cal()], events: [ev()] }, tasks: { tasks: [], labels: [] } });
  const eventLoads = () => calls.filter(c => c.url.startsWith("/api/calendar/events?")).map(c => c.url);

  it("asks for each range once", async () => {
    serve(world());
    show();
    await screen.findByRole("button", { name: /Standup/ });
    await waitFor(() => expect(new Set(eventLoads()).size).toBe(3));
    expect(eventLoads()).toHaveLength(3);
  });

  it("an event save asks again for the events only, not for every list", async () => {
    serve(world());
    show();
    await userEvent.click(await screen.findByRole("button", { name: /Standup/ }));
    const panel = await screen.findByRole("dialog", { name: "Event" });
    await waitFor(() => expect(calls.some(c => c.url.startsWith("/api/calendar/reminders"))).toBe(true));
    const before = calls.length;
    await userEvent.click(within(panel).getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(calls.slice(before).some(c => c.method === "PUT")).toBe(true));
    await waitFor(() => expect(eventLoads().length).toBeGreaterThan(3));
    const after = calls.slice(before).filter(c => c.method === "GET").map(c => c.url.split("?")[0]);
    expect(after.filter(u => !u.endsWith("/events") && !u.includes("/reminders") && !u.endsWith("/status"))).toEqual([]);
  });

  it("remembers the last tab after a reload", async () => {
    serve(world());
    show();
    await userEvent.click(await screen.findByRole("tab", { name: "Checklists" }));
    cleanup();
    show();
    expect((await screen.findByRole("tab", { name: "Checklists" })).getAttribute("aria-selected")).toBe("true");
  });

  async function deleteOne(over: object = {}) {
    serve({ ...world(), events: { calendars: [cal()], events: [ev(over)] } });
    show();
    await userEvent.click(await screen.findByRole("button", { name: /Standup/ }));
    const panel = await screen.findByRole("dialog", { name: "Event" });
    await userEvent.click(within(panel).getByRole("button", { name: "Delete" }));
  }

  it("offers Undo after deleting one event, which creates it again, and the Put back notice goes away", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
    try {
      await deleteOne({ location: "Room 4" });
      await userEvent.click(await screen.findByRole("button", { name: "Yes, delete event" }));
      await waitFor(() => expect(calls.some(c => c.url === "/api/calendar/events/delete")).toBe(true));
      await userEvent.click(await screen.findByRole("button", { name: "Undo" }));
      await waitFor(() => expect(calls.find(c => c.method === "POST" && c.url === "/api/calendar/events")?.body).toMatchObject({ account_id: "acc_g", calendar_id: "ops", event: { title: "Standup", start: ev().start, end: ev().end, location: "Room 4" } }));
      expect(await screen.findByText(/Put "Standup" back/)).toBeTruthy();
      act(() => { vi.advanceTimersByTime(20_100); });
      expect(screen.queryByText(/Put "Standup" back/)).toBeNull();
    } finally { vi.useRealTimers(); }
  });

  it("keeps the Undo notice while the pointer is on it (F4)", async () => {
    vi.useFakeTimers({ toFake: ["setTimeout", "clearTimeout"], shouldAdvanceTime: true });
    try {
      await deleteOne();
      await userEvent.click(await screen.findByRole("button", { name: "Yes, delete event" }));
      const undo = await screen.findByRole("button", { name: "Undo" });
      fireEvent.mouseEnter(undo.closest("[role=status]")!);
      act(() => { vi.advanceTimersByTime(40_000); });
      expect(screen.queryByRole("button", { name: "Undo" })).not.toBeNull();
      fireEvent.mouseLeave(undo.closest("[role=status]")!);
      act(() => { vi.advanceTimersByTime(20_100); });
      expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    } finally { vi.useRealTimers(); }
  });

  it("says the guests were told only when this calendar mails them (R17)", async () => {
    const guests = [{ address: "g@example.com" }];
    for (const invites of [true, false]) {
      serve({ ...world(), events: { calendars: [cal({ invites })], events: [ev({ guests })] } });
      show();
      await userEvent.click(await screen.findByRole("button", { name: /Standup/ }));
      await userEvent.click(within(await screen.findByRole("dialog", { name: "Event" })).getByRole("button", { name: "Delete" }));
      await userEvent.click(await screen.findByRole("button", { name: "Yes, delete event" }));
      const notice = await screen.findByText(/Deleted "Standup"/);
      expect(notice.textContent!.includes("cancellation")).toBe(invites);
      cleanup();
    }
  });

  it("saves and deletes with the scope this and following", async () => {
    await deleteOne({ series_id: "s1" });
    await userEvent.click(await screen.findByRole("button", { name: "Delete this and following" }));
    await waitFor(() => expect(calls.find(c => c.url === "/api/calendar/events/delete")?.body).toMatchObject({ scope: "following", event_id: "e1" }));
    cleanup();
    calls.length = 0;
    serve({ ...world(), events: { calendars: [cal()], events: [ev({ series_id: "s1" })] } });
    show();
    await userEvent.click(await screen.findByRole("button", { name: /Standup/ }));
    const panel = await screen.findByRole("dialog", { name: "Event" });
    await userEvent.click(within(panel).getByRole("button", { name: "Save changes" }));
    await userEvent.click(await screen.findByRole("button", { name: "This and following" }));
    await waitFor(() => expect(calls.find(c => c.method === "PUT")?.body).toMatchObject({ scope: "following", event_id: "e1" }));
  });

  it("offers no Undo after deleting one occurrence of a series", async () => {
    await deleteOne({ series_id: "s1" });
    await userEvent.click(await screen.findByRole("button", { name: "Delete this event" }));
    expect(await screen.findByText(/Deleted the .+ occurrence of "Standup". A repeating event can't be put back/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
  });

  it("offers to search further when an agenda search finds nothing", async () => {
    localStorage.setItem("omnikrux.calendar.view", JSON.stringify("agenda"));
    serve(world());
    show();
    await userEvent.type(await screen.findByLabelText("Search calendar"), "zzz");
    expect(await screen.findByText(/in the 14 days shown/)).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Search the next 2 months" }));
    expect(await screen.findByText(/in the 60 days shown/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Search the next 2 months" })).toBeNull();
  });
});

describe("the Team calendar", () => {
  it("is there without any account, says who sees it and takes no guests", async () => {
    const team = cal({ key: "team/team", account_id: "team", name: "Team calendar", provider: "team", address: null, invites: false });
    serve({ events: { calendars: [team], events: [] }, tasks: { tasks: [], labels: [] } });
    show();
    expect(await screen.findByRole("group", { name: "Calendars of OmniKrux" })).toBeTruthy();
    expect(screen.getByText("No calendars connected yet")).toBeTruthy();
    await userEvent.click(screen.getAllByRole("button", { name: "Add event" })[0]);
    const form = await screen.findByRole("dialog");
    expect(within(form).getByText("Kept in OmniKrux. Everyone who can open Calendar sees it.")).toBeTruthy();
    expect(within(form).getByText("No invitations here: guests need a connected account.")).toBeTruthy();
    expect(within(form).queryByLabelText("Guests")).toBeNull();
  });
});
