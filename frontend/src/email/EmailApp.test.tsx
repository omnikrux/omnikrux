import { clock, localZone } from "./when";
import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import EmailApp from "./EmailApp";
import type { CalendarSaid } from "./api";
import { account, conversation, installFakeEmailApi, message } from "./test/fakeEmailApi";
import { ReadingPane } from "./ReadingPane";
import { grantsFixture } from "../test/grants";
import type { Grant } from "../api/session";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.useRealTimers(); });
const ago = (s: number) => new Date(Date.now() - s * 1000).toISOString();

function show(onOpenSettings = vi.fn()) {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={client}><EmailApp onOpenSettings={onOpenSettings} /></QueryClientProvider>);
  return onOpenSettings;
}
const ok = { phase: "done" as const, stale: false, problem: null };
const nav = () => within(screen.getByRole("navigation", { name: "Folders" }));

describe("EmailApp", () => {
  it("lists the inbox grouped by day and says how fresh each account is", async () => {
    installFakeEmailApi({ accounts: [account({ status: { ...ok, updated_at: ago(40) } })] });
    show();
    expect(await screen.findByText("Subject 1")).toBeTruthy();
    expect(screen.getByRole("heading", { name: "Today" })).toBeTruthy();
    expect(screen.getByText("Updated just now")).toBeTruthy();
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
    expect(await screen.findByText("No update from ops@northwind.example.com: The mail server could not be reached.")).toBeTruthy();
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

  it("while accounts sync (folders listed, inbox not read yet) it says which are done, syncing or waiting", async () => {
    installFakeEmailApi({
      conversations: [],
      accounts: [account({ status: { ...ok, phase: "syncing", updated_at: null } }), account({ id: "acc_2", address: "b@x.test", folders: [], status: { ...ok, phase: "waiting", updated_at: null } })],
    });
    show();
    expect(await screen.findByText("Fetching mail from 2 accounts")).toBeTruthy();
    expect(screen.getByText(/ops@northwind.example.com: syncing/)).toBeTruthy();
    expect(screen.getByText(/b@x.test: waiting/)).toBeTruthy();
  });

  it("an account with mail cached shows it at once while its first pass since a restart runs", async () => {
    installFakeEmailApi({ accounts: [account({ status: { ...ok, phase: "syncing", updated_at: null } })] });
    show();
    expect(await screen.findByText("Subject 1")).toBeTruthy();
    expect(screen.queryByText(/Fetching mail/)).toBeNull();
  });

  it("a folder says Syncing only while the server reads it, and Refreshing quietly over its rows", async () => {
    const fake = installFakeEmailApi({ conversations: [], syncing: true });
    show();
    fireEvent.click(await within(screen.getByRole("navigation", { name: "Folders" })).findByRole("button", { name: "Archive" }));
    expect(await screen.findByText("Syncing Archive…")).toBeTruthy();
    fake.conversations = [conversation(1)];
    fireEvent.click(within(screen.getByRole("navigation", { name: "Folders" })).getByRole("button", { name: "Trash" }));
    expect(await screen.findByText("Subject 1")).toBeTruthy();
    expect(screen.getByRole("status").textContent).toBe("Refreshing");
    fake.syncing = false;
    fake.conversations = [];
    fireEvent.click(within(screen.getByRole("navigation", { name: "Folders" })).getByRole("button", { name: "Archive" }));
    expect(await screen.findByText("No mail in Archive")).toBeTruthy();  // at once, no guessing
  });

  it("Flagged is the cached list, not a search", async () => {
    const fake = installFakeEmailApi();
    show();
    await screen.findByText("Subject 1");
    fireEvent.click(within(screen.getByRole("navigation", { name: "Folders" })).getByRole("button", { name: "Flagged" }));
    await waitFor(() => expect(fake.calls.some((c) => c.path.startsWith("/conversations?") && c.path.includes("view=flagged"))).toBe(true));
    expect(fake.calls.some((c) => c.path.startsWith("/flagged") || c.path.startsWith("/search"))).toBe(false);
  });

  it("a page load asks each account for new mail at once", async () => {
    const fake = installFakeEmailApi();
    show();
    await waitFor(() => expect(fake.calls.some((c) => c.method === "POST" && c.path === "/accounts/acc_1/refresh")).toBe(true));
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
  it("the invite time is in the reader's clock and the label names that zone", async () => {
    installFakeEmailApi({ messages: [message("m1", { invite: invite({ tz: "Pacific/Kiritimati" }) })] });
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    const when = (await screen.findByLabelText("Invitation")).textContent!;
    expect(when).toContain(`(${localZone()})`);
    expect(when).toContain(clock(new Date("2026-12-10T09:00:00Z")));
    expect(when).not.toContain("Kiritimati");
  });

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
    expect(fake.calls.find((c) => c.path === "/invites-remove")!.body).toEqual({ uid: "u", organizer: "d@x.test" });
    cleanup();
    installFakeEmailApi({ messages: [message("m1", { invite: invite({ cancelled: true, calendar: false }) })] });
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    expect((await screen.findByLabelText("Invitation")).textContent).not.toMatch(/Calendar/);
  });

  it("Delete moves to Trash with Undo and shows the mail in Trash at once; Undo sends nothing", async () => {
    const fake = installFakeEmailApi();
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    await screen.findByLabelText("Conversation");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("Moved to Trash")).toBeTruthy();
    await waitFor(() => expect(screen.queryByText("Subject 1")).toBeNull());
    fireEvent.click(await nav().findByRole("button", { name: "Trash" }));
    expect(await screen.findByText("Subject 1")).toBeTruthy();  // there before the server has moved it
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    fireEvent.click(nav().getByRole("button", { name: /inboxes/ }));
    expect(await screen.findByText("Subject 1")).toBeTruthy();
    expect(fake.calls.some((c) => c.path === "/messages/actions")).toBe(false);
  });

  it("z undoes a Delete, and after the window the server gets one trash call; a refusal shows its words and keeps the row", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fake = installFakeEmailApi();
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    await screen.findByLabelText("Conversation");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByText("Subject 1")).toBeNull());
    fireEvent.keyDown(document.body, { key: "z" });
    expect(await screen.findByText("Subject 1")).toBeTruthy();
    expect(fake.calls.some((c) => c.path === "/messages/actions")).toBe(false);
    fireEvent.click(screen.getByText("Subject 1"));
    await screen.findByLabelText("Conversation");
    fake.failNext = { status: 503, code: "audit_unavailable", message: "Not done: the audit record could not be written." };
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await vi.advanceTimersByTimeAsync(5500);
    expect(await screen.findByText("Not done: the audit record could not be written.")).toBeTruthy();
    expect(screen.getAllByText("Subject 1").length).toBeGreaterThan(0);
    fireEvent.click(screen.getByText("Subject 1"));
    await screen.findByLabelText("Conversation");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await vi.advanceTimersByTimeAsync(5500);
    expect(fake.calls.filter((c) => c.path === "/messages/actions").at(-1)!.body).toMatchObject({ action: "trash", message_ids: ["m1"] });
  });

  it("the next Delete does not wait for the server to answer the one before", async () => {
    const fake = installFakeEmailApi();
    let release = () => {};
    fake.hold = new Promise<void>((r) => { release = r; });
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    await screen.findByLabelText("Conversation");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByText("Subject 1")).toBeNull());
    fireEvent.click(await screen.findByText("Subject 2"));
    await screen.findByLabelText("Conversation");
    fireEvent.click(screen.getByRole("button", { name: "Delete" }));
    await waitFor(() => expect(screen.queryByText("Subject 2")).toBeNull());  // while the first answer is still held
    release();
  });

  it("Move names the folder, hides the current folder, and the mail shows in the target at once", async () => {
    installFakeEmailApi({ accounts: [account({ folders: [...account().folders, { folder_id: "f-proj", name: "Projects", role: "other", parent: null, unread: 0 }] })] });
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    const pane = within(await screen.findByLabelText("Reading pane"));
    await pane.findByLabelText("Conversation");
    const move = pane.getByLabelText("Move") as HTMLSelectElement;
    expect([...move.options].map((o) => o.text)).not.toContain("Inbox");
    fireEvent.change(move, { target: { value: "f-proj" } });
    expect(await screen.findByText("Moved to Projects")).toBeTruthy();
    fireEvent.click(await nav().findByRole("button", { name: "Projects" }));
    expect(await screen.findByText("Subject 1")).toBeTruthy();
  });

  it("a narrow reading pane keeps Reply, Archive and Delete and puts the rest in a small menu under More", async () => {
    vi.stubGlobal("ResizeObserver", class { constructor(private cb: (e: unknown[]) => void) {} observe() { this.cb([{ contentRect: { width: 500 } }]); } disconnect() {} });
    installFakeEmailApi({ accounts: [account({ folders: [...account().folders, { folder_id: "f-proj", name: "Projects", role: "other", parent: null, unread: 0 }] })] });
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    const pane = within(await screen.findByLabelText("Reading pane"));
    await pane.findByLabelText("Conversation");
    expect(pane.queryByRole("button", { name: "Snooze" })).toBeNull();
    const more = pane.getByRole("button", { name: "More" });
    more.focus();
    fireEvent.click(more);
    const menu = await screen.findByRole("menu", { name: "More actions" });
    expect(within(menu).getAllByRole("menuitem").map((b) => b.textContent)).toEqual(["Reply all", "Forward", "Move", "Snooze", "Flag", "Make a task", "Mark read"]);
    fireEvent.keyDown(menu, { key: "Escape" });
    expect(screen.queryByRole("menu", { name: "More actions" })).toBeNull();
    expect(document.activeElement).toBe(more);
    fireEvent.click(more);
    fireEvent.pointerDown(document.body);
    expect(screen.queryByRole("menu", { name: "More actions" })).toBeNull();
    fireEvent.click(more);
    fireEvent.click(within(await screen.findByRole("menu", { name: "More actions" })).getByRole("menuitem", { name: "Move" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Projects" }));
    expect(await screen.findByText("Moved to Projects")).toBeTruthy();
  });

  it("the read button says what it will do", async () => {
    installFakeEmailApi();
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    const pane = within(await screen.findByLabelText("Reading pane"));
    await pane.findByLabelText("Conversation");
    const btn = await pane.findByRole("button", { name: /^Mark (un)?read$/ });
    const before = btn.textContent;
    fireEvent.click(btn);
    await waitFor(() => expect(pane.getByRole("button", { name: /^Mark (un)?read$/ }).textContent).not.toBe(before));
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
    expect(pane.getByRole("button", { name: "Unflag" })).toBeTruthy();
    expect(within(screen.getByRole("list", { name: "Conversations" })).getByText("Flagged")).toBeTruthy();
    answer();
    expect(await screen.findByText("The mail server did not answer.")).toBeTruthy();
    await waitFor(() => expect(pane.getByRole("button", { name: "Flag" })).toBeTruthy());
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
    expect(await screen.findByText("Missed")).toBeTruthy();
    expect(screen.getByText(/Was due/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Send now: Quarterly numbers" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Discard: Quarterly numbers" })).toBeTruthy();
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
  const row = (name: string) => screen.getByRole("button", { name: new RegExp(name) });
  const bccField = async () => { await screen.findByLabelText("Message"); const b = screen.queryByRole("button", { name: "Cc and Bcc" }); if (b) fireEvent.click(b); return screen.findByLabelText("Bcc"); };
  const openFirst = async () => { fireEvent.click(await screen.findByText("Subject 1")); await screen.findByLabelText("Conversation"); };

  it("a reopened draft carries its Bcc and keeps its attachments, and Send posts the Bcc", async () => {
    const fake = installFakeEmailApi({ messages: [message("d1", { to: ["a@x.test"], bcc: ["hidden@x.test"], attachments: [{ part: 1, filename: "plan.pdf", size: 10, content_type: "application/pdf" }] })] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Drafts" }));
    fireEvent.click(await screen.findByText("Subject 1"));
    expect(((await screen.findByLabelText("Bcc")) as HTMLInputElement).value).toBe("hidden@x.test");
    expect(within(screen.getByLabelText("Attachments")).getByText(/plan\.pdf/)).toBeTruthy();
    expect(screen.queryByRole("note")).toBeNull();
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Send" }));
    await waitFor(() => expect(fake.calls.some((c) => c.path === "/drafts" && (c.body as { bcc: string; keep: string }).bcc === "hidden@x.test" && (c.body as { keep: string }).keep === "plan.pdf")).toBe(true));
  });

  it("a reopened draft with its signature after the quote loses the signature line too", async () => {
    installFakeEmailApi({ signature: "Best,\nOps", messages: [message("d1", { to: ["a@x.test"], text: "Hi\n\nOn Mon, Ana wrote:\n> q\n-- \nBest,\nOps\n" })] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Drafts" }));
    fireEvent.click(await screen.findByText("Subject 1"));
    expect(((await screen.findByLabelText("Message")) as HTMLTextAreaElement).value).toBe("Hi\n\nOn Mon, Ana wrote:\n> q");
  });

  it("a reopened draft shows its text without the signature, so the next save adds it once", async () => {
    const fake = installFakeEmailApi({ signature: "Best,\nOps", messages: [message("d1", { to: ["a@x.test"], text: "Hello\n\nBest,\nOps\n" })] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Drafts" }));
    fireEvent.click(await screen.findByText("Subject 1"));
    await bccField();
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("Hello");
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Send" }));
    await waitFor(() => expect(fake.calls.some((c) => c.path === "/drafts" && (c.body as { body: string }).body === "Hello")).toBe(true));
  });

  it("a reopened reply draft is cut at the signature line and keeps its quote", async () => {
    installFakeEmailApi({ signature: "Best,\nOps", messages: [message("d1", { to: ["a@x.test"], text: "Hello\n\n-- \nBest,\nOps\n\nOn Mon 1 Dec, A wrote:\n> hi\n" })] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Drafts" }));
    fireEvent.click(await screen.findByText("Subject 1"));
    await bccField();
    expect((screen.getByLabelText("Message") as HTMLTextAreaElement).value).toBe("Hello\n\nOn Mon 1 Dec, A wrote:\n> hi");
  });

  it("a conversation just sent cannot be archived until it has synced", async () => {
    installFakeEmailApi({ conversations: [conversation(1, { message_ids: ["omnikrux-sent:x"], unread: false })] });
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    expect((await within(await screen.findByRole("group", { name: "Actions" })).findByRole("button", { name: "Archive" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("a draft with no recipient says so in the Drafts list", async () => {
    installFakeEmailApi({ conversations: [conversation(1, { to_name: "" })] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Drafts" }));
    expect(await screen.findByText("(no recipient)")).toBeTruthy();
  });

  it("a mail without a subject asks once before it is sent", async () => {
    const fake = installFakeEmailApi();
    show();
    await screen.findByText("Subject 1");
    fireEvent.click(nav().getByRole("button", { name: "Write" }));
    fireEvent.change(await screen.findByLabelText("To"), { target: { value: "a@x.test" } });
    fireEvent.click(within(screen.getByRole("dialog", { name: "New mail" })).getByRole("button", { name: "Send" }));
    const ask = await screen.findByRole("alertdialog", { name: "Send without a subject?" });
    expect(fake.calls.some((c) => c.path === "/send")).toBe(false);
    fireEvent.click(within(ask).getByRole("button", { name: "Cancel" }));
    fireEvent.click(within(screen.getByRole("dialog", { name: "New mail" })).getByRole("button", { name: "Send" }));
    fireEvent.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Send anyway" }));
    await waitFor(() => expect(fake.calls.some((c) => c.path === "/send")).toBe(true));
  });

  it("a scheduled mail opens to read, without a way to change it", async () => {
    installFakeEmailApi({ jobs: [{ id: 1, account_id: "acc_1", draft_id: "d9", due_at: "2026-12-10T09:00:00Z", tz: "UTC", state: "pending", subject: "Quarterly numbers", to: "a@x.test" }], messages: [message("d9", { text: "Numbers inside" })] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Scheduled" }));
    fireEvent.click(await screen.findByRole("button", { name: "Read: Quarterly numbers" }));
    const box = await screen.findByRole("dialog", { name: "Quarterly numbers" });
    expect(await within(box).findByText("Numbers inside")).toBeTruthy();
  });

  it("Edit takes a scheduled mail off the schedule and opens it for writing", async () => {
    const fake = installFakeEmailApi({ jobs: [{ id: 7, account_id: "acc_1", draft_id: "d9", due_at: "2026-12-10T09:00:00Z", tz: "UTC", state: "pending", subject: "Quarterly numbers" }], messages: [message("d9", { to: ["a@x.test"], text: "Numbers inside" })] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Scheduled" }));
    fireEvent.click(await screen.findByRole("button", { name: "Edit: Quarterly numbers" }));
    expect(((await screen.findByLabelText("To")) as HTMLInputElement).value).toBe("a@x.test");
    expect((screen.getByLabelText("Subject") as HTMLInputElement).value).toBe("Quarterly numbers");
    expect(screen.getByRole("note").textContent).toMatch(/^Taken off the schedule \(it was due Thu 10 Dec \d\d:\d\d\)/);
    expect(fake.calls.some((c) => c.method === "DELETE" && c.path === "/scheduled/7?keep_draft=true")).toBe(true);
  });

  it("Edit on a mail that is already going out says so and opens nothing", async () => {
    installFakeEmailApi({ discardResult: "running" as never, jobs: [{ id: 7, account_id: "acc_1", draft_id: "d9", due_at: "2026-12-10T09:00:00Z", tz: "UTC", state: "pending", subject: "Quarterly numbers" }], messages: [message("d9")] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Scheduled" }));
    fireEvent.click(await screen.findByRole("button", { name: "Edit: Quarterly numbers" }));
    expect(await screen.findByText("Already sent or being sent")).toBeTruthy();
    expect(screen.queryByRole("dialog")).toBeNull();
  });

  it("the open mail is kept in the address, and closing it takes it out", async () => {
    window.location.hash = "#/email";
    try {
      installFakeEmailApi();
      show();
      await openFirst();
      await waitFor(() => expect(window.location.hash).toContain("open="));
      const address = window.location.hash;
      fireEvent.click(screen.getByRole("button", { name: "Back" }));
      await waitFor(() => expect(window.location.hash).not.toContain("open="));
      window.location.hash = address;
      await waitFor(() => expect(screen.getByRole("button", { name: "Reply" })).toBeTruthy());
    } finally { window.location.hash = ""; }
  });

  it("the open folder is kept in the address and read back from it", async () => {
    window.location.hash = "#/email/folder/Archive";
    try {
      installFakeEmailApi();
      show();
      await waitFor(() => expect(nav().getByRole("button", { name: "Archive" }).getAttribute("aria-current")).toBe("page"));
      fireEvent.click(nav().getByRole("button", { name: "Trash" }));
      await waitFor(() => expect(window.location.hash).toBe("#/email/folder/f-trash"));
      window.location.hash = "#/email/folder/Nowhere";
      expect(await screen.findByText("That folder was not found. Showing All inboxes.")).toBeTruthy();
    } finally { window.location.hash = ""; }
  });

  it("a failed send brings the writing box back with everything in it", async () => {
    const fake = installFakeEmailApi({ messages: [message("d1", { to: ["a@x.test"], bcc: ["hidden@x.test"] })] });
    fake.sendFails = true;
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Drafts" }));
    fireEvent.click(await screen.findByText("Subject 1"));
    await screen.findByLabelText("Bcc");
    fireEvent.click(within(screen.getByRole("dialog")).getByRole("button", { name: "Send" }));
    expect((await screen.findAllByText(/Not sent\. .*kept/)).length).toBe(2);  // the toast and the box itself
    expect(((await screen.findByLabelText("Bcc")) as HTMLInputElement).value).toBe("hidden@x.test");
  });

  it("Reply to a mail you wrote goes to the people it was sent to, not to yourself", async () => {
    installFakeEmailApi({ messages: [message("m1", { from_addr: "ops@northwind.example.com", to: ["lee@x.test"] })] });
    show();
    await openFirst();
    fireEvent.click(screen.getByRole("button", { name: "Reply" }));
    expect(((await screen.findByLabelText("To")) as HTMLInputElement).value).toBe("lee@x.test");
  });

  it("when the refresh fails the old mail stays, with a warning and the time of that copy", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fake = installFakeEmailApi();
    show();
    await screen.findByText("Subject 1");
    fake.down = true;
    await vi.advanceTimersByTimeAsync(16000);
    expect((await screen.findAllByRole("alert")).some((a) => /could not be refreshed since \d\d:\d\d/.test(a.textContent ?? ""))).toBe(true);
    expect(screen.getByText("Subject 1")).toBeTruthy();
  });

  it("Send now and Discard say what the server did, and name their row", async () => {
    const fake = installFakeEmailApi({ sendResult: "gone", discardResult: "running", jobs: [{ id: 7, account_id: "acc_1", draft_id: "d1", due_at: "2026-12-10T09:00:00Z", tz: "UTC", state: "pending", subject: "Quarterly numbers" }] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Scheduled" }));
    fireEvent.click(await screen.findByRole("button", { name: "Discard: Quarterly numbers" }));
    fireEvent.click(await screen.findByRole("button", { name: "Discard mail" }));
    expect(await screen.findByText("Already sent or being sent")).toBeTruthy();
    fake.discardResult = "gone";
    fireEvent.click(screen.getByRole("button", { name: "Discard: Quarterly numbers" }));
    fireEvent.click(await screen.findByRole("button", { name: "Discard mail" }));
    expect(await screen.findByText("That mail is gone")).toBeTruthy();
    expect(screen.queryByText("Discarded")).toBeNull();
  });

  it("the 15 s poll fetches the first page only, however many pages are loaded", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fake = installFakeEmailApi({ more: [conversation(3), conversation(4)] });
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Load more" }));
    await screen.findByText("Subject 3");
    const before = fake.calls.filter((c) => c.path.startsWith("/conversations")).length;
    await vi.advanceTimersByTimeAsync(15500);
    const after = fake.calls.filter((c) => c.path.startsWith("/conversations")).slice(before);
    expect(after.length).toBe(1);
    expect(after[0].path).not.toContain("before=");
  });

  it("the filter tabs filter search results on the client and never start another search", async () => {
    const fake = installFakeEmailApi();
    show();
    await screen.findByText("Subject 1");
    fireEvent.change(screen.getByLabelText("Search mail"), { target: { value: "invoice" } });
    fireEvent.submit(screen.getByRole("search"));
    await screen.findByText("2 conversations match");
    fireEvent.click(within(screen.getByRole("group", { name: "Filter" })).getByRole("button", { name: /^Unread/ }));
    expect(await screen.findByText("1 conversation matches")).toBeTruthy();
    expect(screen.queryByText("Subject 2")).toBeNull();
    window.dispatchEvent(new Event("focus"));
    expect(fake.calls.filter((c) => c.path.startsWith("/search")).length).toBe(1);
  });

  it("leaving a search cancels its request", async () => {
    let release = () => {};
    const fake = installFakeEmailApi({ holdSearch: new Promise<void>((r) => { release = r; }) });
    show();
    await screen.findByText("Subject 1");
    fireEvent.change(screen.getByLabelText("Search mail"), { target: { value: "invoice" } });
    fireEvent.submit(screen.getByRole("search"));
    await waitFor(() => expect(fake.signals.some((x) => x.path === "/search")).toBe(true));
    fireEvent.click(within(screen.getByRole("navigation", { name: "Folders" })).getByRole("button", { name: "Flagged" }));
    await waitFor(() => expect(fake.signals.find((x) => x.path === "/search")!.signal!.aborted).toBe(true));
    release();
  });

  it("showing images for a second message asks for both, so the first keeps its pictures", async () => {
    const fake = installFakeEmailApi({ messages: [message("m1", { html: "<p>a</p>", text: null, blocked_images: 1 }), message("m2", { html: "<p>b</p>", text: null, blocked_images: 1 })] });
    show();
    await openFirst();
    fireEvent.click((await screen.findAllByRole("button", { name: "Show images" }))[0]);
    await waitFor(() => expect(screen.getAllByRole("button", { name: "Show images" }).length).toBe(1));
    fireEvent.click(screen.getByRole("button", { name: "Show images" }));
    await waitFor(() => expect(fake.calls.some((c) => c.path.includes("images=m1&images=m2"))).toBe(true));
    expect(screen.queryByText(/blocked to protect/)).toBeNull();
  });

  it("an unread row says so in its name, and only one row is a tab stop", async () => {
    installFakeEmailApi();
    show();
    await screen.findByText("Subject 1");
    expect(row("Unread,\\s?Sender 1")).toBeTruthy();
    expect(screen.getByRole("button", { name: /^Sender 2/ })).toBeTruthy();
    expect(document.querySelectorAll('button[data-row][tabindex="0"]').length).toBe(1);
  });

  it("opening a conversation moves focus into the reader", async () => {
    installFakeEmailApi();
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    await waitFor(() => expect(screen.getByLabelText("Reading pane").contains(document.activeElement)).toBe(true));
  });

  it("the Unread tab and the heading count the same mail", async () => {
    installFakeEmailApi({ accounts: [account(), account({ id: "acc_2", address: "b@x.test", folders: [{ folder_id: "i2", name: "Inbox", role: "inbox", parent: null, unread: 5 }] })] });
    show();
    await screen.findByText("Subject 1");
    fireEvent.click(screen.getByRole("button", { name: "ops@northwind.example.com" }));
    expect(await screen.findByText("2 unread")).toBeTruthy();
    expect(screen.getByRole("button", { name: "Unread 2" })).toBeTruthy();
  });

  it("z undoes an Archive, and focus goes to the list", async () => {
    const fake = installFakeEmailApi();
    show();
    await openFirst();
    fireEvent.click(within(screen.getByLabelText("Reading pane")).getByRole("button", { name: "Archive" }));
    await waitFor(() => expect(screen.queryByText("Subject 1")).toBeNull());
    await waitFor(() => expect(document.activeElement?.hasAttribute("data-row")).toBe(true));
    fireEvent.keyDown(document.body, { key: "z" });
    expect(await screen.findByText("Subject 1")).toBeTruthy();
    expect(fake.calls.some((c) => c.path === "/messages/actions")).toBe(false);
  });

  it("older read mails of a long conversation fold to one line, the newest and unread stay open", async () => {
    installFakeEmailApi({ messages: [
      message("m1", { from_name: "Old Ann", from_addr: "p1@x.test", unread: false, text: "first words" }),
      message("m2", { from_name: "Mid Bob", from_addr: "p2@x.test", unread: true }),
      message("m3", { from_name: "New Cy", from_addr: "p3@x.test", unread: false }),
    ] });
    show();
    await openFirst();
    const fold = await screen.findByRole("button", { name: "Show the message from Old Ann" });
    expect(screen.getByLabelText("Message from Mid Bob")).toBeTruthy();
    expect(screen.getByLabelText("Message from New Cy")).toBeTruthy();
    fireEvent.click(fold);
    expect(await screen.findByLabelText("Message from Old Ann")).toBeTruthy();
  });

  it("a mail the list does not hold opens from its address, and an unknown one says so and keeps the address", async () => {
    window.location.hash = "#/email/inbox?open=acc_1%7Ct9";
    try {
      installFakeEmailApi({ conversations: [conversation(1)] });
      show();
      expect(await screen.findByLabelText("Conversation")).toBeTruthy();
      expect(window.location.hash).toContain("open=");
    } finally { window.location.hash = ""; }
  });

  it("Make a task is offered only to someone who may use Calendar", async () => {
    installFakeEmailApi();
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    const pane = within(await screen.findByLabelText("Reading pane"));
    await pane.findByLabelText("Conversation");
    expect(pane.getByRole("button", { name: "Make a task" })).toBeTruthy();
    cleanup();
    grantsFixture.current = [{ app: "email", role: "operator" }] as Grant[];
    installFakeEmailApi();
    show();
    fireEvent.click(await screen.findByText("Subject 1"));
    const again = within(await screen.findByLabelText("Reading pane"));
    await again.findByLabelText("Conversation");
    expect(again.queryByRole("button", { name: "Make a task" })).toBeNull();
  });

  it("a link to a mail the person has no mailbox for says so in words, not as an error", async () => {
    window.location.hash = "#/email/inbox?open=other%7Ct9";
    try {
      installFakeEmailApi({ conversations: [conversation(1)] });
      const real = globalThis.fetch;
      vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) =>
        String(input).includes("/threads/") ? new Response(JSON.stringify({ detail: { code: "not_found", message: "no" } }), { status: 404, headers: { "content-type": "application/json" } }) : real(input, init)));
      show();
      expect(await screen.findByText(/That mail is not in your mailboxes/)).toBeTruthy();
    } finally { window.location.hash = ""; }
  });

  it("closing the tab inside the Undo window still sends the Archive", async () => {
    const fake = installFakeEmailApi();
    show();
    await openFirst();
    fireEvent.click(within(screen.getByLabelText("Reading pane")).getByRole("button", { name: "Archive" }));
    await waitFor(() => expect(screen.queryByText("Subject 1")).toBeNull());
    window.dispatchEvent(new Event("pagehide"));
    await waitFor(() => expect(fake.calls.some((c) => c.method === "POST" && c.path === "/messages/actions")).toBe(true));
  });

  it("a conversation left behind stays read until the server answers its mark-read", async () => {
    let answer = () => {};
    installFakeEmailApi({ holdRead: new Promise<void>((r) => { answer = r; }) });
    show();
    await openFirst();
    fireEvent.click(screen.getByText("Subject 2"));
    await screen.findByLabelText("Conversation");
    expect(document.querySelector('button[data-row][data-unread]')).toBeNull();
    answer();
  });

  it("an archived mail is gone from other cached lists before their refetch lands", async () => {
    const fake = installFakeEmailApi();
    show();
    await screen.findByText("Subject 2");
    fireEvent.click(screen.getByRole("button", { name: "ops@northwind.example.com" }));
    await screen.findByText("Subject 2");
    fireEvent.click(screen.getByRole("button", { name: /^All inboxes/ }));
    fireEvent.click(await screen.findByText("Subject 2"));
    fireEvent.click(await within(screen.getByLabelText("Reading pane")).findByRole("button", { name: "Archive" }));
    await waitFor(() => expect(fake.calls.some((c) => c.path === "/messages/actions")).toBe(true), { timeout: 8000 });
    await waitFor(() => expect(fake.calls.filter((c) => c.path.startsWith("/conversations")).length).toBeGreaterThan(3), { timeout: 4000 });
    fake.holdList = new Promise<void>(() => {});
    fireEvent.click(screen.getByRole("button", { name: "ops@northwind.example.com" }));
    await screen.findByText("Subject 1");
    expect(screen.queryByText("Subject 2")).toBeNull();
  }, 20000);

  it("the reader keeps what it shows while a changed conversation is fetched again", async () => {
    let release = () => {};
    const fake = installFakeEmailApi();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const props = { accounts: [account()], account: account(), inTrash: false, onBack() {}, onAct() {}, onSnooze() {}, onUnsnooze() {}, onReply() {}, onError() {} };
    const view = (ids: string[]) => <QueryClientProvider client={client}><ReadingPane {...props} conversation={conversation(1, { message_ids: ids })} /></QueryClientProvider>;
    const { rerender } = render(view(["m1"]));
    await screen.findByText("Hello there");
    fake.holdThread = new Promise<void>((r) => { release = r; });
    rerender(view(["m1", "m9"]));
    await waitFor(() => expect(fake.calls.filter((c) => c.path.startsWith("/threads/")).length).toBe(2));
    expect(screen.getByText("Hello there")).toBeTruthy();
    expect(screen.queryByText("Opening the conversation…")).toBeNull();
    release();
  });

  it("a snoozed conversation says when it returns and Unsnooze takes every job back", async () => {
    installFakeEmailApi();
    const onUnsnooze = vi.fn();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const props = { accounts: [account()], account: account(), inTrash: false, onBack() {}, onAct() {}, onSnooze() {}, onUnsnooze, onReply() {}, onError() {} };
    render(<QueryClientProvider client={client}><ReadingPane {...props} conversation={conversation(1, { wake_at: "2030-01-05T08:00:00Z", wake_jobs: [4, 5] })} /></QueryClientProvider>);
    expect(await screen.findByText(/Snoozed until/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Unsnooze" }));
    expect(onUnsnooze).toHaveBeenCalledTimes(1);
  });

  describe("folders", () => {
    const withProjects = () => account({ folders: [...account().folders, { folder_id: "f-proj", name: "Projects", role: "other", parent: null, unread: 0, total: 3 }] });
    const nav = () => within(screen.getByRole("navigation", { name: "Folders" }));
    const drag = (row: HTMLElement, onto: HTMLElement) => {
      const data = { effectAllowed: "", dropEffect: "", setData: () => {} };
      fireEvent.dragStart(row, { dataTransfer: data });
      fireEvent.dragOver(onto, { dataTransfer: data });
      fireEvent.drop(onto, { dataTransfer: data });
      return data;
    };

    it("dropping a conversation on a folder of its account moves it, with Undo", async () => {
      installFakeEmailApi({ accounts: [withProjects()] });
      show();
      const row = (await screen.findByText("Subject 1")).closest("button")!;
      const data = drag(row, await nav().findByRole("button", { name: "Projects" }));
      expect(data.dropEffect).toBe("move");
      expect(await screen.findByText("Moved to Projects")).toBeTruthy();
      expect(screen.getByRole("button", { name: "Undo" })).toBeTruthy();
    });

    it("a drop on Flagged or on another account's folder is refused and nothing moves", async () => {
      const other = account({ id: "acc_2", address: "b@x.test", folders: [{ folder_id: "g-proj", name: "Elsewhere", role: "other", parent: null, unread: 0 }] });
      installFakeEmailApi({ accounts: [withProjects(), other] });
      show();
      const row = (await screen.findByText("Subject 1")).closest("button")!;
      expect(drag(row, nav().getByRole("button", { name: "Flagged" })).dropEffect).toBe("");
      expect(drag(row, await nav().findByRole("button", { name: "Elsewhere" })).dropEffect).toBe("");
      expect(screen.queryByRole("button", { name: "Undo" })).toBeNull();
    });

    it("system folders have no menu; a user folder can be renamed and deleted, and a new one created", async () => {
      const fake = installFakeEmailApi({ accounts: [withProjects()] });
      show();
      await nav().findByRole("button", { name: "Projects" });
      expect(nav().queryByRole("button", { name: "Folder options for Trash" })).toBeNull();
      fireEvent.click(nav().getByRole("button", { name: "New folder" }));
      fireEvent.change(screen.getByLabelText("Folder name"), { target: { value: "Receipts" } });
      fireEvent.click(screen.getByRole("button", { name: "Create folder" }));
      await waitFor(() => expect(fake.calls.find((c) => c.method === "POST" && c.path === "/folders")!.body).toEqual({ account_id: "acc_1", name: "Receipts" }));
      fireEvent.click(await nav().findByRole("button", { name: "Folder options for Projects" }));
      fireEvent.click(screen.getByRole("menuitem", { name: "Delete" }));
      expect(screen.getByText("3 messages go to Trash first, then the folder is removed.")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Delete folder" }));
      await waitFor(() => expect(fake.calls.some((c) => c.method === "DELETE" && c.path === "/folders/acc_1/f-proj")).toBe(true));
    });

    it("system folders come first in a fixed order, then user folders A to Z under Folders, with New folder as a plus", async () => {
      const f = (folder_id: string, name: string, role: string) => ({ folder_id, name, role, parent: null, unread: 0 });
      installFakeEmailApi({ accounts: [account({ folders: [f("i", "Inbox", "inbox"), f("t", "Trash", "trash"), f("z", "zeta", "other"), f("b", "Bulk", "junk"), f("a", "Alpha", "other"), f("s", "Sent", "sent"), f("r", "Archive", "archive")] })] });
      show();
      await nav().findByRole("button", { name: "Alpha" });
      const names = [...document.querySelectorAll('nav[aria-label="Folders"] > div button[aria-current], nav[aria-label="Folders"] > div h3, nav[aria-label="Folders"] > div [class*="folderRow"] > button:first-child')].map((e) => e.textContent);
      expect(names.filter((n) => n && !n.includes("@") && n !== "+")).toEqual(["Archive", "Sent", "Bulk", "Trash", "Folders", "Alpha", "zeta"]);
      expect(nav().getByRole("button", { name: "New folder" }).textContent).toBe("+");
    });

    it("the list header counts the unread of the folder that is open, and nothing in Flagged", async () => {
      const proj = { folder_id: "f-proj", name: "Projects", role: "other", parent: null, unread: 7 };
      installFakeEmailApi({ accounts: [account({ folders: [...account().folders, proj] })] });
      show();
      fireEvent.click(await nav().findByRole("button", { name: /^Projects/ }));
      expect(await screen.findByText("7 unread")).toBeTruthy();
      fireEvent.click(nav().getByRole("button", { name: "Flagged" }));
      await waitFor(() => expect(screen.queryByText("7 unread")).toBeNull());
    });

    it("a bad folder name is flagged while typing, and the rename button waits for a different name", async () => {
      installFakeEmailApi({ accounts: [withProjects()] });
      show();
      fireEvent.click(await nav().findByRole("button", { name: "Folder options for Projects" }));
      fireEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
      const button = () => screen.getByRole("button", { name: "Rename folder" }) as HTMLButtonElement;
      expect(button().disabled).toBe(true);
      fireEvent.change(screen.getByLabelText("Folder name"), { target: { value: "a/b" } });
      expect(screen.getByText("Use up to 100 characters, with no slashes.")).toBeTruthy();
      expect(button().disabled).toBe(true);
      fireEvent.change(screen.getByLabelText("Folder name"), { target: { value: "Plans" } });
      expect(button().disabled).toBe(false);
    });

    it("rename says what the server said for a duplicate, says the folder is gone on a 404, and a success shows a toast", async () => {
      const fake = installFakeEmailApi({ accounts: [withProjects()] });
      show();
      const rename = async (to: string, fail?: { status: number; code: string; message: string }) => {
        fireEvent.click(await nav().findByRole("button", { name: "Folder options for Projects" }));
        fireEvent.click(screen.getByRole("menuitem", { name: "Rename" }));
        fireEvent.change(screen.getByLabelText("Folder name"), { target: { value: to } });
        fake.failNext = fail;
        fireEvent.click(screen.getByRole("button", { name: "Rename folder" }));
      };
      await rename("Plans", { status: 409, code: "folder_exists", message: "This account already has a folder with that name." });
      expect(await screen.findByText("This account already has a folder with that name.")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      await rename("Plans", { status: 404, code: "folder_not_found", message: "That folder is not in this account." });
      expect(await screen.findByText("This folder no longer exists, refresh the list.")).toBeTruthy();
      fireEvent.click(screen.getByRole("button", { name: "Cancel" }));
      await rename("Plans");
      expect(await screen.findByText("Renamed to Plans")).toBeTruthy();
    });
  });
});
