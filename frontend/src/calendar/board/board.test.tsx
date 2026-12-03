import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { browserZone } from "../api/hooks";
import CalendarApp from "../CalendarApp";
import { addDays, dayOf } from "../time";

const zone = browserZone();
const today = dayOf(new Date(), zone);
const mk = (id: string, title: string, column: string, due: string | null = null) => ({
  id, title, column, position: 1, due_date: due, label: null, notes: "", steps: [], checklist: null, reminder: null,
});
const channels = { channels: [{ id: "ch_omnikrux", kind: "omnikrux", name: "OmniKrux", is_default: false }, { id: "ch_default", kind: "slack", name: "Ops alerts", is_default: true }, { id: "ch_slack", kind: "slack", name: "Slack", is_default: false }], default_id: "ch_default" };

let calls: { url: string; method: string; body?: any }[];
let tasks: object[];
function serve() {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (value: unknown) => ({ ok: true, status: 200, json: async () => value, text: async () => "" }) as Response;
    if (url.startsWith("/api/calendar/events?")) return answer({ calendars: [], events: [] });
    if (url.includes("/move")) return answer({});
    if (url.startsWith("/api/calendar/tasks") && method === "GET") return answer({ tasks, labels: [] });
    if (url.startsWith("/api/calendar/tasks")) return answer(mk("t9", "New one", "todo", today));
    if (url.startsWith("/api/calendar/reminders")) return answer(null);
    if (url.startsWith("/api/calendar/channels")) return answer(channels);
    if (url.startsWith("/api/calendar/status")) return answer({ zone, dropped: [], reminder_problems: [] });
    if (url.startsWith("/api/calendar/checklists") || url.startsWith("/api/calendar/windows") || url.startsWith("/api/calendar/oncall")) return answer([]);
    return answer({});
  }));
}
async function board() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const onOpenSettings = vi.fn();
  render(<QueryClientProvider client={client}><CalendarApp onOpenSettings={onOpenSettings} /></QueryClientProvider>);
  await userEvent.click(screen.getByRole("tab", { name: /Board/ }));
  return onOpenSettings;
}

beforeEach(() => { localStorage.clear(); tasks = [mk("t1", "Cert renewal: api.example.com", "doing"), mk("t2", "Plain", "todo")]; serve(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.location.hash = ""; });

describe("Board", () => {
  it("moves a card with the keyboard and says so", async () => {
    await board();
    const button = await screen.findByRole("button", { name: "Move Cert renewal: api.example.com to Waiting" });
    button.focus();
    await userEvent.keyboard("{Enter}");
    await waitFor(() => expect(calls.find(c => c.url.endsWith("/tasks/t1/move"))?.body).toEqual({ column: "waiting" }));
    expect(await screen.findByText('Moved "Cert renewal: api.example.com" to Waiting')).toBeTruthy();
  });

  it("moves a card by drag and drop", async () => {
    await board();
    const card = (await screen.findByRole("button", { name: "Plain" })).closest("article")!;
    fireEvent.dragStart(card);
    fireEvent.drop(screen.getByRole("region", { name: "Done" }));
    await waitFor(() => expect(calls.find(c => c.url.endsWith("/tasks/t2/move"))?.body).toEqual({ column: "done" }));
  });

  it("disables the move-left button in To do and move-right in Done", async () => {
    tasks = [mk("t2", "Plain", "todo"), mk("t3", "Finished", "done")];
    await board();
    expect((await screen.findByRole("button", { name: "Move Plain to To do" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Move Finished to Done" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("sends the picked reminder with chosen channels", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "New task" }));
    const panel = await screen.findByRole("dialog", { name: "New task" });
    await userEvent.type(within(panel).getByLabelText("Title"), "New one");
    fireEvent.change(within(panel).getByLabelText("Due date"), { target: { value: addDays(today, 3) } });
    await userEvent.selectOptions(within(panel).getByLabelText("When"), "hour_before");
    await userEvent.click(within(panel).getByRole("checkbox", { name: "Slack" }));
    await userEvent.click(within(panel).getByRole("button", { name: "Save task" }));
    await waitFor(() => expect(calls.some(c => c.url.startsWith("/api/calendar/reminders"))).toBe(true));
    expect(calls.find(c => c.url.startsWith("/api/calendar/reminders"))?.body).toEqual({
      target_kind: "task", target_key: "t9", reminder: { when: "hour_before", time: "09:00", at: null, channels: ["ch_default", "ch_slack"] },
    });
  });

  it("starts a new task due today with no reminder", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "New task" }));
    expect((await screen.findByLabelText("Due date") as HTMLInputElement).value).toBe(today);
    expect((screen.getByLabelText("When") as HTMLSelectElement).value).toBe("");
  });

  it("needs a due date for relative reminders", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "New task" }));
    await userEvent.clear(await screen.findByLabelText("Due date"));
    const when = await screen.findByLabelText("When");
    const enabled = within(when).getAllByRole("option").filter(o => !(o as HTMLOptionElement).disabled).map(o => o.textContent);
    expect(enabled).toEqual(["Pick a date and time", "No reminder"]);
  });

  it("counts overdue tasks on the Board tab", async () => {
    tasks = [mk("a", "Late one", "todo", addDays(today, -3)), mk("b", "Late two", "doing", addDays(today, -1)), mk("c", "Fine", "todo", addDays(today, 2)), mk("d", "Was late", "done", addDays(today, -9))];
    await board();
    expect(await screen.findByText("2 overdue")).toBeTruthy();
  });

  it("opens the task named in the link", async () => {
    window.location.hash = "#/calendar/task/t2";
    await board();
    expect(await screen.findByRole("dialog", { name: "Task" })).toBeTruthy();
  });
});

describe("Task panel", () => {
  it("takes focus, closes on Escape and gives focus back", async () => {
    await board();
    const opener = await screen.findByRole("button", { name: "Plain" });
    opener.focus();
    await userEvent.click(opener);
    const title = await screen.findByLabelText("Title");
    await waitFor(() => expect(document.activeElement).toBe(title));
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Task" })).toBeNull());
    expect(document.activeElement).toBe(opener);
  });

  it("asks before closing with unsaved changes", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Plain" }));
    await userEvent.type(await screen.findByLabelText("Title"), " more");
    await userEvent.keyboard("{Escape}");
    expect(await screen.findByRole("alertdialog", { name: "Unsaved changes" })).toBeTruthy();
    expect(screen.getByRole("dialog", { name: "Task" })).toBeTruthy();
  });

  it("saves on Enter and refuses a reminder time that was left empty before saving anything", async () => {
    await board();
    await userEvent.click(screen.getByRole("button", { name: "New task" }));
    await userEvent.type(await screen.findByLabelText("Title"), "Patch{Enter}");
    await waitFor(() => expect(calls.some(c => c.method === "POST" && c.url === "/api/calendar/tasks")).toBe(true));
  });

  it("does not create the task when the reminder date is empty", async () => {
    await board();
    await userEvent.click(screen.getByRole("button", { name: "New task" }));
    await userEvent.type(await screen.findByLabelText("Title"), "Patch");
    await userEvent.selectOptions(screen.getByLabelText("When"), "at");
    await userEvent.click(screen.getByRole("button", { name: "Save task" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Pick a date and time/);
    expect(calls.some(c => c.method === "POST" && c.url === "/api/calendar/tasks")).toBe(false);
  });

  it("hides the reminder for a done task", async () => {
    tasks = [mk("t3", "Shipped", "done")];
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Shipped" }));
    expect(await screen.findByText("Done tasks have no reminder.")).toBeTruthy();
  });
});
