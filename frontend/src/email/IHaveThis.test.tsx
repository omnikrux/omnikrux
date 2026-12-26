import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import EmailApp from "./EmailApp";
import type { Claim } from "./api";
import { account, conversation, installFakeEmailApi } from "./test/fakeEmailApi";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const show = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><EmailApp onOpenSettings={vi.fn()} /></QueryClientProvider>);
const alex: Claim = { person_id: "u-alex", name: "Alex", at: new Date().toISOString(), mine: false };
const mine: Claim = { person_id: "u-me", name: "Me", at: new Date().toISOString(), mine: true };
const open = async () => { fireEvent.click(await screen.findByText("Subject 1")); await screen.findByLabelText("Conversation"); };

describe("I have this", () => {
  it("a mailbox that is not shared shows nothing", async () => {
    installFakeEmailApi({ accounts: [account({ shared: false })], conversations: [conversation(1, { claim: null })] });
    show();
    await open();
    expect(screen.queryByRole("button", { name: "I have this" })).toBeNull();
  });

  it("takes it, then shows 'You have this' with Give back, and gives it back", async () => {
    const fake = installFakeEmailApi({ accounts: [account({ shared: true })], conversations: [conversation(1, { claim: null })] });
    show();
    await open();
    fireEvent.click(screen.getByRole("button", { name: "I have this" }));
    const bar = await screen.findByRole("group", { name: "Who has this" });
    expect(within(bar).getByText("You have this")).toBeTruthy();
    expect(fake.calls.find((c) => c.method === "PUT")?.body).toEqual({ instead_of: null });
    fireEvent.click(within(bar).getByRole("button", { name: "Give back" }));
    expect(await screen.findByRole("button", { name: "I have this" })).toBeTruthy();
    expect(fake.calls.some((c) => c.method === "DELETE" && c.path.endsWith("/claim"))).toBe(true);
  });

  it("someone else's name asks before taking over, and names them", async () => {
    const fake = installFakeEmailApi({ accounts: [account({ shared: true })], conversations: [conversation(1, { claim: alex })] });
    show();
    await open();
    const bar = screen.getByRole("group", { name: "Who has this" });
    expect(within(bar).getByText("Alex has this")).toBeTruthy();
    fireEvent.click(within(bar).getByRole("button", { name: "Take over" }));
    const ask = await screen.findByRole("alertdialog");
    expect(within(ask).getByText("Take over from Alex?")).toBeTruthy();
    expect(fake.calls.some((c) => c.method === "PUT")).toBe(false);
    fireEvent.click(within(ask).getByRole("button", { name: "Take over" }));
    await waitFor(() => expect(fake.calls.find((c) => c.method === "PUT")?.body).toEqual({ instead_of: "u-alex" }));
    expect(await within(screen.getByRole("group", { name: "Who has this" })).findByText("You have this")).toBeTruthy();
  });

  it("when somebody got there first it shows whose it is", async () => {
    installFakeEmailApi({ accounts: [account({ shared: true })], conversations: [conversation(1, { claim: null })], claimTakenBy: alex });
    show();
    await open();
    fireEvent.click(screen.getByRole("button", { name: "I have this" }));
    expect(await within(screen.getByRole("group", { name: "Who has this" })).findByText("Alex has this")).toBeTruthy();
  });

  it("the list marks one's own conversation and another's by name", async () => {
    installFakeEmailApi({ accounts: [account({ shared: true })], conversations: [conversation(1, { claim: mine }), conversation(2, { claim: alex })] });
    show();
    const list = await screen.findByRole("list", { name: "Conversations" });
    expect(await within(list).findByText("You have this")).toBeTruthy();
    expect(within(list).getByText("Alex has this")).toBeTruthy();
  });
  it("the list's claim wins over the thread answer read before it: 'You have this' stays after a poll", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fake = installFakeEmailApi({ accounts: [account({ shared: true })], conversations: [conversation(1, { claim: null })] });
    show();
    await open();
    fireEvent.click(screen.getByRole("button", { name: "I have this" }));
    await within(await screen.findByRole("group", { name: "Who has this" })).findByText("You have this");
    fake.conversations = [conversation(1, { claim: mine })];
    await vi.advanceTimersByTimeAsync(40000);
    await waitFor(() => expect(within(screen.getByRole("list", { name: "Conversations" })).getByText("You have this")).toBeTruthy());
    const bar = screen.getByRole("group", { name: "Who has this" });
    expect(within(bar).getByText("You have this")).toBeTruthy();
    expect(within(bar).queryByRole("button", { name: "I have this" })).toBeNull();
    vi.useRealTimers();
  });

  it("a colleague's claim arriving with the list shows while the mail is open", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const fake = installFakeEmailApi({ accounts: [account({ shared: true })], conversations: [conversation(1, { claim: null })] });
    show();
    await open();
    fake.conversations = [conversation(1, { claim: alex })];
    await vi.advanceTimersByTimeAsync(40000);
    expect(await within(screen.getByRole("group", { name: "Who has this" })).findByText("Alex has this")).toBeTruthy();
    vi.useRealTimers();
  });
});
