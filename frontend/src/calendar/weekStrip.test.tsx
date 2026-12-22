import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { grantsFixture } from "../test/grants";
import { browserZone } from "./api/hooks";
import CalendarApp from "./CalendarApp";
import { FOUR_COLUMNS } from "./testColumns";
import { addDays, dayOf } from "./time";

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
    await userEvent.click(within(strip).getByRole("button", { name: /^\+1/ }));
    expect(within(strip).getByText("Release freeze")).toBeTruthy();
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
});
