import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { browserZone } from "./api/hooks";
import type { EventOut } from "./api/types";
import CalendarApp from "./CalendarApp";
import EventPanel from "./events/EventPanel";
import { placeEvent } from "./time";
import { FOUR_COLUMNS } from "./testColumns";
import { fromZoned, zonedParts } from "./time";

vi.mock("./time", async importOriginal => {
  const real = await importOriginal<typeof import("./time")>();
  return { ...real, placeEvent: vi.fn(real.placeEvent) };
});

const zone = browserZone();
const noon = () => { const p = zonedParts(new Date(), zone); return fromZoned(p.y, p.m, p.d, 12, 0, zone); };
const iso = (d: Date) => d.toISOString().replace(/\.\d{3}Z$/, "Z");
const cal = (over: object = {}) => ({
  key: "acc_g/ops", account_id: "acc_g", name: "Ops", provider: "google", address: null, colour: null,
  writable: true, state: "ok", message: null, updated_at: iso(new Date()), ...over,
});
const ev = (over: object = {}) => ({
  key: "acc_g/ops/e1", calendar: "acc_g/ops", id: "e1", series_id: null, title: "Standup", etag: "v1",
  start: iso(new Date(noon().getTime() - 3600_000)), end: iso(noon()), all_day: false, description: null, status: null, ...over,
});

let calls: { url: string; method: string; body?: any }[];
let hold: Promise<unknown> | null;
function serve(events: object[], opts: { put?: () => Promise<Response>; calendars?: object[] } = {}) {
  calls = [];
  const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value, text: async () => JSON.stringify(value) }) as Response;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url.startsWith("/api/calendar/events?")) { await hold; return answer({ calendars: opts.calendars ?? [cal()], events }); }
    if (url.startsWith("/api/calendar/events")) return method === "PUT" && opts.put ? opts.put() : answer(method === "PUT" ? events[0] : {});
    if (url === "/api/calendar/columns") return answer(FOUR_COLUMNS);
    if (url.startsWith("/api/calendar/tasks")) return answer({ tasks: [], labels: [] });
    if (url === "/api/calendar/oncall-settings") return answer({ handover: "09:00", pto_days: 25 });
    if (url === "/api/calendar/people" || url === "/api/calendar/pto") return answer([]);
    if (url.startsWith("/api/calendar/windows") || url.startsWith("/api/calendar/oncall") || url.startsWith("/api/calendar/checklists")) return answer([]);
    if (url.startsWith("/api/calendar/status")) return answer({ zone, dropped: [], reminder_problems: [] });
    if (url.startsWith("/api/calendar/channels")) return answer({ channels: [], default_id: null });
    if (url.startsWith("/api/calendar/reminders")) return answer(null);
    if (url.startsWith("/api/calendar/notes")) return answer({ text: "", updated_at: null });
    return answer({});
  }));
}
const wrap = (node: React.ReactNode) => <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{node}</QueryClientProvider>;
const show = () => render(wrap(<CalendarApp onOpenSettings={vi.fn()} />));
const puts = () => calls.filter(c => c.method === "PUT" && c.url === "/api/calendar/events");

beforeEach(() => { localStorage.clear(); hold = null; });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });

describe("event panel", () => {
  it("opened before the calendars load, saves into the first writable calendar", async () => {
    let release!: () => void;
    hold = new Promise<void>(r => { release = r; });
    serve([]);
    show();
    const key = () => userEvent.keyboard("c");
    await key();
    expect(screen.queryByRole("dialog", { name: "New event" })).toBeNull();
    expect((screen.getByRole("button", { name: "New event" }) as HTMLButtonElement).disabled).toBe(true);
    release();
    await waitFor(() => expect((screen.getByRole("button", { name: "New event" }) as HTMLButtonElement).disabled).toBe(false));
    await key();
    await userEvent.type(await screen.findByLabelText("Title"), "Planning{Enter}");
    await waitFor(() => expect(calls.some(c => c.method === "POST" && c.url === "/api/calendar/events")).toBe(true));
    expect(calls.find(c => c.method === "POST" && c.url === "/api/calendar/events")!.body).toMatchObject({ account_id: "acc_g", calendar_id: "ops" });
  });

  it("sends the version and the times it opened with, and asks for a reload when the event changed", async () => {
    const e = ev();
    serve([e], { put: async () => ({ ok: false, status: 409, json: async () => ({ detail: { code: "event_changed", message: "This event was changed in the calendar after you opened it." } }), text: async () => "" }) as Response });
    show();
    await userEvent.click(await screen.findByRole("button", { name: /Standup/ }));
    await userEvent.type(await screen.findByLabelText("Description"), "notes");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body).toMatchObject({ etag: "v1", seen: { start: e.start, end: e.end }, event: { start: e.start, end: e.end } });
    expect((await screen.findByRole("alert")).textContent).toContain("changed in the calendar after you opened it");
    await userEvent.click(screen.getByRole("button", { name: "Discard my changes and reload" }));
    expect(screen.queryByRole("dialog", { name: "Event" })).toBeNull();
  });

  it("keeps the original instants for an event inside the repeated hour of a clock change", async () => {
    serve([]);
    const e: EventOut = { ...ev(), start: "2026-10-25T01:30:00Z", end: "2026-10-25T02:30:00Z" } as EventOut; // 02:30 winter time to 03:30 in Berlin
    render(wrap(<EventPanel calendars={[cal() as never]} event={e} day="2026-10-25" zone="Europe/Berlin" channels={undefined} onOpenChannels={vi.fn()} onOpenSettings={vi.fn()} onClose={vi.fn()} onChanged={vi.fn()} />));
    await userEvent.type(await screen.findByLabelText("Title"), " later");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect(puts()[0].body.event).toMatchObject({ title: "Standup later", start: "2026-10-25T01:30:00Z", end: "2026-10-25T02:30:00Z" });
  });

  it("cannot be closed while it saves, so the save cannot close the next panel", async () => {
    let answer!: () => void;
    serve([ev()], { put: () => new Promise<Response>(r => { answer = () => r({ ok: true, status: 200, json: async () => ev(), text: async () => "" } as Response); }) });
    show();
    await userEvent.click(await screen.findByRole("button", { name: /Standup/ }));
    await userEvent.type(await screen.findByLabelText("Description"), "x");
    await userEvent.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() => expect(puts()).toHaveLength(1));
    expect((within(screen.getByRole("dialog")).getByRole("button", { name: "Close" }) as HTMLButtonElement).disabled).toBe(true);
    answer();
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  });
});

describe("delete confirm", () => {
  it("says why it cannot delete when the server stops answering while it is open (R3)", async () => {
    serve([]);
    const panel = (state: string) => wrap(<EventPanel calendars={[cal({ state, writable: state === "ok" }) as never]} event={ev() as unknown as EventOut} day="2026-12-03" zone={zone} channels={undefined} onOpenChannels={() => {}} onOpenSettings={() => {}} onClose={() => {}} onChanged={() => {}} />);
    const view = render(panel("ok"));
    await userEvent.click(screen.getByRole("button", { name: "Delete" }));
    view.rerender(panel("unreachable"));
    expect(screen.getByRole("alert").textContent).toContain("Could not delete: the calendar server is not reachable");
    expect((screen.getByRole("button", { name: "Yes, delete event" }) as HTMLButtonElement).disabled).toBe(true);
  });
});

describe("views", () => {
  it("shows the saved event before the reload answers (R6)", async () => {
    const e = ev();
    serve([e], { put: async () => ({ ok: true, status: 200, json: async () => ({ ...e, title: "Renamed" }), text: async () => "" }) as Response });
    show();
    await userEvent.click(await screen.findByRole("button", { name: /Standup/ }));
    hold = new Promise(() => {});
    await userEvent.click(within(await screen.findByRole("dialog", { name: "Event" })).getByRole("button", { name: "Save changes" }));
    expect(await screen.findByRole("button", { name: /Renamed/ })).toBeTruthy();
  });

  it("moves an event dragged away before any pointer move reached it (R8)", async () => {
    serve([ev()], { put: () => new Promise<Response>(() => {}) });
    show();
    const lane = (await screen.findByRole("button", { name: /Standup/ })).parentElement!;
    // jsdom has no PointerEvent: a MouseEvent carries the fields the grid reads.
    const fire = (type: string, clientY: number) => fireEvent(lane, new MouseEvent(type, { bubbles: true, button: 0, clientX: 0, clientY }));
    vi.spyOn(lane.parentElement!, "getBoundingClientRect").mockReturnValue({ width: 100 } as DOMRect);
    fire("pointerdown", 100);
    fire("pointerup", 152);
    expect(await screen.findByTitle(/12:00 to 13:00/)).toBeTruthy();
  });

  it("gives keyboard moves back their focus on the chip, where it landed", async () => {
    serve([ev()], { put: () => new Promise<Response>(() => {}) }); // unanswered, so the chip stays where it was put
    show();
    const chip = await screen.findByRole("button", { name: /Standup/ });
    chip.focus();
    await userEvent.keyboard(`{Alt>}{${new Date().getDay() === 0 ? "ArrowLeft" : "ArrowRight"}}{/Alt}`); // stays inside the week shown
    expect(screen.getByRole("status").textContent).toContain("Moved");
    expect((document.activeElement as HTMLElement).dataset.ekey).toBe("acc_g/ops/e1");
  });

  it("draws the month as rows of named days and places each event once", async () => {
    const events = [ev({ key: "a/o/1", id: "1" }), ev({ key: "a/o/2", id: "2", title: "Retro" }), ev({ key: "a/o/3", id: "3", title: "Demo" })];
    serve(events);
    show();
    await screen.findByRole("button", { name: /Standup/ });
    vi.mocked(placeEvent).mockClear();
    await userEvent.keyboard("m");
    const grid = await screen.findByRole("grid", { name: "Month" });
    expect(within(grid).getAllByRole("row").length).toBeGreaterThanOrEqual(4);
    const cell = within(grid).getAllByRole("gridcell")[0];
    expect(cell.getAttribute("aria-label")).toMatch(/^(Mon|Tue|Wed|Thu|Fri|Sat|Sun) \d/);
    expect(vi.mocked(placeEvent).mock.calls.length).toBeLessThanOrEqual(events.length);
    fireEvent.keyDown(grid, { key: "x" });
    expect(vi.mocked(placeEvent).mock.calls.length).toBeLessThanOrEqual(events.length);
  });

  it("puts a move back with a message when the calendar never answers", async () => {
    serve([ev()], { put: () => new Promise<Response>(() => {}) });
    show();
    const chip = await screen.findByRole("button", { name: /Standup/ });
    expect(chip.title).toContain("11:00 to 12:00");
    vi.useFakeTimers({ shouldAdvanceTime: true });
    chip.focus();
    fireEvent.keyDown(chip, { key: "ArrowDown", altKey: true });
    expect(await screen.findByTitle(/11:30 to 12:30/)).toBeTruthy();
    await vi.advanceTimersByTimeAsync(31_000);
    expect((await screen.findByRole("alert")).textContent).toContain("may still have been saved");
    expect(await screen.findByTitle(/11:00 to 12:00/)).toBeTruthy();
  });
});
