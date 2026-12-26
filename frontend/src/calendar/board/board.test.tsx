import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { browserZone } from "../api/hooks";
import CalendarApp from "../CalendarApp";
import { label, readValue } from "../../design/when";
import { FOUR_COLUMNS } from "../testColumns";
import { addDays, dayOf } from "../time";
import { grantsFixture } from "../../test/grants";

const zone = browserZone();
const today = dayOf(new Date(), zone);
const mk = (id: string, title: string, column: string, due: string | null = null) => ({
  id, title, column, position: 1, due_date: due, label: null, notes: "", steps: [], checklist: null, reminder: null, done: column === "done",
});
const channels = { channels: [{ id: "ch_omnikrux", kind: "omnikrux", name: "OmniKrux", is_default: false }, { id: "ch_default", kind: "slack", name: "Ops alerts", is_default: true }, { id: "ch_slack", kind: "slack", name: "Slack", is_default: false }], default_id: "ch_default" };

let calls: { url: string; method: string; body?: any }[];
let tasks: object[];
let cols: { key: string; name: string }[] = FOUR_COLUMNS;
let refuseColumns = 0;
let work: object[] | "fail" = [];
const wk = (id: string, app: string, title: string, over: object = {}) => ({ id, app, title, detail: "Why it matters", due: today, state: "open", owner: { id: "u1", name: "Pat Doe" }, mine: false, link: `#/${app}/x`, ...over });
function serve() {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (value: unknown) => ({ ok: true, status: 200, json: async () => value, text: async () => "" }) as Response;
    if (url === "/api/hub/me") return answer({ grants: grantsFixture.current });
    if (url.startsWith("/api/calendar/events?")) return answer({ calendars: [], events: [] });
    if (url === "/api/hub/across/work") {
      if (work === "fail") return { ok: false, status: 502, json: async () => ({}), text: async () => "" } as Response;
      return answer({ read_at: "", apps: [{ id: "compliance", title: "Compliance", state: "answered", why: null, partial: [], items: work }] });
    }
    if (url.includes("/move")) return answer({});
    if (url === "/api/calendar/columns" && method === "PUT" && refuseColumns-- > 0) return { ok: false, status: 409, json: async () => ({ detail: { code: "changed", message: "The board changed." } }), text: async () => "" } as Response;
    if (url === "/api/calendar/columns") return answer(cols);
    if (url === "/api/calendar/columns" && method === "PUT") return answer([]);
    if (url.startsWith("/api/calendar/tasks") && method === "GET") return answer({ tasks, labels: [] });
    if (url.startsWith("/api/calendar/tasks")) return answer(mk("t9", "New one", "todo", today));
    if (url.startsWith("/api/calendar/reminders")) return answer(null);
    if (url.startsWith("/api/calendar/channels")) return answer(channels);
    if (url.startsWith("/api/calendar/status")) return answer({ zone, dropped: [], reminder_problems: [] });
    if (url === "/api/calendar/oncall-settings") return answer({ handover: "09:00", pto_days: 25 });
    if (url === "/api/calendar/people" || url === "/api/calendar/pto") return answer([]);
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

beforeEach(() => { work = []; cols = FOUR_COLUMNS; localStorage.clear(); tasks = [mk("t1", "Cert renewal: api.example.com", "doing"), mk("t2", "Plain", "todo")]; serve(); });
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.location.hash = ""; });

describe("Board", () => {
  it("keeps the keyboard in a task a Viewer opens, so Escape closes it", async () => {
    grantsFixture.current = [{ app: "calendar", role: "viewer", scope: {} }];
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Plain" }));
    const dialog = await screen.findByRole("dialog", { name: "Task" });
    await waitFor(() => expect(dialog.contains(document.activeElement)).toBe(true));
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "Task" })).toBeNull());
  });

  it("tells a Viewer once why nothing can be changed and turns the actions off", async () => {
    grantsFixture.current = [{ app: "calendar", role: "viewer", scope: {} }];
    await board();
    expect(await screen.findByText(/This needs Operator/)).toBeTruthy();
    expect((screen.getByRole("button", { name: "New task" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Edit workflow" }) as HTMLButtonElement).disabled).toBe(true);
    expect((await screen.findAllByRole("button", { name: /^Move Plain to/ })).every(b => (b as HTMLButtonElement).disabled)).toBe(true);
  });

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

  it("moves a card to a column on its right with the full drag sequence (R6)", async () => {
    await board();
    for (const [target, name] of [["doing", "Doing"], ["waiting", "Waiting"]]) {
      calls.length = 0;
      const card = (await screen.findByRole("button", { name: "Plain" })).closest("article")!;
      const col = screen.getByRole("region", { name });
      fireEvent.dragStart(card);
      fireEvent.dragEnter(col);
      fireEvent.dragOver(col);
      fireEvent.drop(within(col).getByRole("button", { name: /Add task/ })); // a child of the column: the drop bubbles
      fireEvent.dragEnd(card);
      await waitFor(() => expect(calls.find(c => c.url.endsWith("/tasks/t2/move"))?.body).toEqual({ column: target }));
    }
  });

  it("disables the move-left button in To do and move-right in Done", async () => {
    tasks = [mk("t2", "Plain", "todo"), mk("t3", "Finished", "done")];
    await board();
    expect((await screen.findByRole("button", { name: "Move Plain to To do" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "Move Finished to Done" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("asks before an address change throws away typed text, and not for an untouched form or another app", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "New task" }));
    const panel = await screen.findByRole("dialog", { name: "New task" });
    const here = location.hash;
    await userEvent.type(within(panel).getByLabelText("Title"), "Half typed");
    location.hash = "#/calendar/week/2026-01-05";
    expect(await screen.findByRole("alertdialog", { name: "Unsaved changes" })).toBeTruthy();
    expect(location.hash).toBe(here);
    await userEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect((within(screen.getByRole("dialog", { name: "New task" })).getByLabelText("Title") as HTMLInputElement).value).toBe("Half typed");
    location.hash = "#/email"; // another app's address leaves the form alone
    await new Promise(r => setTimeout(r, 50));
    expect(screen.getByRole("dialog", { name: "New task" })).toBeTruthy();
    location.hash = "#/calendar/week/2026-01-05";
    await userEvent.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "New task" })).toBeNull());
    await waitFor(() => expect(location.hash).toBe("#/calendar/week/2026-01-05"));
  });

  it("closes an untouched form when the address changes", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "New task" }));
    await screen.findByRole("dialog", { name: "New task" });
    location.hash = "#/calendar/week/2026-01-05";
    await waitFor(() => expect(screen.queryByRole("dialog", { name: "New task" })).toBeNull());
  });

  it("sends the picked reminder with chosen channels", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "New task" }));
    const panel = await screen.findByRole("dialog", { name: "New task" });
    await userEvent.type(within(panel).getByLabelText("Title"), "New one");
    const dueBox = within(panel).getByLabelText("Due date");
    fireEvent.change(dueBox, { target: { value: addDays(today, 3) } });
    fireEvent.blur(dueBox);
    await userEvent.selectOptions(within(panel).getByLabelText("When"), "hour_before");
    await userEvent.click(within(panel).getByRole("checkbox", { name: "Slack" }));
    await userEvent.click(within(panel).getByRole("button", { name: "Save task" }));
    await waitFor(() => expect(calls.some(c => c.url === "/api/calendar/reminders")).toBe(true));
    expect(calls.find(c => c.url === "/api/calendar/reminders/check")?.body).toMatchObject({ due_date: addDays(today, 3) }); // checked before the task is created (R1)
    expect(calls.find(c => c.url === "/api/calendar/reminders")?.body).toEqual({
      target_kind: "task", target_key: "t9", reminder: { when: "hour_before", time: "09:00", at: null, channels: ["ch_default", "ch_slack"] },
    });
  });

  it("keeps relative reminders off until a due date is set (R1)", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "New task" }));
    const panel = await screen.findByRole("dialog", { name: "New task" });
    const dueBox = within(panel).getByLabelText("Due date");
    fireEvent.change(dueBox, { target: { value: "" } });
    fireEvent.blur(dueBox);
    expect(await within(panel).findByText("Pick a due date first.")).toBeTruthy();
    expect((within(panel).getByRole("option", { name: /hour before/i }) as HTMLOptionElement).disabled).toBe(true);
  });

  it("starts a new task due today with no reminder", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "New task" }));
    expect((await screen.findByLabelText("Due date") as HTMLInputElement).value).toBe(label(readValue(today)!, "date"));
    expect((screen.getByLabelText("When") as HTMLSelectElement).value).toBe("");
  });

  it("needs a due date for relative reminders", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "New task" }));
    const dueBox = await screen.findByLabelText("Due date");
    await userEvent.clear(dueBox);
    fireEvent.blur(dueBox);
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

  it("asks before another task replaces typed text, then the new task wins", async () => {
    tasks = [mk("t2", "Plain", "todo"), mk("t3", "Other", "todo")];
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Plain" }));
    await userEvent.type(await screen.findByLabelText("Title"), " more");
    await userEvent.click(screen.getByRole("button", { name: "Other" }));
    expect(await screen.findByRole("alertdialog", { name: "Unsaved changes" })).toBeTruthy();
    expect((screen.getByLabelText("Title") as HTMLInputElement).value).toBe("Plain more");
    await userEvent.click(screen.getByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect((screen.getByLabelText("Title") as HTMLInputElement).value).toBe("Other"));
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

  it("picking another column only changes the field, Save task saves (R24)", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Plain" }));
    const panel = await screen.findByRole("dialog", { name: "Task" });
    await userEvent.click(within(panel).getByRole("button", { name: "Waiting" }));
    await userEvent.click(within(panel).getByRole("button", { name: "Done" }));
    expect(calls.some(c => c.method !== "GET" && c.url.startsWith("/api/calendar/tasks"))).toBe(false);
    expect(screen.getByRole("dialog", { name: "Task" })).toBeTruthy();
    expect(within(panel).getByRole("button", { name: "Done" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("puts the cursor in the step that Add a step adds (R23)", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Plain" }));
    await userEvent.click(await screen.findByRole("button", { name: "Add a step" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Step 1")));
  });

  it("says a task due today is due today (R22)", async () => {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "New task" }));
    expect(await screen.findByText(/^Due today\. Shows on the calendar/)).toBeTruthy();
  });

  it("hides the reminder for a done task", async () => {
    tasks = [mk("t3", "Shipped", "done")];
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Shipped" }));
    expect(await screen.findByText("Done tasks have no reminder.")).toBeTruthy();
  });
});

describe("Workflow editing", () => {
  const saved = () => calls.find(c => c.method === "PUT" && c.url === "/api/calendar/columns")?.body;
  async function edit() {
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Edit workflow" }));
  }

  it("Escape closes an untouched editor and asks first when something changed", async () => {
    tasks = [mk("t2", "Plain", "todo")];
    await edit();
    await userEvent.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("button", { name: "Save workflow" })).toBeNull());
    await userEvent.click(await screen.findByRole("button", { name: "Edit workflow" }));
    await userEvent.type(screen.getByLabelText("Name of column 2"), "x");
    await userEvent.keyboard("{Escape}");
    expect(await screen.findByRole("alertdialog", { name: "Unsaved changes" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect(screen.getByRole("button", { name: "Save workflow" })).toBeTruthy();
    await userEvent.keyboard("{Escape}");
    await userEvent.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Save workflow" })).toBeNull());
  });

  it("asks before Back throws away typed text in the workflow editor, and not when untouched", async () => {
    tasks = [mk("t2", "Plain", "todo")];
    await edit();
    location.hash = "#/calendar/checklists";
    await waitFor(() => expect(screen.queryByRole("button", { name: "Save workflow" })).toBeNull());
    location.hash = "#/calendar/board";
    await userEvent.click(await screen.findByRole("button", { name: "Edit workflow" }));
    await userEvent.type(screen.getByLabelText("Name of column 2"), "x");
    location.hash = "#/calendar/checklists";
    expect(await screen.findByRole("alertdialog", { name: "Unsaved changes" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect((screen.getByLabelText("Name of column 2") as HTMLInputElement).value).toMatch(/x$/);
  });

  it("renames, adds before Done and removes Waiting, asking where its tasks go", async () => {
    tasks = [mk("t1", "On hold", "waiting"), mk("t2", "Plain", "todo")];
    await edit();
    const doing = screen.getByLabelText("Name of column 2");
    await userEvent.clear(doing);
    await userEvent.type(doing, "In progress");
    await userEvent.click(screen.getByRole("button", { name: "Remove Waiting" }));
    // Waiting has a task: it asks, inside the column, where the task goes.
    const ask = within(screen.getByRole("group", { name: /Where do the tasks of Waiting go/ }));
    await userEvent.selectOptions(ask.getByLabelText(/Its 1 task goes to/), "doing");
    await userEvent.click(ask.getByRole("button", { name: "Remove column" }));
    await userEvent.click(screen.getByRole("button", { name: "+ Add column" }));
    // The new column goes in before Done (column 3), and Done stays last (R11).
    const fresh = screen.getByLabelText("Name of column 3");
    await userEvent.type(fresh, "Review");
    expect((screen.getByLabelText("Name of column 4") as HTMLInputElement).value).toBe("Done");
    await userEvent.click(screen.getByRole("button", { name: "Save workflow" }));
    await waitFor(() => expect(saved()).toEqual({
      columns: [{ key: "todo", name: "To do" }, { key: "doing", name: "In progress" }, { key: null, name: "Review" }, { key: "done", name: "Done" }],
      move: { waiting: "doing" },
    }));
  });

  it("Save mine over it sends no key for a column the other person removed", async () => {
    tasks = [];
    await edit();
    cols = FOUR_COLUMNS.filter(c => c.key !== "waiting"); // someone else removed Waiting while this editor was open
    refuseColumns = 1;
    await userEvent.type(screen.getByLabelText("Name of column 2"), "x");
    await userEvent.click(screen.getByRole("button", { name: "Save workflow" }));
    await userEvent.click(await screen.findByRole("button", { name: "Save mine over it" }));
    await userEvent.click(await screen.findByRole("button", { name: "Save mine" }));
    await waitFor(() => expect(calls.filter(c => c.method === "PUT" && c.url === "/api/calendar/columns").length).toBe(2));
    const sent = calls.filter(c => c.method === "PUT" && c.url === "/api/calendar/columns")[1].body.columns;
    expect(sent.find((c: { name: string }) => c.name === "Waiting").key).toBeNull();
    expect(sent.find((c: { name: string }) => c.name === "To do").key).toBe("todo");
    cols = FOUR_COLUMNS;
  });

  it("removes an empty column without asking, and keeps at least one", async () => {
    tasks = [];
    await edit();
    await userEvent.click(screen.getByRole("button", { name: "Remove Waiting" }));
    expect(screen.queryByRole("group", { name: /Where do the tasks/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Remove Doing" }));
    await userEvent.click(screen.getByRole("button", { name: "Remove To do" }));
    expect((screen.getByRole("button", { name: "Remove Done" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("refuses an empty or repeated name and Cancel leaves the board alone", async () => {
    await edit();
    await userEvent.clear(screen.getByLabelText("Name of column 1"));
    expect(screen.getByRole("alert").textContent).toMatch(/needs a name/);
    expect((screen.getByRole("button", { name: "Save workflow" }) as HTMLButtonElement).disabled).toBe(true);
    await userEvent.click(screen.getByRole("button", { name: "Cancel" }));
    await userEvent.click(await screen.findByRole("button", { name: "Close without saving" }));
    expect(saved()).toBeUndefined();
    expect(await screen.findByRole("region", { name: "To do" })).toBeTruthy();
  });

  it("warns how many done tasks reopen when the done role moves, and asks first (R25)", async () => {
    tasks = [mk("t1", "Shipped", "done"), mk("t3", "Also shipped", "done"), mk("t2", "Plain", "todo")];
    await edit();
    // Done moves left: Waiting becomes the last column.
    const grip = screen.getByRole("button", { name: /^Move Done, column 4/ });
    grip.focus();
    await userEvent.keyboard("{ArrowLeft}");
    await userEvent.click(screen.getByRole("button", { name: "Save workflow" }));
    const ask = await screen.findByRole("alertdialog", { name: "Reopen done tasks" });
    expect(ask.textContent).toMatch(/reopens 2 done tasks/);
    expect(saved()).toBeUndefined();
    await userEvent.click(within(ask).getByRole("button", { name: "Yes, reopen them and save" }));
    await waitFor(() => expect(saved()).toBeDefined());
  });

  it("does not warn when the done column stays last", async () => {
    tasks = [mk("t1", "Shipped", "done")];
    await edit();
    await userEvent.click(screen.getByRole("button", { name: "Save workflow" }));
    await waitFor(() => expect(saved()).toBeDefined());
    expect(screen.queryByRole("alertdialog")).toBeNull();
  });

  it("counts the last column as done", async () => {
    tasks = [mk("t1", "Shipped", "review"), mk("t2", "Open", "todo", addDays(today, -2))];
    tasks[0] = { ...tasks[0], done: true };
    cols = [{ key: "todo", name: "To do" }, { key: "review", name: "Review" }];
    await board();
    expect(await screen.findByText("1 overdue")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Show older" })).toBeTruthy();
  });
});

describe("Tasks other apps gave to people (X158)", () => {
  it("shows them on the board with their app and owner, and refuses a drag", async () => {
    work = [wk("w1", "compliance", "Renew the TLS policy"), wk("w2", "secops", "Fix the open port", { state: "done", mine: true })];
    await board();
    const card = (await screen.findByRole("button", { name: "Renew the TLS policy" })).closest("article") as HTMLElement;
    expect(within(card).getByText("Compliance")).toBeTruthy();
    expect(within(card).getByText("Pat Doe")).toBeTruthy();
    expect(within(card).queryByRole("button", { name: /Move/ })).toBeNull();
    fireEvent.dragStart(card);
    expect((await screen.findByRole("alert")).textContent).toContain("Finish this in Compliance.");
    const done = (await screen.findByRole("button", { name: "Fix the open port" })).closest("article") as HTMLElement;
    expect(within(done).getByText("Security")).toBeTruthy();
    expect(within(done).queryByText("Pat Doe")).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Hide Compliance and Security tasks" }));
    expect(screen.queryByRole("button", { name: "Renew the TLS policy" })).toBeNull();
  });

  it("opens a panel that points to the app that owns the task", async () => {
    work = [wk("w1", "secops", "Fix the open port")];
    await board();
    await userEvent.click(await screen.findByRole("button", { name: "Fix the open port" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByRole("link", { name: "Open in Security" }).getAttribute("href")).toBe("#/secops/x");
  });

  it("works as before when the hub cannot answer", async () => {
    work = "fail";
    await board();
    expect(await screen.findByRole("button", { name: "Plain" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: /Compliance and Security tasks/ })).toBeNull();
    expect(await screen.findByText(/could not be loaded, so they are not shown/)).toBeTruthy();
  });

  it("says nothing extra when every app answered", async () => {
    work = [];
    await board();
    await screen.findByRole("button", { name: "Plain" });
    expect(screen.queryByText(/did not answer/)).toBeNull();
  });

  it("shows one on its due day in the month view", async () => {
    work = [wk("w1", "compliance", "Late policy", { due: today })];
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(<QueryClientProvider client={client}><CalendarApp onOpenSettings={vi.fn()} /></QueryClientProvider>);
    expect(await screen.findByRole("button", { name: /Compliance task: Late policy/ })).toBeTruthy();
  });
});
