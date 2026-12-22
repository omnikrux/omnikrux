import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { CalendarOut, EventOut } from "./api/types";
import EventPanel from "./events/EventPanel";

const cal = (over: Partial<CalendarOut> = {}): CalendarOut => ({
  key: "acc_g/ops", account_id: "acc_g", name: "Ops", provider: "google", address: "ana@example.com", colour: null,
  writable: true, state: "ok", message: null, updated_at: null, invites: true, ...over,
});
const invitation: EventOut = {
  key: "acc_g/ops/inv1", calendar: "acc_g/ops", id: "inv1", series_id: null, title: "Incident review",
  start: "2026-12-09T15:00:00Z", end: "2026-12-09T16:00:00Z", all_day: false, description: null, invited: true, my_answer: "none",
  guests: [
    { address: "mara@example.com", name: "Mara", answer: "accepted", organizer: true, me: false },
    { address: "ana@example.com", name: null, answer: null, organizer: false, me: true },
  ],
};

let calls: { url: string; body: any }[];
function show(event: EventOut | null, calendar = cal(), refuse = false) {
  calls = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : undefined;
    calls.push({ url, body });
    const reply = (value: unknown, status = 200) => ({ ok: status < 300, status, json: async () => value, text: async () => JSON.stringify(value) }) as Response;
    if (url === "/api/calendar/guests/suggest") return reply({ guests: [{ address: "ioana@example.com", events: 6 }] });
    if (url === "/api/calendar/events/answer") return refuse ? reply({ detail: { code: "rejected", message: "The calendar refused the answer." } }, 400) : reply({ ...invitation, my_answer: body.answer });
    if (url.startsWith("/api/calendar/events")) return reply({ ...invitation, invited: false });
    return reply(url.startsWith("/api/calendar/notes") ? { text: "", updated_at: null } : null);
  }));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <EventPanel calendars={[calendar]} event={event} day="2026-12-09" zone="UTC" channels={undefined} onOpenChannels={vi.fn()} onOpenSettings={vi.fn()} onClose={vi.fn()} onChanged={vi.fn()} />
    </QueryClientProvider>,
  );
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("guests", () => {
  it("adds guests as chips, says why an address is wrong and sends them with the new event", async () => {
    const user = userEvent.setup();
    show(null);
    await user.type(screen.getByLabelText("Title"), "Release planning");
    const field = screen.getByRole("combobox", { name: "Add a guest by email" });
    await user.type(field, "nobody{Enter}");
    expect(screen.getByRole("alert").textContent).toBe('"nobody" is not an email address.');
    await user.clear(field);
    await user.type(field, "dev@example.com,");
    await user.type(field, "io");
    await user.click(await screen.findByRole("option", { name: /ioana@example.com/ }));
    await user.type(field, "x@example.com{Enter}{Backspace}");
    expect(screen.getByText("2 guests will get an invite.")).toBeTruthy();
    await user.click(screen.getByRole("button", { name: "Create event" }));
    await waitFor(() => expect(calls.find(c => c.url === "/api/calendar/events")?.body.event.guests).toEqual(["dev@example.com", "ioana@example.com"]));
  });

  it("turns the field off with the reason where the server sends no invites", () => {
    show(null, cal({ invites: false }));
    expect(screen.getByText("This calendar's server does not send invites, so guests cannot be added here")).toBeTruthy();
    expect((screen.getByLabelText("Guests") as HTMLInputElement).disabled).toBe(true);
  });

  it("lets a guest answer and change the answer, and nothing else", async () => {
    const user = userEvent.setup();
    show(invitation);
    expect(screen.queryByLabelText("Title")).toBeNull();
    expect(screen.getByRole("heading", { name: invitation.title })).toBeTruthy();
    expect(screen.queryByRole("combobox", { name: "Add a guest by email" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Save changes" })).toBeNull();
    expect(within(screen.getByRole("region", { name: "Guest list" })).getByText("Organizer")).toBeTruthy();
    const group = screen.getByRole("group", { name: "Your answer" });
    await user.click(within(group).getByRole("button", { name: "Decline" }));
    await screen.findByText("Your answer: Declined, sent to Mara");
    await user.click(within(group).getByRole("button", { name: "Accept" }));
    await screen.findByText("Your answer: Accepted, sent to Mara");
    expect(calls.filter(c => c.url === "/api/calendar/events/answer").map(c => c.body.answer)).toEqual(["declined", "accepted"]);
    expect(within(group).getByRole("button", { name: "Accept" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("keeps the old answer and says why when the answer is refused", async () => {
    const user = userEvent.setup();
    show({ ...invitation, my_answer: "maybe" }, cal(), true);
    await user.click(screen.getByRole("button", { name: "Accept" }));
    expect((await screen.findByRole("alert")).textContent).toContain("refused the answer");
    expect(screen.getByRole("button", { name: "Maybe" }).getAttribute("aria-pressed")).toBe("true");
  });

  it("does not offer to split a series that has guests", async () => {
    const user = userEvent.setup();
    show({ ...invitation, invited: false, series_id: "s1" });
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    const ask = screen.getByRole("alertdialog", { name: "Which events?" });
    expect(within(ask).queryByRole("button", { name: "This and following" })).toBeNull();
    expect(screen.getByText("1 guest will get the update.")).toBeTruthy();
  });
});
