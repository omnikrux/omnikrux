import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import EmailApp from "./EmailApp";
import type { CalendarSaid } from "./api";
import { account, conversation, installFakeEmailApi, message } from "./test/fakeEmailApi";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString();

function show(onOpenSettings = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><EmailApp onOpenSettings={onOpenSettings} /></QueryClientProvider>);
  return onOpenSettings;
}
const ok = { phase: "done" as const, stale: false, problem: null };

describe("EmailApp", () => {
  it("lists the inbox grouped by day and says how fresh each account is", async () => {
    installFakeEmailApi({ accounts: [account({ status: { ...ok, updated_at: ago(40) } })] });
    show();
    expect(await screen.findByText("Subject 1")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Today" })).toBeTruthy();
    expect(screen.getByText(/Updated 4\d s ago/)).toBeTruthy();
    expect(screen.getByText("Select a conversation to read it here.")).toBeTruthy();
  });

  it("says so when the accounts cannot be loaded, instead of loading forever", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify({ detail: { code: "hub_unreachable", message: "The hub could not be reached." } }), { status: 502, headers: { "content-type": "application/json" } })));
    show();
    expect((await screen.findByRole("alert")).textContent).toBe("The hub could not be reached.");
  });

  it("warns when an account has been silent for 3 minutes, and Try now refreshes it", async () => {
    const fake = installFakeEmailApi({ accounts: [account({ status: { phase: "done", updated_at: ago(181), stale: true, problem: { code: "provider_unreachable", message: "The mail server could not be reached." } } })] });
    show();
    expect(await screen.findByText("No update from ops@northwind.example.com for 3 minutes: The mail server could not be reached.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Try now" }));
    await waitFor(() => expect(fake.calls.some((c) => c.method === "POST" && c.path === "/accounts/acc_1/refresh")).toBe(true));
  });

  it("an expired account sends the user to Settings", async () => {
    installFakeEmailApi({ accounts: [account({ provider: "google", state: "sign_in_expired", status: { phase: "done", updated_at: ago(600), stale: false, problem: null } })] });
    const settings = show();
    expect(await screen.findByText("Sign-in expired for ops@northwind.example.com")).toBeTruthy();
    expect(screen.getByText(/Mail from this Google account is paused\. Last sync: \d\d:\d\d\./)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Sign in again in Settings" }));
    expect(settings).toHaveBeenCalledWith("mail-accounts");
    expect(screen.getByText("Expired")).toBeTruthy();
  });

  it("while accounts sync it says which are done, syncing or waiting", async () => {
    installFakeEmailApi({
      conversations: [],
      accounts: [account({ status: { ...ok, phase: "syncing", updated_at: null } }), account({ id: "acc_2", address: "b@x.test", status: { ...ok, phase: "waiting", updated_at: null } })],
    });
    show();
    expect(await screen.findByText("Fetching mail from 2 accounts")).toBeTruthy();
    expect(screen.getByText(/ops@northwind.example.com: syncing/)).toBeTruthy();
    expect(screen.getByText(/b@x.test: waiting/)).toBeTruthy();
  });

  it("a busy or refusing server is said with the last sync, and never holds the list as fetching", async () => {
    installFakeEmailApi({
      conversations: [],
      accounts: [
        account({ status: { phase: "syncing", updated_at: ago(300), stale: false, problem: { code: "provider_throttled", message: "Yahoo is limiting connections. Retrying in 30 s." } } }),
        account({ id: "acc_2", address: "b@x.test", status: { phase: "done", updated_at: null, stale: false, problem: { code: "auth_failed", message: "The mail server did not accept the sign-in. Sign in again in Settings." } } }),
      ],
    });
    const settings = show();
    expect(await screen.findByText(/Yahoo is limiting connections\. Retrying in 30 s\. Last sync: \d\d:\d\d\./)).toBeTruthy();
    expect(screen.getByText(/did not accept the sign-in\. Sign in again in Settings\. Last sync: never\./)).toBeTruthy();
    expect(screen.queryByText(/Fetching mail/)).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Sign in again in Settings" }));
    expect(settings).toHaveBeenCalledWith("mail-accounts");
  });

  it("no accounts says so", async () => {
    installFakeEmailApi({ accounts: [], conversations: [] });
    show();
    expect(await screen.findByText("No mail accounts yet")).toBeTruthy();
    expect(screen.getByText("Connect an account in Settings to read your mail here.")).toBeTruthy();
  });

  it("an empty Snoozed folder explains itself", async () => {
    installFakeEmailApi({ conversations: [] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Snoozed" }));
    expect(await screen.findByText("Nothing is snoozed")).toBeTruthy();
    expect(screen.getByText("Snooze a conversation and it waits here until it comes back to the top of your inbox.")).toBeTruthy();
  });

  it("search shows chips and the match count", async () => {
    installFakeEmailApi();
    show();
    await screen.findByText("Subject 1");
    fireEvent.change(screen.getByLabelText("Search mail"), { target: { value: "from:sender has:attachment" } });
    fireEvent.submit(screen.getByRole("search"));
    expect(await screen.findByText("2 conversations match")).toBeTruthy();
    expect(screen.getByText("from: sender")).toBeTruthy();
    expect(screen.getByText("has: attachment")).toBeTruthy();
    expect(screen.getByText("Account: all")).toBeTruthy();
  });

  it("opening an unread conversation marks it read with a POST, never with the GET that shows it", async () => {
    const fake = installFakeEmailApi();
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    await screen.findByText("Hello there");
    await waitFor(() => expect(fake.calls.some((c) => c.path === "/threads-read")).toBe(true));
    const read = fake.calls.filter((c) => c.path === "/threads-read");
    expect(read).toEqual([{ method: "POST", path: "/threads-read", body: { account_id: "acc_1", thread_id: "t1" } }]);
    expect(fake.calls.filter((c) => c.path.startsWith("/threads/")).every((c) => c.method === "GET" && !c.path.includes("mark_read"))).toBe(true);
  });

  it("a message Email can't read safely says so in its place, and the rest of the thread still shows", async () => {
    installFakeEmailApi({ messages: [message("m1"), message("m2", { text: null, error: "Email can't show this message: it has too many parts or is nested too deeply." })] });
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    expect(await screen.findByText("Hello there")).toBeTruthy();
    expect(screen.getByRole("alert").textContent).toContain("too many parts");
  });

  it("the invite card answers and shows the answer, with no mention of a calendar when Calendar is not installed", async () => {
    const fake = installFakeEmailApi({
      messages: [message("m1", { invite: { uid: "u", title: "Weekly review", start: "2026-12-10T09:00:00Z", end: "2026-12-10T09:30:00Z", tz: "UTC", location: "Room 4", organizer_name: "Dana", organizer_addr: "d@x.test", guests: 3, answer: null, cancelled: false } })],
    });
    const { container } = { container: document.body };
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    const card = await screen.findByLabelText("Invitation");
    expect(within(card).getByText("Where")).toBeTruthy();
    fireEvent.click(within(card).getByRole("button", { name: "Accept" }));
    expect(await within(card).findByText(/You: Accepted/)).toBeTruthy();
    expect(fake.calls.find((c) => c.path.startsWith("/invites/"))!.body).toEqual({ answer: "accept" });
    expect(card.textContent).not.toMatch(/calendar/i);
    expect(container.textContent).not.toMatch(/Calendar/);
    expect(within(card).getByRole("button", { name: "Change answer" })).toBeTruthy();
  });

  const invite = (over = {}) => ({ uid: "u", title: "Weekly review", start: "2026-12-10T09:00:00Z", end: "2026-12-10T09:30:00Z", tz: "UTC", location: "", organizer_name: "Dana", organizer_addr: "d@x.test", guests: 0, answer: null, cancelled: false, ...over });
  const accepted = async (calendar: CalendarSaid | null) => {
    installFakeEmailApi({ messages: [message("m1", { invite: invite() })], calendar });
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    const card = await screen.findByLabelText("Invitation");
    fireEvent.click(within(card).getByRole("button", { name: "Accept" }));
    await within(card).findByText(/You: Accepted/);
    return card;
  };

  it("the invite card says what Calendar did, in the words of each outcome", async () => {
    expect((await accepted({ state: "added", name: "Work" })).textContent).toContain("Added to Calendar: Work");
    cleanup();
    const choose = await accepted({ state: "choose", name: null });
    expect(choose.textContent).toContain("Choose a calendar for email invites in Calendar's settings to add it there.");
    expect(within(choose).getByRole("link").getAttribute("href")).toBe("#/settings/calendar");
    cleanup();
    expect((await accepted({ state: "down", name: null })).textContent).toContain("Calendar did not answer, so the event was not added.");
  });

  it("a cancellation offers Remove from Calendar only when Calendar is installed, and never on its own", async () => {
    const fake = installFakeEmailApi({ messages: [message("m1", { invite: invite({ cancelled: true, calendar: true }) })] });
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    const card = await screen.findByLabelText("Invitation");
    expect(card.textContent).toContain("This meeting was cancelled.");
    expect(fake.calls.some((c) => c.path === "/invites-remove")).toBe(false);
    fireEvent.click(within(card).getByRole("button", { name: "Remove from Calendar" }));
    expect(await within(card).findByText(/Removed from Calendar/)).toBeTruthy();
    expect(fake.calls.find((c) => c.path === "/invites-remove")!.body).toEqual({ uid: "u" });
    cleanup();
    installFakeEmailApi({ messages: [message("m1", { invite: invite({ cancelled: true, calendar: false }) })] });
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    expect((await screen.findByLabelText("Invitation")).textContent).not.toMatch(/Calendar/);
  });

  it("Delete moves to Trash and says so; a refusal shows the server's words and keeps the row", async () => {
    const fake = installFakeEmailApi();
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    await screen.findByLabelText("Conversation");
    fake.failNext = { status: 503, code: "audit_unavailable", message: "Not done: the audit record could not be written." };
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Not done: the audit record could not be written.")).toBeTruthy();
    expect(screen.getAllByText("Subject 1").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Moved to Trash")).toBeTruthy();
    expect(fake.calls.filter((c) => c.path === "/messages/actions").at(-1)!.body).toMatchObject({ action: "trash", message_ids: ["m1"] });
  });

  it("Flag shows at once, before the server answers, and a refusal undoes it with a notice", async () => {
    const fake = installFakeEmailApi();
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    const pane = within(await screen.findByLabelText("Conversation"));
    let answer = () => {};
    fake.hold = new Promise((r) => { answer = r; });
    fake.failNext = { status: 503, code: "provider_unreachable", message: "The mail server did not answer." };
    fireEvent.click(pane.getByRole("button", { name: "Flag" }));
    expect(pane.getByRole("button", { name: "Flag" }).getAttribute("aria-pressed")).toBe("true");
    expect(within(screen.getByRole("list", { name: "Conversations" })).getByText("Flagged")).toBeTruthy();
    answer();
    expect(await screen.findByText("The mail server did not answer.")).toBeTruthy();
    await waitFor(() => expect(pane.getByRole("button", { name: "Flag" }).getAttribute("aria-pressed")).toBe("false"));
    expect(within(screen.getByRole("list", { name: "Conversations" })).queryByText("Flagged")).toBeNull();
  });

  it("a message in Gmail's Trash has no Delete", async () => {
    installFakeEmailApi({ accounts: [account({ provider: "google", folders: [{ folder_id: "TRASH", name: "Trash", role: "trash", parent: null, unread: 0 }, { folder_id: "INBOX", name: "Inbox", role: "inbox", parent: null, unread: 0 }] })] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Trash" }));
    fireEvent.click(await screen.findByText("Subject 1"));
    await screen.findByLabelText("Conversation");
    expect(screen.queryByRole("button", { name: "Delete" })).toBeNull();
  });

  it("the Sent folder lists who each mail went to, before any conversation is open", async () => {
    installFakeEmailApi({
      accounts: [account({ folders: [{ folder_id: "f-inbox", name: "Inbox", role: "inbox", parent: null, unread: 0 }, { folder_id: "f-sent", name: "Sent", role: "sent", parent: null, unread: 0 }] })],
      conversations: [conversation(1, { to_name: "Lee" })],
    });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Sent" }));
    expect(await screen.findByText("To Lee")).toBeTruthy();
  });

  it("the Scheduled view shows a missed send with Send now and Discard", async () => {
    installFakeEmailApi({ jobs: [{ id: 7, account_id: "acc_1", draft_id: "d1", due_at: "2026-12-10T09:00:00Z", tz: "UTC", state: "missed", subject: "Quarterly numbers" }] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Scheduled" }));
    expect(await screen.findByText("Not sent: it was due at Thu 10 Dec 09:00")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Send now" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Discard" })).toBeTruthy();
  });

  it("/ focuses the search box", async () => {
    installFakeEmailApi();
    show();
    await screen.findByText("Subject 1");
    fireEvent.keyDown(document.body, { key: "/" });
    expect(document.activeElement).toBe(screen.getByLabelText("Search mail"));
  });

  it("an account without mail.send is read only: badge, Reply and invite answers disabled", async () => {
    installFakeEmailApi({ accounts: [account({ provider: "google", missing: ["mail.send"] })], messages: [message("m1", { invite: invite() })] });
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    const card = await screen.findByLabelText("Invitation");
    expect(within(card).getByRole("button", { name: "Accept" }).hasAttribute("disabled")).toBe(true);
    expect(screen.getByRole("button", { name: "Reply" }).hasAttribute("disabled")).toBe(true);
    expect(screen.getAllByText("Read only").length).toBeGreaterThan(0);
  });

  it("Archive hides the row at once and Undo keeps it, sending nothing", async () => {
    const fake = installFakeEmailApi();
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    fireEvent.click(await within(screen.getByLabelText("Reading pane")).findByRole("button", { name: "Archive" }));
    await waitFor(() => expect(screen.queryByText("Subject 1")).toBeNull());
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findByText("Subject 1")).toBeTruthy();
    expect(fake.calls.some((c) => c.path === "/messages/actions")).toBe(false);
  });

  it("closes the Folders drawer with Escape and with the scrim, and focus returns to Folders", async () => {
    installFakeEmailApi({ accounts: [account({ status: { ...ok, updated_at: ago(40) } })] });
    show();
    await screen.findByText("Subject 1");
    const button = screen.getByRole("button", { name: "Folders" });
    fireEvent.click(button);
    expect(button.getAttribute("aria-expanded")).toBe("true");
    fireEvent.keyDown(document, { key: "Escape" });
    expect(button.getAttribute("aria-expanded")).toBe("false");
    expect(document.activeElement).toBe(button);
    fireEvent.click(button);
    fireEvent.click(screen.getByRole("button", { name: "Close folders" }));
    expect(button.getAttribute("aria-expanded")).toBe("false");
  });
});
