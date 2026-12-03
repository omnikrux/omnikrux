import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { Compose } from "./Compose";
import { account, installFakeEmailApi } from "./test/fakeEmailApi";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const vpn = { id: 1, name: "VPN access, what we need", shortcut: "/vpn", body: "Please send your manager's name." };

function open(onDone = vi.fn(), onSending = vi.fn()) {
  const fake = installFakeEmailApi();
  render(<Compose init={{ account_id: "acc_1", mode: "new", to: "a@x.test", subject: "Hi", body: "Hello  there" }} accounts={[account()]} templates={[vpn]} onClose={() => {}} onDone={onDone} onSending={onSending} />);
  return { fake, onDone, onSending };
}

describe("Compose", () => {
  it("a template goes in at the cursor", async () => {
    open();
    const area = screen.getByLabelText("Message") as HTMLTextAreaElement;
    area.focus(); area.setSelectionRange(6, 6);
    fireEvent.click(screen.getByRole("button", { name: "Templates" }));
    fireEvent.click(screen.getByRole("button", { name: /VPN access, what we need/ }));
    expect(area.value).toBe("Hello Please send your manager's name. there");
    expect(screen.getByText("Inserted: VPN access, what we need")).toBeTruthy();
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
});
