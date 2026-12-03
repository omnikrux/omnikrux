import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { MessageBody } from "./MessageBody";
import type { MailMessage } from "./api";

afterEach(cleanup);
const message = (over: Partial<MailMessage> = {}): MailMessage => ({
  message_id: "m1", from_name: "Dana", from_addr: "dana@x.test", to: [], cc: [], bcc: [], sent_at: null,
  html: "<p>Hello</p>", text: null, blocked_images: 2, attachments: [], invite: null, error: null, ...over,
});

describe("MessageBody", () => {
  it("runs the HTML in a sandbox without scripts", () => {
    render(<MessageBody message={message()} imagesShown={false} onShowImages={() => {}} />);
    const frame = screen.getByTitle("Message from Dana");
    const sandbox = frame.getAttribute("sandbox")!;
    expect(sandbox).not.toContain("allow-scripts");
    expect(sandbox).toContain("allow-same-origin");  // only to read its height: no script can run in it
    const doc = frame.getAttribute("srcdoc")!;
    expect(doc).toContain("default-src 'none'");
    expect(doc).not.toContain("https:");
  });
  it("Show images asks for that message and then allows https images", () => {
    const show = vi.fn();
    const { rerender } = render(<MessageBody message={message()} imagesShown={false} onShowImages={show} />);
    expect(screen.getByText(/2 images blocked to protect your privacy/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Show images" }));
    expect(show).toHaveBeenCalledWith("m1");
    rerender(<MessageBody message={message()} imagesShown onShowImages={show} />);
    expect(screen.getByTitle("Message from Dana").getAttribute("srcdoc")).toContain(" https: http:");
    expect(screen.queryByText(/blocked/)).toBeNull();
  });
  it("shows plain text in a pre", () => {
    render(<MessageBody message={message({ html: null, text: "just text", blocked_images: 0 })} imagesShown={false} onShowImages={() => {}} />);
    expect(screen.getByText("just text").tagName).toBe("PRE");
  });
  it("builds its document once per message, not on every render of the app", () => {
    let reads = 0;
    const m = message();
    const html = m.html;
    Object.defineProperty(m, "html", { get: () => { reads++; return html; } });
    const same = () => {};
    const { rerender } = render(<MessageBody message={m} imagesShown={false} onShowImages={same} />);
    const once = reads;
    rerender(<MessageBody message={m} imagesShown={false} onShowImages={same} />);
    rerender(<MessageBody message={m} imagesShown={false} onShowImages={same} />);
    expect(reads).toBe(once);
  });
});
