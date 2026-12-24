import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { browserZone } from "./api/hooks";
import CalendarApp from "./CalendarApp";
import { CalendarSettings } from "./CalendarSettings";
import { NoteBox } from "./notes/DayNotes";
import { FOUR_COLUMNS } from "./testColumns";
import { addDays, dayOf } from "./time";

const zone = browserZone();
const today = dayOf(new Date(), zone);
const mk = (id: string, title: string, column: string, over: object = {}) => ({
  id, title, column, position: 1, due_date: null, label: null, notes: "", steps: [], checklist: null, reminder: null, version: 1, done: column === "done", ...over,
});

let calls: { url: string; method: string; body?: any }[];
let tasks: object[];
let older: object[];
let olderMore: object[] = [];
let rota: object[];
let putTask: () => { status: number; body: unknown };
let status: object;
let events: object[];
const answer = (value: unknown, code = 200) => ({ ok: code < 300, status: code, statusText: "", json: async () => value, text: async () => JSON.stringify(value) }) as Response;

beforeEach(() => {
  localStorage.clear();
  tasks = []; older = []; olderMore = []; rota = []; events = [];
  status = { zone, dropped: [], reminder_problems: [] };
  putTask = () => ({ status: 200, body: mk("t1", "Saved", "todo") });
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (url.startsWith("/api/calendar/events?")) return answer({ calendars: [], events });
    if (url === "/api/calendar/columns") return answer(FOUR_COLUMNS);
    if (url.startsWith("/api/calendar/tasks") && method === "GET") return answer({ tasks: url.includes("offset=200") ? olderMore : url.includes("done=older") ? older : tasks, labels: [], more: url.includes("done=older") && !url.includes("offset=200") && olderMore.length > 0 });
    if (url.startsWith("/api/calendar/tasks") && method === "PUT") { const r = putTask(); return answer(r.body, r.status); }
    if (url === "/api/calendar/oncall-settings") return answer({ handover: "09:00", pto_days: 25 });
    if (url === "/api/calendar/people" || url === "/api/calendar/pto") return answer([]);
    if (url.startsWith("/api/calendar/oncall")) return answer(rota);
    if (url.startsWith("/api/calendar/windows") || url.startsWith("/api/calendar/checklists")) return answer([]);
    if (url.startsWith("/api/calendar/status") && method === "GET") return answer(status);
    if (url.startsWith("/api/calendar/status/dropped")) return answer({ detail: { code: "x", message: "The server is restarting." } }, 500);
    if (url.startsWith("/api/calendar/channels")) return answer({ channels: [], default_id: null });
    if (url.startsWith("/api/calendar/reminders")) return answer(null);
    if (url.startsWith("/api/calendar/notes")) return answer({ text: "", updated_at: null });
    return answer({});
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.location.hash = ""; });

const app = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CalendarApp onOpenSettings={vi.fn()} /></QueryClientProvider>);
const board = async () => { app(); await userEvent.click(screen.getByRole("tab", { name: /Board/ })); };

describe("Board", () => {
  it("keeps older done tasks behind a Show older button that asks the server", async () => {
    tasks = [mk("t1", "Recent", "done")];
    older = [mk("t2", "Ancient", "done")];
    await board();
    await screen.findByText("Recent");
    expect(screen.queryByText("Ancient")).toBeNull();
    expect(calls.some(c => c.url.includes("done=older"))).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Show older" }));
    await screen.findByText("Ancient");
    expect(calls.some(c => c.url === "/api/calendar/tasks?done=older")).toBe(true);
  });

  it("loads further older done tasks with Load more, at the next offset (CA-56)", async () => {
    tasks = [mk("t1", "Recent", "done")];
    older = [mk("t2", "Ancient", "done")];
    olderMore = [mk("t3", "Prehistoric", "done")];
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Show older" }));
    await screen.findByText("Ancient");
    expect(screen.queryByText("Prehistoric")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Load more" }));
    await screen.findByText("Prehistoric");
    expect(calls.some(c => c.url === "/api/calendar/tasks?done=older&offset=200")).toBe(true);
    expect(screen.queryByRole("button", { name: "Load more" })).toBeNull();
  });

  it("shows every card again when the chosen label no longer exists", async () => {
    tasks = [mk("t1", "Ops one", "todo", { label: "ops" }), mk("t2", "Plain", "todo")];
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "ops" }));
    expect(screen.queryByText("Plain")).toBeNull();
    tasks = [mk("t1", "Ops one", "todo"), mk("t2", "Plain", "todo")];
    await userEvent.click(screen.getByRole("button", { name: "Move Ops one to Doing" }));
    await screen.findByText("Plain");
    expect(screen.getByText("Ops one")).toBeTruthy();
  });

  it("keeps what was typed on a conflict and lets the person load the stored task or save over it", async () => {
    tasks = [mk("t1", "Old title", "todo", { version: 3 })];
    putTask = () => {
      tasks = [mk("t1", "Moved elsewhere", "done", { version: 4 })];
      return { status: 409, body: { detail: { code: "task_changed", message: "This task was changed somewhere else." } } };
    };
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Old title" }));
    await userEvent.click(screen.getByRole("button", { name: "Save task" }));
    expect(await screen.findByText(/changed by someone else/)).toBeTruthy();
    expect(calls.find(c => c.method === "PUT")!.body.version).toBe(3);
    // what was typed is still there
    expect((screen.getByLabelText("Title") as HTMLInputElement).value).toBe("Old title");
    putTask = () => ({ status: 200, body: mk("t1", "Old title", "todo", { version: 5 }) });
    await userEvent.click(await screen.findByRole("button", { name: "Save mine over it" }));
    await userEvent.click(await screen.findByRole("button", { name: "Save mine" }));
    await waitFor(() => expect(calls.filter(c => c.method === "PUT").length).toBe(2));
    expect(calls.filter(c => c.method === "PUT")[1].body.version).toBe(4);
  });

  it("loads the stored task on request after a conflict", async () => {
    tasks = [mk("t1", "Old title", "todo", { version: 3 })];
    putTask = () => {
      tasks = [mk("t1", "Moved elsewhere", "done", { version: 4 })];
      return { status: 409, body: { detail: { code: "task_changed", message: "This task was changed somewhere else." } } };
    };
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Old title" }));
    await userEvent.click(screen.getByRole("button", { name: "Save task" }));
    await userEvent.click(await screen.findByRole("button", { name: "Load the saved one" }));
    await userEvent.click(await screen.findByRole("button", { name: "Load it" }));
    await waitFor(() => expect((screen.getByLabelText("Title") as HTMLInputElement).value).toBe("Moved elsewhere"));
    expect(screen.getByRole("button", { name: "Done" }).getAttribute("aria-pressed")).toBe("true");
  });
});

describe("Calendar tab", () => {
  it("opens an event from its link and goes to its day", async () => {
    const day = addDays(today, 40);
    events = [{ key: "a/b/e9", calendar: "a/b", id: "e9", series_id: null, title: "Far away", start: `${day}T10:00:00Z`, end: `${day}T11:00:00Z`, all_day: false, description: null, status: null, etag: "v" }];
    window.location.hash = `#/calendar/event/a%2Fb%2Fe9?day=${day}`;
    app();
    expect(await screen.findByRole("dialog", { name: /Edit event|Event/ })).toBeTruthy();
    expect(calls.some(c => c.url.startsWith("/api/calendar/events?") && c.url.includes(day.slice(0, 7)))).toBe(true);
  });

  it("says a failed dismiss in words", async () => {
    status = { zone, dropped: [{ id: "d1", text: "Something was dropped", created_at: "2026-12-01T00:00:00Z" }], reminder_problems: [] };
    app();
    await userEvent.click(await screen.findByRole("button", { name: "Dismiss" }));
    expect(await screen.findByText(/server is restarting/)).toBeTruthy();
    expect(screen.getByText(/The notice is back/)).toBeTruthy(); // it went at once, then returned with the reason
    expect(screen.getByText("Something was dropped")).toBeTruthy();
  });

  it("dismisses at once and sends once", async () => {
    status = { zone, dropped: [{ id: "d1", text: "Something was dropped", created_at: "2026-12-01T00:00:00Z" }], reminder_problems: [] };
    app();
    const dismiss = await screen.findByRole("button", { name: "Dismiss" });
    fireEvent.click(dismiss);
    expect(screen.queryByText("Something was dropped")).toBeNull(); // gone before any answer
    fireEvent.click(dismiss);
    await waitFor(() => expect(calls.filter(c => c.url.startsWith("/api/calendar/status/dropped")).length).toBe(1));
  });

  it("names the day on the day notes, not today", async () => {
    localStorage.setItem("omnikrux.calendar.view", JSON.stringify("day"));
    app();
    await userEvent.click(await screen.findByRole("button", { name: "Next" }));
    await userEvent.click(await screen.findByRole("button", { name: /^Notes for \w{3}/ }));
    expect(await screen.findByText(/^Due \w{3}/)).toBeTruthy();
    expect(screen.queryByText(/due today/i)).toBeNull();
  });

  it("never writes the time zone because the browser differs", async () => {
    status = { zone: "Pacific/Auckland", dropped: [], reminder_problems: [] };
    app();
    await screen.findByRole("tab", { name: "Calendar" });
    await new Promise(r => setTimeout(r, 30));
    expect(calls.some(c => c.url.endsWith("/zone"))).toBe(false);
  });
});

describe("Freeze panel", () => {
  it("names who is on call on the first day typed in the form", async () => {
    rota = [{ id: "o1", name: "Ana", starts_at: `${addDays(today, -1)}T00:00:00Z`, ends_at: `${addDays(today, 30)}T00:00:00Z`, added_at: "2026-12-01T00:00:00Z" }];
    app();
    await userEvent.click(await screen.findByRole("tab", { name: "On call" }));
    await screen.findAllByText("Ana");
    await userEvent.click(screen.getByRole("button", { name: "Add freeze or window" }));
    await userEvent.click(screen.getByRole("button", { name: "Code freeze" }));
    const panel = within(await screen.findByRole("dialog", { name: /new code freeze/ }));
    await waitFor(() => expect(panel.getByText(/On call at the start: Ana/)).toBeTruthy());
    const first = panel.getByLabelText("First day");
    fireEvent.change(first, { target: { value: addDays(today, 90) } });
    fireEvent.blur(first);
    expect(panel.getByText(/On call at the start: nobody on the rota/)).toBeTruthy();
  });
});

describe("Notes and settings", () => {
  it("keeps words typed while a note is saving", async () => {
    let release: () => void = () => {};
    vi.stubGlobal("fetch", vi.fn(async (_u: string, init?: RequestInit) => {
      if (init?.method === "PUT") { const b = JSON.parse(String(init.body)); await new Promise<void>(r => { release = r; }); return answer({ text: b.text, updated_at: "x" }); }
      return answer({ text: "", updated_at: null });
    }));
    render(<QueryClientProvider client={new QueryClient()}><NoteBox kind="day" noteKey="2026-12-03" label="Notes" hint="h" /></QueryClientProvider>);
    const box = await screen.findByLabelText("Notes");
    await waitFor(() => expect((box as HTMLTextAreaElement).disabled).toBe(false));
    await userEvent.type(box, "first");
    await userEvent.click(screen.getByRole("button", { name: "Save note" }));
    await userEvent.type(box, " more");
    release();
    await waitFor(() => expect(screen.getByRole("button", { name: "Save note" }).hasAttribute("disabled")).toBe(false));
    expect((box as HTMLTextAreaElement).value).toBe("first more");
  });

  it("shows a note it already holds and never saves an untouched box", async () => {
    const fetched = vi.fn(async () => answer({ text: "kept words", updated_at: "x" }));
    vi.stubGlobal("fetch", fetched);
    const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
    client.setQueryData(["calendar", "note", "day", "2026-12-04"], { text: "kept words", updated_at: "x" });
    render(<QueryClientProvider client={client}><NoteBox kind="day" noteKey="2026-12-04" label="Notes" hint="h" /></QueryClientProvider>);
    const box = screen.getByLabelText("Notes") as HTMLTextAreaElement;
    expect(box.value).toBe("kept words");
    await userEvent.click(box);
    await userEvent.tab();
    expect(fetched).not.toHaveBeenCalled();
  });

  it("does not save an old draft over a note that changed elsewhere", async () => {
    const fetched = vi.fn(async () => answer({ text: "", updated_at: null }));
    vi.stubGlobal("fetch", fetched);
    const client = new QueryClient({ defaultOptions: { queries: { staleTime: Infinity } } });
    client.setQueryData(["calendar", "note", "day", "2026-12-05"], { text: "old", updated_at: "x" });
    render(<QueryClientProvider client={client}><NoteBox kind="day" noteKey="2026-12-05" label="Notes" hint="h" /></QueryClientProvider>);
    const box = screen.getByLabelText("Notes") as HTMLTextAreaElement;
    await userEvent.type(box, "x{Backspace}");
    await userEvent.tab();
    act(() => { client.setQueryData(["calendar", "note", "day", "2026-12-05"], { text: "newer", updated_at: "y" }); });
    await waitFor(() => expect(box.value).toBe("newer"));
    await userEvent.click(box);
    await userEvent.tab();
    expect(fetched).not.toHaveBeenCalled();
  });

  it("tells its host when the note holds unsaved text (CA-59)", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => answer({ text: "", updated_at: null })));
    const seen: boolean[] = [];
    const onDirty = (d: boolean) => { seen.push(d); };
    render(<QueryClientProvider client={new QueryClient()}><NoteBox kind="day" noteKey="2026-12-03" label="Notes" hint="h" onDirty={onDirty} /></QueryClientProvider>);
    const box = await screen.findByLabelText("Notes");
    await waitFor(() => expect((box as HTMLTextAreaElement).disabled).toBe(false));
    await userEvent.type(box, "x");
    expect(seen.at(-1)).toBe(true);
  });

  it("shows a plain sentence when saving the invite calendar fails", async () => {
    vi.stubGlobal("fetch", vi.fn(async (_u: string, init?: RequestInit) => {
      if (init?.method === "PUT") throw new TypeError("Failed to fetch");
      return answer({ current: null, choices: [{ account_id: "a1", calendar_id: "work", name: "Work", account: "me@x.test" }], unavailable: [] });
    }));
    render(<QueryClientProvider client={new QueryClient()}><CalendarSettings onOpenGeneral={() => {}} /></QueryClientProvider>);
    await userEvent.selectOptions(await screen.findByLabelText(/Add accepted invites to/), "Work (me@x.test)");
    expect(await screen.findByText(/Can't reach the console's server/)).toBeTruthy();
    expect(screen.queryByText("Failed to fetch")).toBeNull();
  });
});
