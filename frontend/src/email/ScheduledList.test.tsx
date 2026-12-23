import { cleanup, render, screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { MailAccount, ScheduledJob } from "./api";
import { ScheduledList } from "./ScheduledList";

const acct = (id: string, address: string) => ({ id, address }) as MailAccount;
const job = (over: Partial<ScheduledJob>): ScheduledJob => ({ id: 1, account_id: "a", draft_id: "d", due_at: "2026-12-24T09:00:00Z", tz: "UTC", state: "pending", subject: "Quarterly plan", to: "carla@example.com", ...over });
const props = (jobs: ScheduledJob[], accounts = [acct("a", "ops@x.example")], needs: string | null = null) => ({
  jobs, accounts, busy: [], editing: false, needs, onRead: vi.fn(), onSendNow: vi.fn(), onChange: vi.fn(), onEdit: vi.fn(), onDiscard: vi.fn(), onWrite: vi.fn(),
});

afterEach(cleanup);

describe("ScheduledList", () => {
  it("names the mailbox only when there are several and gives a failed mail Try again with its reason", async () => {
    const p = props([job({ state: "failed", reason: "The mail server refused it." })], [acct("a", "ops@x.example"), acct("b", "b@y.example")]);
    render(<ScheduledList {...p} />);
    expect(screen.getByText("Failed")).toBeTruthy();
    expect(screen.getByText(/from ops@x.example/)).toBeTruthy();
    expect(screen.getByText("The mail server refused it.")).toBeTruthy();
    await userEvent.click(screen.getByRole("button", { name: /^Try again/ }));
    expect(p.onSendNow).toHaveBeenCalled();
  });

  it("offers Change time and Discard, and switches them off with the reason for a Viewer", () => {
    render(<ScheduledList {...props([job({})], undefined, "Needs Operator on Email.")} />);
    expect(screen.queryByText(/from ops/)).toBeNull();
    expect((screen.getByRole("button", { name: /^Change time/ }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: /^Discard/ }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("says what to do when nothing is scheduled", () => {
    render(<ScheduledList {...props([])} />);
    expect(screen.getByText("Nothing is scheduled. Write a mail and choose Send later.")).toBeTruthy();
  });
});
