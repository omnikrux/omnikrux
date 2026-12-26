import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render as mount, screen, waitFor, within } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactElement } from "react";
import { badAddress, Compose } from "./Compose";
import { account, installFakeEmailApi } from "./test/fakeEmailApi";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const vpn = { id: 1, name: "VPN access, what we need", shortcut: "/vpn", body: "Please send your manager's name." };

const render = (ui: ReactElement) => mount(ui, { wrapper: ({ children }) => <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider> });

function open(onDone = vi.fn(), onSending = vi.fn()) {
  const fake = installFakeEmailApi();
  render(<Compose init={{ account_id: "acc_1", mode: "new", to: "a@x.test", subject: "Hi", body: "Hello  there" }} accounts={[account()]} templates={[vpn]} onClose={() => {}} onDone={onDone} onSending={onSending} />);
  return { fake, onDone, onSending };
}

describe("Compose", () => {
  it("a mailbox with other addresses offers them, and the chosen one is saved with the draft", async () => {
    const fake = installFakeEmailApi({ senders: [{ address: "ops@northwind.example.com", name: "" }, { address: "help@northwind.example.com", name: "Help" }] });
    render(<Compose init={{ account_id: "acc_1", mode: "new", to: "a@x.test", subject: "Hi", body: "Hello" }} accounts={[account()]} templates={[]} onClose={() => {}} onDone={vi.fn()} onSending={vi.fn()} />);
    fireEvent.change(await screen.findByLabelText("Send as"), { target: { value: "help@northwind.example.com" } });
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Hello again" } });
    await waitFor(() => expect(fake.calls.some((c) => c.path === "/drafts" && (c.body as { from_address?: string }).from_address === "help@northwind.example.com")).toBe(true), { timeout: 4000 });
  });

  it("a reopened draft keeps the address it was set to send from", async () => {
    installFakeEmailApi({ senders: [{ address: "ops@northwind.example.com", name: "" }, { address: "help@northwind.example.com", name: "" }] });
    render(<Compose init={{ account_id: "acc_1", mode: "new", from: "help@northwind.example.com", draft_id: "d9", to: "a@x.test" }} accounts={[account()]} templates={[]} onClose={() => {}} onDone={vi.fn()} onSending={vi.fn()} />);
    expect(((await screen.findByLabelText("Send as")) as HTMLSelectElement).value).toBe("help@northwind.example.com");
  });

  it.each([
    ["one address", [{ address: "ops@northwind.example.com", name: "" }]],
    ["two addresses", [{ address: "ops@northwind.example.com", name: "" }, { address: "help@northwind.example.com", name: "" }]],
  ])("a reopened draft whose From is gone goes out from the mailbox's own address (%s)", async (_n, senders) => {
    const fake = installFakeEmailApi({ senders });
    render(<Compose init={{ account_id: "acc_1", mode: "new", from: "old@northwind.example.com", draft_id: "d9", to: "a@x.test", subject: "Hi" }} accounts={[account()]} templates={[]} onClose={() => {}} onDone={vi.fn()} onSending={vi.fn()} />);
    expect(await screen.findByText(/This draft was written from old@northwind.example.com, which is not one of this mailbox's addresses any more/)).toBeTruthy();
    await waitFor(() => expect(fake.calls.some((c) => c.path === "/drafts")).toBe(true), { timeout: 4000 });
    const saves = fake.calls.filter((c) => c.path === "/drafts");
    expect(saves.every((c) => !(c.body as { from_address?: string }).from_address)).toBe(true);
  });

  it("a list that is only the own address because the provider did not answer leaves the From alone", async () => {
    installFakeEmailApi({ sendersPartial: true });
    render(<Compose init={{ account_id: "acc_1", mode: "new", from: "alias@northwind.example.com", draft_id: "d9", to: "a@x.test" }} accounts={[account()]} templates={[]} onClose={() => {}} onDone={vi.fn()} onSending={vi.fn()} />);
    await waitFor(() => expect(screen.getByLabelText("Message")).toBeTruthy());
    await new Promise((r) => setTimeout(r, 100));
    expect(screen.queryByText(/This draft was written from/)).toBeNull();
  });

  it("a reply to a mail sent to another address of the mailbox starts from that address", async () => {
    installFakeEmailApi({ senders: [{ address: "ops@northwind.example.com", name: "" }, { address: "help@northwind.example.com", name: "" }] });
    render(<Compose init={{ account_id: "acc_1", mode: "reply", to: "a@x.test", subject: "Re: Hi", sentTo: ["Help@northwind.example.com"] }} accounts={[account()]} templates={[]} onClose={() => {}} onDone={vi.fn()} onSending={vi.fn()} />);
    await waitFor(() => expect((screen.getByLabelText("Send as") as HTMLSelectElement).value).toBe("help@northwind.example.com"));
  });

  it("a template goes in at the cursor", async () => {
    open();
    const area = screen.getByLabelText("Message") as HTMLTextAreaElement;
    area.focus(); area.setSelectionRange(6, 6);
    fireEvent.click(screen.getByRole("button", { name: "Templates" }));
    fireEvent.click(screen.getByRole("button", { name: /VPN access, what we need/ }));
    expect(area.value).toBe("Hello Please send your manager's name. there");
    expect(screen.getByText("Inserted: VPN access, what we need")).toBeTruthy();
  });

  it("Escape in the Templates list closes only the list", () => {
    const { onDone } = open();
    fireEvent.click(screen.getByRole("button", { name: "Templates" }));
    expect(screen.getByRole("button", { name: /VPN access, what we need/ })).toBeTruthy();
    fireEvent.keyDown(screen.getByRole("button", { name: /VPN access, what we need/ }), { key: "Escape" });
    expect(screen.queryByRole("button", { name: /VPN access, what we need/ })).toBeNull();
    expect(screen.getByLabelText("Message")).toBeTruthy();
    expect(onDone).not.toHaveBeenCalled();
  });

  it("a template after text starts on its own line", () => {
    open();
    const area = screen.getByLabelText("Message") as HTMLTextAreaElement;
    area.focus(); area.setSelectionRange(5, 5);
    fireEvent.click(screen.getByRole("button", { name: "Templates" }));
    fireEvent.click(screen.getByRole("button", { name: /VPN access, what we need/ }));
    expect(area.value.startsWith("Hello"+String.fromCharCode(10)+"Please send")).toBe(true);
  });

  it("closing a compose with text says it was saved to Drafts", async () => {
    const { onDone } = open();
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Hello again" } });
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await waitFor(() => expect(onDone).toHaveBeenCalledWith("Saved to Drafts"));
  });

  it("/ and a template name offers it; Enter inserts it, Escape leaves the text as typed", () => {
    installFakeEmailApi();
    const onClose = vi.fn();
    const test = { id: 2, name: "test", shortcut: "/test", body: "Test body." };
    render(<Compose init={{ account_id: "acc_1", mode: "new" }} accounts={[account()]} templates={[vpn, test]} onClose={onClose} onDone={() => {}} onSending={() => {}} />);
    const area = screen.getByLabelText("Message") as HTMLTextAreaElement;
    fireEvent.change(area, { target: { value: "Hi /te" } });
    expect(within(screen.getByRole("listbox", { name: "Templates" })).getAllByRole("option").map((o) => o.textContent)).toEqual(["test/test"]);
    fireEvent.keyDown(area, { key: "Enter" });
    expect(area.value).toBe("Hi Test body.");
    expect(screen.queryByRole("listbox")).toBeNull();
    fireEvent.change(area, { target: { value: "Hi Test body. /vp" } });
    expect(screen.getByRole("listbox", { name: "Templates" })).toBeTruthy();
    fireEvent.keyDown(area, { key: "Escape" });
    expect(screen.queryByRole("listbox")).toBeNull();
    expect(area.value).toBe("Hi Test body. /vp");
    expect(onClose).not.toHaveBeenCalled();
  });

  it("Send saves the draft, then hands the sending over so the box can close", async () => {
    const { fake, onSending } = open();
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(screen.getByRole("button", { name: "Sending…" })).toBeTruthy();
    await waitFor(() => expect(onSending).toHaveBeenCalledTimes(1));
    await expect(onSending.mock.calls[0][0]).resolves.toBe("Sent");
    const paths = fake.calls.map((c) => `${c.method} ${c.path}`);
    expect(paths.indexOf("POST /drafts")).toBeLessThan(paths.indexOf("POST /send"));
    expect(fake.calls.find((c) => c.path === "/send")!.body).toEqual({ account_id: "acc_1", draft_id: "d1" });
  });

  it("Send later posts the time with the zone", async () => {
    const { fake, onDone } = open();
    fireEvent.click(screen.getByRole("button", { name: "Send later" }));
    fireEvent.click(await screen.findByRole("button", { name: /Tomorrow morning/ }));
    fireEvent.click(screen.getByRole("button", { name: /^Schedule for / }));
    await waitFor(() => expect(onDone).toHaveBeenCalled());
    const job = fake.calls.find((c) => c.path === "/scheduled")!.body as { tz: string; draft_id: string; due_at: string };
    expect(job.tz).toBe(Intl.DateTimeFormat().resolvedOptions().timeZone);
    expect(job.draft_id).toBe("d1");
  });

  it("a custom time in the past is refused in words", async () => {
    open();
    fireEvent.click(screen.getByRole("button", { name: "Send later" }));
    fireEvent.change(await screen.findByLabelText("Pick a date"), { target: { value: "2020-01-01" } });
    fireEvent.click(screen.getByRole("button", { name: /^Schedule for / }));
    expect(await screen.findByText("Pick a time in the future.")).toBeTruthy();
  });

  // holds POST /drafts until `release()` is called, as a slow provider would
  function slowDrafts() {
    let release = () => {};
    const gate = new Promise<void>((r) => { release = r; });
    const inner = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      if (String(input).endsWith("/drafts") && init?.method === "POST") await gate;
      return inner(input, init);
    }));
    return release;
  }

  it("Escape after a failed save keeps the box open and says the draft was not saved", async () => {
    const onClose = vi.fn();
    const fake = installFakeEmailApi();
    render(<Compose init={{ account_id: "acc_1", mode: "new" }} accounts={[account()]} templates={[]} onClose={onClose} onDone={() => {}} onSending={() => {}} />);
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "Long text" } });
    fake.failNext = { status: 502, code: "provider_unreachable", message: "The mail server could not be reached." };
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    expect((await screen.findByRole("alert")).textContent).toMatch(/Draft not saved/);
    expect(screen.getByRole("dialog")).toBeTruthy();
    expect(onClose).not.toHaveBeenCalled();
  });

  it("words typed while a save is running are saved before the box closes", async () => {
    const onClose = vi.fn();
    const fake = installFakeEmailApi();
    const release = slowDrafts();
    render(<Compose init={{ account_id: "acc_1", mode: "new" }} accounts={[account()]} templates={[]} onClose={onClose} onDone={onClose} onSending={() => {}} />);
    const area = screen.getByLabelText("Message");
    fireEvent.change(area, { target: { value: "one" } });
    fireEvent.keyDown(screen.getByRole("dialog"), { key: "Escape" });
    await new Promise((r) => setTimeout(r, 30));  // the first save is now held in flight
    fireEvent.change(area, { target: { value: "one two" } });
    release();
    await waitFor(() => expect(onClose).toHaveBeenCalled());
    const saves = fake.calls.filter((c) => c.method === "POST" && c.path === "/drafts");
    expect(saves.map((c) => (c.body as { body: string }).body)).toEqual(["one", "one two"]);
  });

  it("Discard waits for a running save, then deletes the draft it made", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const onClose = vi.fn();
      const fake = installFakeEmailApi();
      const release = slowDrafts();
      render(<Compose init={{ account_id: "acc_1", mode: "new" }} accounts={[account()]} templates={[]} onClose={onClose} onDone={() => {}} onSending={() => {}} />);
      fireEvent.change(screen.getByLabelText("Message"), { target: { value: "text" } });
      await vi.advanceTimersByTimeAsync(3100);
      fireEvent.click(screen.getByRole("button", { name: "Discard" }));
      fireEvent.click(screen.getByRole("button", { name: "Discard draft" }));
      release();
      await waitFor(() => expect(onClose).toHaveBeenCalled());
      expect(fake.calls.some((c) => c.method === "DELETE" && c.path === "/drafts/acc_1/d1")).toBe(true);
    } finally { vi.useRealTimers(); }
  });

  it("closing the box before the autosave timer saves what was typed", async () => {
    const fake = installFakeEmailApi();
    const view = render(<Compose init={{ account_id: "acc_1", mode: "new" }} accounts={[account()]} templates={[]} onClose={() => {}} onDone={() => {}} onSending={() => {}} />);
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "typed words" } });
    view.unmount();
    await waitFor(() => expect(fake.calls.filter((c) => c.method === "POST" && c.path === "/drafts").map((c) => (c.body as { body: string }).body)).toEqual(["typed words"]));
  });

  it("a Discard the server refuses keeps the box open and says why", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const onClose = vi.fn();
      const fake = installFakeEmailApi();
      render(<Compose init={{ account_id: "acc_1", mode: "new" }} accounts={[account()]} templates={[]} onClose={onClose} onDone={() => {}} onSending={() => {}} />);
      fireEvent.change(screen.getByLabelText("Message"), { target: { value: "text" } });
      await vi.advanceTimersByTimeAsync(3100);
      fake.failNext = undefined;
      fireEvent.click(screen.getByRole("button", { name: "Discard" }));
      fake.failNext = { status: 502, code: "provider_unreachable", message: "The mail server did not answer." };
      fireEvent.click(screen.getByRole("button", { name: "Discard draft" }));
      expect(await screen.findByText(/The draft was not deleted/)).toBeTruthy();
      expect(onClose).not.toHaveBeenCalled();
    } finally { vi.useRealTimers(); }
  });

  it("with a file attached the autosave waits 30 s", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      const fake = installFakeEmailApi();
      render(<Compose init={{ account_id: "acc_1", mode: "new", files: [new File(["x"], "big.bin")] }} accounts={[account()]} templates={[]} onClose={() => {}} onDone={() => {}} onSending={() => {}} />);
      fireEvent.change(screen.getByLabelText("Message"), { target: { value: "text" } });
      await vi.advanceTimersByTimeAsync(4000);
      expect(fake.calls.filter((c) => c.path === "/drafts")).toHaveLength(0);
      await vi.advanceTimersByTimeAsync(27000);
      expect(fake.calls.filter((c) => c.path === "/drafts")).toHaveLength(1);
    } finally { vi.useRealTimers(); }
  });
});

describe("Compose field names", () => {
  it("every address field and the subject have an accessible name", () => {
    open();
    fireEvent.click(screen.getByRole("button", { name: "Cc and Bcc" }));
    for (const n of ["To", "Cc", "Bcc", "Subject"]) expect((screen.getByRole("textbox", { name: n }) as HTMLInputElement).name).toBe(n.toLowerCase());
  });
});

describe("Compose, review fixes", () => {
  it("two kept attachments with the same name are removed one at a time", () => {
    installFakeEmailApi();
    render(<Compose init={{ account_id: "acc_1", mode: "new", to: "a@x.test", subject: "Hi", kept: ["a.pdf", "a.pdf"] }} accounts={[account()]} templates={[]} onClose={() => {}} onDone={() => {}} onSending={() => {}} />);
    fireEvent.click(screen.getAllByRole("button", { name: "Remove a.pdf" })[0]);
    expect(screen.getAllByRole("button", { name: "Remove a.pdf" })).toHaveLength(1);
  });

  it("Send later asks about an empty subject like Send does", () => {
    installFakeEmailApi();
    render(<Compose init={{ account_id: "acc_1", mode: "new", to: "a@x.test", subject: "" }} accounts={[account()]} templates={[]} onClose={() => {}} onDone={() => {}} onSending={() => {}} />);
    fireEvent.click(screen.getByRole("button", { name: "Send later" }));
    expect(screen.getByText("Send without a subject?")).toBeTruthy();
    expect(screen.queryByRole("group", { name: "Quick choices" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "Schedule anyway" }));
    expect(screen.getByRole("group", { name: "Quick choices" })).toBeTruthy();
  });

  it("leaving the page with unsaved edits asks first", () => {
    installFakeEmailApi();
    render(<Compose init={{ account_id: "acc_1", mode: "new", to: "a@x.test", subject: "Hi" }} accounts={[account()]} templates={[]} onClose={() => {}} onDone={() => {}} onSending={() => {}} />);
    const clean = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(clean);
    expect(clean.defaultPrevented).toBe(false);
    fireEvent.change(screen.getByLabelText("Message"), { target: { value: "x" } });
    const dirty = new Event("beforeunload", { cancelable: true });
    window.dispatchEvent(dirty);
    expect(dirty.defaultPrevented).toBe(true);
  });
});

describe("Compose, addresses and forwarding", () => {
  it("a bad address is said under its field and nothing is sent", () => {
    const { fake, onSending } = open();
    fireEvent.change(screen.getByLabelText("To"), { target: { value: "nobody" } });
    fireEvent.click(screen.getByRole("button", { name: "Send" }));
    expect(screen.getByRole("alert").textContent).toContain("nobody");
    expect(screen.getByLabelText("To").getAttribute("aria-invalid")).toBe("true");
    expect(onSending).not.toHaveBeenCalled();
    expect(fake.calls.some((c) => c.path === "/drafts")).toBe(false);
  });

  it("badAddress takes names, quoted commas and lists, and names the wrong one", () => {
    expect(badAddress('"Lee, Sam" <lee@x.test>, a@x.test; b@x.test,')).toBeFalsy();
    expect(badAddress("a@x.test, nobody")).toBe("nobody");
  });

  it("Forward names the files that go along", () => {
    installFakeEmailApi();
    render(<Compose init={{ account_id: "acc_1", mode: "forward", forwarded: ["plan.pdf"] }} accounts={[account()]} templates={[]} onClose={() => {}} onDone={() => {}} onSending={() => {}} />);
    expect(screen.getByText(/plan\.pdf/)).toBeTruthy();
  });
});
