import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { TaskFromMail, mailLink } from "./TaskFromMail";

const post = vi.hoisted(() => vi.fn());
vi.mock("../api/http", async (orig) => ({ ...(await orig<typeof import("../api/http")>()), postJson: post }));
vi.mock("../features/people/OwnerPicker", () => ({ OwnerPicker: () => <span>owner</span> }));
afterEach(() => { cleanup(); post.mockReset(); });

const open = (subject: string, onDone = vi.fn()) => render(<TaskFromMail account="a1" thread="t 1" subject={subject} onClose={vi.fn()} onDone={onDone} />);
const title = () => screen.getByLabelText("Title") as HTMLInputElement;

describe("TaskFromMail", () => {
  it("cuts a long subject to the limit and names a mail with none", () => {
    open("x".repeat(400));
    expect(title().value).toHaveLength(200);
    cleanup();
    open("  ");
    expect(title().value).toBe("(no subject)");
  });

  it("says who sees the title and sends only the title, the date and the link back", async () => {
    post.mockResolvedValue({});
    const done = vi.fn();
    open("Pay the invoice", done);
    expect(screen.getByText("Everyone who can open Calendar sees this title.")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Make task" }));
    await waitFor(() => expect(done).toHaveBeenCalled());
    const [path, body] = post.mock.calls[0];
    expect(path).toBe("/api/calendar/tasks");
    expect(Object.keys(body).sort()).toEqual(["due_date", "link", "title"]);
    expect(body.link).toBe(mailLink("a1", "t 1"));
    expect(body.link).toBe("#/email/inbox?open=a1%7Ct%201");
  });

  it("a failed save keeps what was typed and says why", async () => {
    post.mockRejectedValue(new Error("Calendar is not running."));
    open("Pay the invoice");
    fireEvent.change(title(), { target: { value: "Pay it today" } });
    fireEvent.click(screen.getByRole("button", { name: "Make task" }));
    expect(await screen.findByRole("alert")).toBeTruthy();
    expect(title().value).toBe("Pay it today");
  });
});
