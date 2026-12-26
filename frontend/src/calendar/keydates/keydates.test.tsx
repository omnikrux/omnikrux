import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FOUR_COLUMNS } from "../testColumns";
import CalendarApp from "../CalendarApp";

const owner = { id: "p1", name: "Dana" };
const date = { id: "k1", name: "Accounting software", date: "2027-03-01", repeats: "yearly", notice_days: 60, last_day: "2026-12-31", owner, amount: "500", link: "https://example.com", note: "", state: "active", task: { id: "t1" }, version: 3 };
const task = { id: "t1", title: "Decide: keep or cancel Accounting software", column: "todo", done: false, position: 0, due_date: "2026-12-31", label: null, notes: "", steps: [], checklist: null, reminder: null, version: 1, owner, key_date: { id: "k1", name: "Accounting software" } };
let calls: { url: string; method: string; body?: any }[];

beforeEach(() => {
  localStorage.clear();
  window.location.hash = "";
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (v: unknown) => ({ ok: true, status: 200, json: async () => v, text: async () => "" }) as Response;
    if (url.startsWith("/api/calendar/events?")) return answer({ calendars: [], events: [] });
    if (url === "/api/calendar/columns") return answer(FOUR_COLUMNS);
    if (url.startsWith("/api/calendar/tasks")) return answer({ tasks: [task], labels: [] });
    if (url.startsWith("/api/calendar/key-dates")) return answer(method === "GET" ? [date] : date);
    if (url === "/api/hub/team") return answer({ people: [owner] });
    if (url === "/api/hub/across/work") return answer({ apps: [{ id: "calendar", title: "Calendar", state: "answered", why: null, partial: [], items: [{ id: "task:t1", app: "calendar", title: task.title, detail: null, due: task.due_date, state: "open", owner, mine: true, link: "#/calendar/task/t1" }] }] });
    if (url === "/api/calendar/oncall-settings") return answer({ handover: "09:00", pto_days: 25 });
    if (url.startsWith("/api/calendar/status")) return answer({ zone: Intl.DateTimeFormat().resolvedOptions().timeZone, dropped: [], reminder_problems: [] });
    if (url.startsWith("/api/calendar/channels")) return answer({ channels: [], default_id: null });
    return answer([]);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function open(tab: string) {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CalendarApp onOpenSettings={vi.fn()} /></QueryClientProvider>);
  await userEvent.click(screen.getByRole("tab", { name: tab }));
}

describe("Key dates", () => {
  it("lists a date and saves a change with its version", async () => {
    await open("Key dates");
    await userEvent.click(await screen.findByRole("button", { name: /Accounting software/ }));
    const form = screen.getByRole("form", { name: "Key date" });
    expect(within(form).getByText(/Everyone with Calendar can see the amount and the note/)).toBeTruthy();
    const link = within(form).getByLabelText("Link (optional)");
    await userEvent.clear(link);
    await userEvent.type(link, "javascript:alert(1)");
    await userEvent.click(within(form).getByRole("button", { name: "Save key date" }));
    expect(within(form).getByRole("alert").textContent).toMatch(/http/);
    expect(calls.some(c => c.method === "PUT")).toBe(false);
    await userEvent.clear(link);
    await userEvent.click(within(form).getByRole("button", { name: "Save key date" }));
    await waitFor(() => expect(calls.find(c => c.method === "PUT")?.body).toMatchObject({ owner_id: "p1", version: 3, notice_days: 60, link: "" }));
  });

  it("shows a date Monitoring keeps as read only, with its link to the check, and a gone owner as no owner", async () => {
    const was = { ...date };
    Object.assign(date, { managed: true, link: "#/monitoring/alerts", owner: { id: "gone", name: "Old" } });
    try {
      await open("Key dates");
      await userEvent.click(await screen.findByRole("button", { name: /Accounting software/ }));
      const form = screen.getByRole("form", { name: "Key date" });
      expect(within(form).getByText(/Monitoring keeps the name, date and link/)).toBeTruthy();
      expect((within(form).getByLabelText("Name") as HTMLInputElement).readOnly).toBe(true);
      expect(within(form).getByRole("link", { name: "Open the check" }).getAttribute("href")).toBe("#/monitoring/alerts");
      expect(screen.getAllByText(/No owner/).length).toBeGreaterThan(0);
    } finally { Object.assign(date, was); }
  });

  it.each(["Week", "Month"])("shows the date in the %s view when nothing else is there", async (view) => {
    const d = new Date();
    const today = `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, "0")}-${String(d.getDate()).padStart(2, "0")}`;
    const was = date.date;
    date.date = today;
    await open("Calendar");
    await userEvent.click(screen.getByRole("button", { name: view }));
    expect((await screen.findAllByRole("button", { name: /Key date: Accounting software/ })).length).toBeGreaterThan(0);
    date.date = was;
  });

  it("shows its own task once on the board, not again from the work answer", async () => {
    await open("Board");
    await screen.findByText(task.title);
    await waitFor(() => expect(calls.some(c => c.url === "/api/hub/across/work")).toBe(true));
    await new Promise(r => setTimeout(r, 0)); // let the answer render
    expect(screen.getAllByText(task.title)).toHaveLength(1);
    expect(screen.getByText(owner.name)).toBeTruthy(); // the card says who owns it
  });

  it("answers Cancelled from the task only after a yes", async () => {
    await open("Board");
    await userEvent.click(await screen.findByText(task.title));
    expect(screen.queryByRole("button", { name: "Delete task" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Cancelled" }));
    expect(calls.some(c => c.url.endsWith("/decide"))).toBe(false);
    await userEvent.click(screen.getByRole("button", { name: "Yes, it is cancelled" }));
    await waitFor(() => expect(calls.find(c => c.url === "/api/calendar/key-dates/k1/decide")?.body).toEqual({ task_id: "t1", answer: "cancelled" }));
  });
});
