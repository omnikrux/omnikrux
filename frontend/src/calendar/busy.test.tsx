import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { grantsFixture } from "../test/grants";
import { browserZone } from "./api/hooks";
import CalendarApp from "./CalendarApp";
import { FOUR_COLUMNS } from "./testColumns";
import { dayOf } from "./time";

// A Wednesday morning.
vi.useFakeTimers({ toFake: ["Date"], now: new Date("2026-12-23T10:00:00") });
const zone = browserZone();
const today = dayOf(new Date(), zone);
const cal = { key: "acc/ops", account_id: "acc", name: "Ops", provider: "caldav", address: "a@example.com", colour: null, writable: true, state: "ok", message: null, updated_at: new Date().toISOString() };

function serve(accounts: object[], slots: object[] = [], unknown: string[] = [], calendars: object[] = [cal]) {
  const f = vi.fn(async (url: string, init?: RequestInit) => {
    const answer = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value, text: async () => JSON.stringify(value) }) as Response;
    if (url === "/api/hub/me") return answer({ grants: grantsFixture.current });
    if (url.startsWith("/api/calendar/events?")) return answer({ calendars, events: [] });
    if (url.startsWith("/api/calendar/busy?")) return answer({ accounts });
    if (url === "/api/calendar/find-time") return answer({ slots, unknown });
    if (url === "/api/calendar/columns") return answer(FOUR_COLUMNS);
    if (url.startsWith("/api/calendar/tasks")) return answer({ tasks: [], labels: [] });
    if (url.startsWith("/api/calendar/windows") || url.startsWith("/api/calendar/oncall") && url !== "/api/calendar/oncall-settings") return answer([]);
    if (url === "/api/calendar/oncall-settings") return answer({ handover: "09:00", pto_days: 25 });
    if (url === "/api/calendar/people" || url === "/api/calendar/pto") return answer([]);
    if (url.startsWith("/api/calendar/status")) return answer({ zone, dropped: [], reminder_problems: [] });
    if (url.startsWith("/api/calendar/channels")) return answer({ channels: [], default_id: null });
    if (url.startsWith("/api/calendar/reminders")) return answer(null);
    if (url.startsWith("/api/calendar/checklists")) return answer([]);
    if (url.startsWith("/api/calendar/notes")) return answer({ text: "", updated_at: null });
    void init;
    return answer({});
  });
  vi.stubGlobal("fetch", f);
  return f;
}
function show() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><CalendarApp onOpenSettings={vi.fn()} /></QueryClientProvider>);
}
const at = (h: number) => new Date(`${today}T${String(h).padStart(2, "0")}:00:00`).toISOString();
const bo = { id: "acc_b", name: "Work", owner_name: "Bo", unknown: false, blocks: [{ start: at(13), end: at(14), all_day: false }] };
beforeEach(() => localStorage.clear());
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("colleagues' busy times", () => {
  it("are off until switched on, then show Busy and a name that cannot be opened", async () => {
    serve([bo]);
    show();
    const box = await screen.findByRole("checkbox", { name: "Show when Bo is busy" });
    expect(screen.queryByRole("note", { name: /Bo is busy/ })).toBeNull();
    await userEvent.click(box);
    const block = await screen.findByRole("note", { name: "Bo is busy 13:00 to 14:00" });
    expect(block.textContent).toBe("Busy: Bo");
    expect(within(block).queryByRole("button")).toBeNull();
    expect(block.closest("button")).toBeNull();
  });

  it("say unknown, and draw nothing, when the calendar could not be read", async () => {
    serve([{ ...bo, unknown: true, blocks: [] }]);
    show();
    await userEvent.click(await screen.findByRole("checkbox", { name: "Show when Bo is busy" }));
    expect((await screen.findAllByText(/Unknown: its calendar could not be read/)).length).toBeGreaterThan(0);
    expect(screen.queryByRole("note")).toBeNull();
  });
});

describe("find a time", () => {
  it("lists slots for the chosen colleagues and opens the new event form with one", async () => {
    const f = serve([bo], [{ start: at(15), end: at(16) }]);
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Find a time" }));
    const panel = await screen.findByRole("region", { name: "Find a time" });
    await userEvent.click(await within(panel).findByRole("checkbox", { name: "Bo" }));
    await userEvent.click(within(panel).getByRole("button", { name: "Find a time" }));
    const sent = await waitFor(() => { const c = f.mock.calls.find(x => x[0] === "/api/calendar/find-time"); expect(c).toBeTruthy(); return JSON.parse(String(c![1]!.body)); });
    expect(sent.accounts).toEqual(["acc", "acc_b"]);
    const slot = await within(panel).findByRole("button", { name: /15:00 to 16:00/ });
    await userEvent.click(slot);
    expect(((await screen.findByLabelText("Starts")) as HTMLInputElement).value).toMatch(/15:00/);
  });

  it("counts only your own accounts as You and lists a fully shared colleague as a choice", async () => {
    const shared = { ...cal, key: "acc_f/cal", account_id: "acc_f", name: "Cal", address: "f@example.com", mine: false };
    const f = serve([], [{ start: at(15), end: at(16) }], [], [cal, shared]);
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Find a time" }));
    const panel = await screen.findByRole("region", { name: "Find a time" });
    await userEvent.click(await within(panel).findByRole("checkbox", { name: "f@example.com" }));
    await userEvent.click(within(panel).getByRole("button", { name: "Find a time" }));
    const sent = await waitFor(() => { const c = f.mock.calls.find(x => x[0] === "/api/calendar/find-time"); expect(c).toBeTruthy(); return JSON.parse(String(c![1]!.body)); });
    expect(sent.accounts).toEqual(["acc", "acc_f"]);
  });

  it("opens the form with the chosen length", async () => {
    serve([bo], [{ start: at(15), end: at(16) }]);
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Find a time" }));
    const panel = await screen.findByRole("region", { name: "Find a time" });
    await userEvent.click(await within(panel).findByRole("checkbox", { name: "Bo" }));
    await userEvent.selectOptions(within(panel).getByLabelText("Length"), "90");
    await userEvent.click(within(panel).getByRole("button", { name: "Find a time" }));
    await userEvent.click(await within(panel).findByRole("button", { name: /15:00 to 16:00/ }));
    expect(((await screen.findByLabelText("Ends")) as HTMLInputElement).value).toMatch(/16:30/);
  });

  it("says when nothing suits, and names whoever could not be read", async () => {
    serve([bo], [], ["acc_b"]);
    show();
    await userEvent.click(await screen.findByRole("button", { name: "Find a time" }));
    const panel = await screen.findByRole("region", { name: "Find a time" });
    await userEvent.click(await within(panel).findByRole("checkbox", { name: "Bo" }));
    await userEvent.click(within(panel).getByRole("button", { name: "Find a time" }));
    expect(await within(panel).findByText(/No time suits everybody/)).toBeTruthy();
    expect(within(panel).getByText(/Bo: Unknown/)).toBeTruthy();
  });
});
