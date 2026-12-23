import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FOUR_COLUMNS } from "../testColumns";
import CalendarApp from "../CalendarApp";

const list = [{ id: "c1", title: "Patch Tuesday", label: "patching", steps: [{ text: "Snapshot", done: false }], schedule: { every: "week", day: 1, due_after_days: 2 }, during_freeze: false, next: "2027-01-01", last: { occurrence: "2026-12-25", state: "created", task_id: "t1" } }];
let calls: { url: string; method: string; body?: any }[];

beforeEach(() => {
  localStorage.clear();
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ url, method, body: init?.body ? JSON.parse(String(init.body)) : undefined });
    const answer = (v: unknown) => ({ ok: true, status: 200, json: async () => v, text: async () => "" }) as Response;
    if (url.startsWith("/api/calendar/events?")) return answer({ calendars: [], events: [] });
    if (url === "/api/calendar/columns") return answer(FOUR_COLUMNS);
    if (url.startsWith("/api/calendar/tasks")) return answer({ tasks: [], labels: [] });
    if (url.startsWith("/api/calendar/checklists")) return answer(method === "GET" ? list : list[0]);
    if (url === "/api/calendar/oncall-settings") return answer({ handover: "09:00", pto_days: 25 });
    if (url === "/api/calendar/people" || url === "/api/calendar/pto") return answer([]);
    if (url.startsWith("/api/calendar/windows") || url.startsWith("/api/calendar/oncall")) return answer([]);
    if (url.startsWith("/api/calendar/status")) return answer({ zone: Intl.DateTimeFormat().resolvedOptions().timeZone, dropped: [], reminder_problems: [] });
    if (url.startsWith("/api/calendar/channels")) return answer({ channels: [], default_id: null });
    return answer(null);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function open() {
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><CalendarApp onOpenSettings={vi.fn()} /></QueryClientProvider>);
  await userEvent.click(screen.getByRole("tab", { name: "Checklists" }));
}

async function addStep(text = "Check it") {
  await userEvent.click(screen.getByRole("button", { name: "Add step" }));
  await userEvent.type(await screen.findByLabelText(/^Step \d+$/, undefined, { timeout: 2000 }), text);
}

describe("Recurring checklists", () => {
  it("shows next due and last made on the list card", async () => {
    await open();
    expect(await screen.findByText("Next due 1 Jan, last made 25 Dec")).toBeTruthy();
  });

  it("shows next and last of a checklist", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: /Patch Tuesday/ }));
    expect(await screen.findByText("Next: Fri 1 Jan 2027")).toBeTruthy();
    expect(screen.getByText(/Last: Fri 25 Dec 2026/)).toBeTruthy();
  });

  it("asks before a tab click or Back throws away typed text, and not for an untouched editor", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "New" }));
    await userEvent.click(screen.getByRole("tab", { name: "Calendar" }));
    await waitFor(() => expect(screen.getByRole("tab", { name: "Calendar" }).getAttribute("aria-selected")).toBe("true"));
    await userEvent.click(screen.getByRole("tab", { name: "Checklists" }));
    await userEvent.click(await screen.findByRole("button", { name: "New" }));
    await userEvent.type(screen.getByLabelText("Checklist name"), "Half typed");
    await userEvent.click(screen.getByRole("tab", { name: "Calendar" }));
    expect(await screen.findByRole("alertdialog", { name: "Unsaved changes" })).toBeTruthy();
    expect(screen.getByRole("tab", { name: "Checklists" }).getAttribute("aria-selected")).toBe("true");
    await userEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    expect((screen.getByLabelText("Checklist name") as HTMLInputElement).value).toBe("Half typed");
    await userEvent.click(screen.getByRole("tab", { name: "Calendar" }));
    await userEvent.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect(screen.getByRole("tab", { name: "Calendar" }).getAttribute("aria-selected")).toBe("true"));
  });

  it("asks before another checklist or New replaces typed text, then the new form wins", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "New" }));
    await userEvent.type(screen.getByLabelText("Checklist name"), "Half typed");
    await userEvent.click(screen.getByRole("button", { name: /Patch Tuesday/ }));
    expect(await screen.findByRole("alertdialog", { name: "Unsaved changes" })).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: "Keep editing" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Checklist name")));
    await userEvent.click(screen.getByRole("button", { name: /Patch Tuesday/ }));
    await userEvent.click(await screen.findByRole("button", { name: "Close without saving" }));
    await waitFor(() => expect((screen.getByLabelText("Checklist name") as HTMLInputElement).value).toBe("Patch Tuesday"));
  });

  it("puts the cursor in the step that Add step adds (R12)", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "New" }));
    await userEvent.click(screen.getByRole("button", { name: "Add step" }));
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Step 1")));
  });

  it("saves a weekly schedule", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "New" }));
    await userEvent.type(screen.getByLabelText("Checklist name"), "Backups");
    await addStep();
    await userEvent.clear(screen.getByLabelText("Due after (days)"));
    await userEvent.type(screen.getByLabelText("Due after (days)"), "2");
    await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
    await waitFor(() => expect(calls.find(c => c.method === "POST" && c.url === "/api/calendar/checklists")?.body.schedule).toEqual({ every: "week", day: 0, due_after_days: 2 }));
  });

  it("saves a daily schedule", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "New" }));
    await userEvent.type(screen.getByLabelText("Checklist name"), "Rounds");
    await addStep();
    await userEvent.selectOptions(screen.getByLabelText("Repeats"), "day");
    await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
    await waitFor(() => expect(calls.find(c => c.method === "POST" && c.url === "/api/calendar/checklists")?.body.schedule).toMatchObject({ every: "day" }));
  });

  it("saves a custom schedule: every 3 days, and chosen weekdays", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "New" }));
    await userEvent.type(screen.getByLabelText("Checklist name"), "Odd");
    await addStep();
    await userEvent.selectOptions(screen.getByLabelText("Repeats"), "custom");
    await userEvent.clear(screen.getByLabelText("Every how many"));
    await userEvent.type(screen.getByLabelText("Every how many"), "3");
    await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
    await waitFor(() => expect(calls.find(c => c.method === "POST")?.body.schedule).toMatchObject({ every: "custom", every_n: 3, every_unit: "day" }));
    calls.length = 0;
    await userEvent.click(await screen.findByRole("button", { name: "New" }));
    await userEvent.type(screen.getByLabelText("Checklist name"), "Days");
    await addStep();
    await userEvent.selectOptions(screen.getByLabelText("Repeats"), "custom");
    await userEvent.selectOptions(screen.getByLabelText("Unit"), "weekdays");
    await userEvent.click(screen.getByLabelText("Wednesday"));
    await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
    await waitFor(() => expect(calls.find(c => c.method === "POST")?.body.schedule).toMatchObject({ every: "custom", every_unit: "weekdays", weekdays: [0, 2] }));
  });

  it("refuses a checklist without steps and says where to fix it (R29)", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "New" }));
    await userEvent.type(screen.getByLabelText("Checklist name"), "Empty");
    await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/at least one step/);
    expect(calls.some(c => c.method === "POST")).toBe(false);
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("button", { name: "Add step" })));
  });

  it("opens a checklist that has no steps, takes a step and saves it (RV-18)", async () => {
    const saved = list[0].steps;
    list[0].steps = [];
    try {
      await open();
      await userEvent.click(await screen.findByRole("button", { name: /^Patch Tuesday/ }));
      await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
      expect((await screen.findByRole("alert")).textContent).toMatch(/at least one step/);
      await addStep("Snapshot");
      await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
      await waitFor(() => expect(calls.find(c => c.method === "PUT")?.body.steps).toEqual([{ text: "Snapshot", done: false }]));
    } finally { list[0].steps = saved; }
  });

  it("refuses a blank step before sending (RV-18)", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: /^Patch Tuesday/ }));
    await userEvent.click(screen.getByRole("button", { name: "Add step" }));
    await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/Step 2 is empty/);
    expect(calls.some(c => c.method === "PUT")).toBe(false);
  });

  it("adds a step on Enter instead of saving (R26)", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "New" }));
    await userEvent.click(screen.getByRole("button", { name: "Add step" }));
    await userEvent.type(await screen.findByLabelText("Step 1"), "First{Enter}");
    await waitFor(() => expect(document.activeElement).toBe(screen.getByLabelText("Step 2")));
    expect(calls.some(c => c.method === "POST")).toBe(false);
  });

  it("words the reminder line by Due after (R28)", async () => {
    await open();
    await userEvent.click(await screen.findByRole("button", { name: "New" }));
    expect(screen.getByText(/with no reminder/)).toBeTruthy();
    await userEvent.clear(screen.getByLabelText("Due after (days)"));
    await userEvent.type(screen.getByLabelText("Due after (days)"), "2");
    expect(screen.getByText(/reminder 1 day before the due date/)).toBeTruthy();
  });
});
