import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { grantsFixture } from "../test/grants";
import { browserZone } from "./api/hooks";
import CalendarApp from "./CalendarApp";
import { FOUR_COLUMNS } from "./testColumns";
import { addDays, dayOf } from "./time";

// A Wednesday morning, so a new event opens today: from 16:00 and at a weekend it opens on the next working day.
vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-23T10:00:00") });
const zone = browserZone();
const today = dayOf(new Date(), zone);
const freeze = (id: string, title: string) => ({ id, kind: "code_freeze", title, notes: "", start_date: today, end_date: today, applies_to: null, exceptions: null });
const maint = { id: "m1", kind: "maintenance", title: "Core DB", notes: "", starts_at: `${addDays(today, -1)}T00:00:00Z`, ends_at: `${addDays(today, 3)}T00:00:00Z`, change_ref: null, systems: [], linked_task_id: null };
const cal = { key: "acc/ops", account_id: "acc", name: "Ops", provider: "caldav", address: "a@example.com", colour: null, writable: true, state: "ok", message: null, updated_at: new Date().toISOString() };

function serve(windows: unknown[] | "fail", calendars: object[] = [cal]) {
  vi.stubGlobal("fetch", vi.fn(async (url: string) => {
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value, text: async () => JSON.stringify(value) }) as Response;
    if (url === "/api/hub/me") return answer({ grants: grantsFixture.current });
    if (url.startsWith("/api/calendar/events?")) return answer({ calendars, events: [] });
    if (url === "/api/calendar/columns") return answer(FOUR_COLUMNS);
    if (url.startsWith("/api/calendar/tasks")) return answer({ tasks: [], labels: [] });
    if (url.startsWith("/api/calendar/windows")) return windows === "fail" ? answer({ detail: { code: "x", message: "Down." } }, 500) : answer(windows);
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
beforeEach(() => localStorage.clear());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("week strip", () => {
  it("shows two lines and opens the rest with a +N button", async () => {
    serve([freeze("f1", "Change freeze"), freeze("f2", "Cert freeze"), freeze("f3", "Release freeze")]);
    show();
    const strip = await screen.findByRole("group", { name: "Freezes, maintenance and on call" });
    expect(within(strip).queryByText("Release freeze")).toBeNull();
    await userEvent.click(within(strip).getByRole("button", { name: /^1 more/ }));
    expect(within(strip).getByText("Release freeze")).toBeTruthy();
  });

  it("marks a phone month day that has a freeze and names it", async () => {
    vi.stubGlobal("matchMedia", (q: string) => ({ matches: true, media: q, addEventListener: () => {}, removeEventListener: () => {} }));
    localStorage.setItem("omnikrux.calendar.view", JSON.stringify("month"));
    serve([freeze("f1", "Change freeze")]);
    show();
    const cell = await screen.findByRole("gridcell", { name: /a code freeze/ });
    expect(cell.querySelector("[data-freeze='true']")).not.toBeNull();
  });

  it("says when freezes and maintenance could not be read", async () => {
    serve("fail");
    show();
    expect((await screen.findAllByText(/Freezes and maintenance could not be read, so none are shown/)).length).toBeGreaterThan(0);
  });
});

describe("event window", () => {
  it("warns about maintenance on that day and still lets the event be saved", async () => {
    serve([maint]);
    show();
    await userEvent.click(await screen.findByRole("button", { name: "New event" }));
    const dialog = await screen.findByRole("dialog", { name: "New event" });
    expect(await within(dialog).findByText("Overlaps maintenance: Core DB.")).toBeTruthy();
    expect((within(dialog).getByRole("button", { name: "Create event" }) as HTMLButtonElement).disabled).toBe(false);
  });

  it("says when the day could not be checked", async () => {
    serve("fail");
    show();
    await userEvent.click(await screen.findByRole("button", { name: "New event" }));
    const dialog = await screen.findByRole("dialog", { name: "New event" });
    expect(await within(dialog).findByText(/could not be read, so overlaps were not checked/)).toBeTruthy();
    expect(within(dialog).queryByText(/No overlap/)).toBeNull();
  });

  it("offers a button that opens Settings when no calendar can take events", async () => {
    serve([], [{ ...cal, writable: false }]);
    const open = show();
    await screen.findByText("Ops", { selector: "span" }).catch(() => null);
    await userEvent.keyboard("c");
    const dialog = await screen.findByRole("dialog", { name: "New event" });
    await userEvent.click(within(dialog).getByRole("button", { name: "Connect a calendar" }));
    expect(open).toHaveBeenCalledWith("mail-accounts");
  });

  it("says no calendar is connected when there is none at all", async () => {
    serve([], []);
    show();
    await screen.findByRole("button", { name: "New event" });
    await userEvent.keyboard("c");
    const dialog = await screen.findByRole("dialog", { name: "New event" });
    await within(dialog).findByText("No calendar is connected yet");
    expect(within(dialog).getByRole("button", { name: "Connect a calendar" })).toBeTruthy();
  });

  const fieldBy = (dialog: HTMLElement, id: string) => dialog.querySelector<HTMLInputElement>(`input#${id}`)!;
  const open = async () => { await userEvent.click(await screen.findByRole("button", { name: "New event" })); return screen.findByRole("dialog", { name: "New event" }); };

  it("stays open and keeps the title when the start date is cleared", async () => {
    serve([]);
    show();
    const dialog = await open();
    await userEvent.type(within(dialog).getByRole("textbox", { name: "Title" }), "Planning");
    await userEvent.clear(fieldBy(dialog, "ev-start"));
    await userEvent.tab();
    expect(await within(dialog).findByText("Pick a start date to see that day.")).toBeTruthy();
    expect((within(dialog).getByRole("textbox", { name: "Title" }) as HTMLInputElement).value).toBe("Planning");
  });

  it("checks every day of an event over several days", async () => {
    const later = { ...freeze("f9", "Change freeze"), start_date: addDays(today, 2), end_date: addDays(today, 2) };
    serve([later]);
    show();
    const dialog = await open();
    await userEvent.click(within(dialog).getByRole("checkbox", { name: "All day" }));
    const end = fieldBy(dialog, "ev-end");
    await userEvent.clear(end);
    await userEvent.type(end, addDays(today, 3));
    await userEvent.tab();
    expect(await within(dialog).findByText("Falls in Change freeze, a code freeze.")).toBeTruthy();
    expect(within(dialog).queryByText(/No overlap/)).toBeNull();
  });

  it("is modal: a click on the dimmed page asks the same question as Close and nothing behind changes", async () => {
    serve([]);
    show();
    const dialog = await open();
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    await userEvent.type(within(dialog).getByRole("textbox", { name: "Title" }), "Keep me");
    const scrim = document.querySelector<HTMLElement>('[class*="scrim"]')!;
    await userEvent.pointer({ keys: "[MouseLeft]", target: scrim });
    expect(await screen.findByRole("alertdialog", { name: "Unsaved changes" })).toBeTruthy();
    expect((within(dialog).getByRole("textbox", { name: "Title" }) as HTMLInputElement).value).toBe("Keep me");
  });

  it("shows the day without the draft or an overlap line when no calendar can take events, and no empty button strip", async () => {
    serve([], [{ ...cal, writable: false }]);
    show();
    await screen.findByRole("button", { name: "New event" });
    await userEvent.keyboard("c");
    const dialog = await screen.findByRole("dialog", { name: "New event" });
    await within(dialog).findByText("No calendar can take new events yet");
    expect(within(dialog).getByRole("button", { name: "Connect a calendar" })).toBeTruthy();
    expect(within(dialog).getAllByRole("button", { name: "Close" }).length).toBeGreaterThan(0);
    expect(within(dialog).queryByRole("textbox", { name: "Title" })).toBeNull();
    expect(dialog.querySelector('[class*="dayPreview"]')).toBeNull();
  });

  it("names a calendar that cannot be reached in what else is on", async () => {
    serve([], [cal, { ...cal, key: "acc/work", name: "x110b work", state: "unreachable" }]);
    show();
    const dialog = await open();
    expect(await within(dialog).findByText("x110b work can't be reached, so its events aren't listed.")).toBeTruthy();
  });
});
