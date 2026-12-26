import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { ReactNode } from "react";
import type { PersonOut, PtoOut } from "../api/types";
import { Elsewhere, Requests, TimeOffPanel } from "./TimeOff";

const person = (id: string, name: string, extra: Partial<PersonOut> = {}): PersonOut => ({ id, name, email: "", phone: "", pager: "", role: "", is_me: false, version: "p1", ...extra });
const ask = (extra: Partial<PtoOut> = {}): PtoOut => ({ id: "r1", person_id: "ana", kind: "vacation", start_date: "2026-12-28", end_date: "2026-12-29", note: "Family", version: "v1", state: "requested", reason: "", decided_by: null, mine: false, on_call: [], also_away: [], ...extra });
const ana = person("ana", "Ana", { pto_days: 1, national_days: null, account_id: null, approver_id: null, time_off_version: "t1" });

let sent: { url: string; method: string; body: unknown }[];
let refusal: { status: number; code: string; message: string } | null;
beforeEach(() => {
  sent = []; refusal = null;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/calendar/team") return { ok: true, status: 200, json: async () => [{ id: "u1", name: "Ana Pop" }, { id: "u2", name: "Lee" }, { id: "u3", name: "Bo" }] } as Response;
    sent.push({ url, method: init?.method ?? "GET", body: init?.body ? JSON.parse(String(init.body)) : undefined });
    if (refusal) return { ok: false, status: refusal.status, json: async () => ({ detail: refusal }), text: async () => "" } as Response;
    return { ok: true, status: 200, json: async () => ({}), text: async () => "" } as Response;
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const show = (ui: ReactNode) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);

describe("requests to answer", () => {
  const props = { people: [ana], today: "2026-12-23", onRota: vi.fn(), onChanged: vi.fn() };

  it("warns that the person is on call, says who else is away and what it leaves, then approves", async () => {
    const onRota = vi.fn();
    const row = ask({ on_call: ["primary"], also_away: ["Bo"] });
    const { rerender } = render(<Requests {...props} pto={[row]} onRota={onRota} />);
    const card = within(screen.getByRole("article", { name: "Ana, Mon 28 Dec to Tue 29 Dec" }));
    expect(card.getByText("Ana asks for 2 days")).toBeTruthy();
    expect(card.getByText("On call then: Primary.")).toBeTruthy();
    expect(card.getByText("Also away: Bo.")).toBeTruthy();
    expect(card.getByText(/1 day more than Ana has in 2026.* You can still approve\./)).toBeTruthy();
    await userEvent.click(card.getByRole("button", { name: /^Approve Ana/ }));
    expect(sent).toEqual([{ url: "/api/calendar/pto/r1/decide", method: "POST", body: { approve: true, reason: "", version: "v1" } }]);
    rerender(<Requests {...props} pto={[]} onRota={onRota} />); // the list was read again: the answer stays on screen
    expect(screen.getByRole("status").textContent).toContain("You approved Ana's days off, Mon 28 Dec to Tue 29 Dec. Nobody is on call for Ana's shift then unless someone takes it.");
    await userEvent.click(screen.getByRole("button", { name: "Open the rota" }));
    expect(onRota).toHaveBeenCalledOnce();
  });

  it("counts a weekend in plain days", () => {
    render(<Requests {...props} pto={[ask({ on_call: [], start_date: "2026-12-26", end_date: "2026-12-27" })]} />);
    expect(screen.getByText("Ana asks for 2 days")).toBeTruthy();
  });

  it("rejects only with a reason", async () => {
    render(<Requests {...props} pto={[ask()]} />);
    await userEvent.click(screen.getByRole("button", { name: /^Reject Ana/ }));
    await userEvent.click(screen.getByRole("button", { name: "Reject days off" }));
    expect(screen.getByRole("alert").textContent).toBe("Say why, so Ana knows what to change.");
    expect(sent).toEqual([]);
    await userEvent.type(screen.getByLabelText("Why not?"), "Release week");
    await userEvent.click(screen.getByRole("button", { name: "Reject days off" }));
    expect(sent[0].body).toEqual({ approve: false, reason: "Release week", version: "v1" });
  });

  it("tells the second of two approvers who was first, and reads the list again", async () => {
    refusal = { status: 409, code: "decided", message: "Lee already approved this." };
    const onChanged = vi.fn();
    const { rerender } = render(<Requests {...props} pto={[ask()]} onChanged={onChanged} />);
    await userEvent.click(screen.getByRole("button", { name: /^Approve Ana/ }));
    expect((await screen.findByRole("alert")).textContent).toContain("Lee already approved this.");
    expect(onChanged).toHaveBeenCalledOnce();
    rerender(<Requests {...props} pto={[]} />);
    expect(screen.getByRole("alert").textContent).toContain("Lee already approved this.");
  });

  it("shows nothing to someone who cannot answer", () => {
    const { container } = render(<Requests {...props} pto={[ask({ on_call: undefined, mine: true }), { id: "o", person_id: "bo", start_date: "2026-12-28", end_date: "2026-12-28" }]} />);
    expect(container.innerHTML).toBe("");
  });
});

describe("time off of a person, for admins", () => {
  it("joins an account, names who will see the days kept here, and saves the whole set", async () => {
    const onSaved = vi.fn();
    show(<TimeOffPanel person={ana} people={[ana, person("bo", "Bo", { account_id: "u3" })]} rows={2} onClose={vi.fn()} onSaved={onSaved} />);
    await screen.findByRole("option", { name: "Bo (is Bo here)" });
    expect((screen.getByRole("option", { name: "Bo (is Bo here)" }) as HTMLOptionElement).disabled).toBe(true);
    await userEvent.selectOptions(screen.getByLabelText("Approver"), "u1");
    await userEvent.selectOptions(screen.getByLabelText("Account"), "u1");
    expect((screen.getByLabelText("Approver") as HTMLSelectElement).value).toBe(""); // never one's own approver
    expect(screen.getByText(/^Ana Pop will see the days off already kept here/)).toBeTruthy();
    await userEvent.selectOptions(screen.getByLabelText("Approver"), "u2");
    await userEvent.clear(screen.getByLabelText("Vacation days per year"));
    await userEvent.type(screen.getByLabelText("Vacation days per year"), "400");
    await userEvent.click(screen.getByRole("button", { name: "Save time off" }));
    expect((await screen.findByRole("alert")).textContent).toMatch(/0 to 366/);
    expect(sent).toEqual([]);
    await userEvent.clear(screen.getByLabelText("Vacation days per year"));
    await userEvent.type(screen.getByLabelText("Vacation days per year"), "21");
    await userEvent.click(screen.getByRole("button", { name: "Save time off" }));
    await waitFor(() => expect(onSaved).toHaveBeenCalledOnce());
    expect(sent).toEqual([{ url: "/api/calendar/people/ana/time-off", method: "PUT", body: { account_id: "u1", approver_id: "u2", pto_days: 21, national_days: null, version: "t1" } }]);
  });
});

describe("the account of a person, for admins", () => {
  it("can't change while days off are kept, and an approver who is the person is let go", async () => {
    show(<TimeOffPanel person={{ ...ana, account_id: "u1", approver_id: "u1" }} people={[ana]} rows={1} onClose={vi.fn()} onSaved={vi.fn()} />);
    await screen.findAllByRole("option", { name: "Lee" });
    expect((screen.getByLabelText("Account") as HTMLSelectElement).disabled).toBe(true);
    expect((screen.getByLabelText("Approver") as HTMLSelectElement).value).toBe("");
    expect(screen.getByText(/stays the same while days off are kept here/)).toBeTruthy();
  });
});

describe("a link from Today", () => {
  it("says so when the days are gone, and who answered when someone else did", () => {
    const { rerender } = render(<Elsewhere item="r1" people={[ana]} pto={[]} loading={false} />);
    expect(screen.getByRole("status").textContent).toMatch(/no longer here/);
    rerender(<Elsewhere item="r1" people={[ana]} pto={[ask({ state: "rejected", decided_by: "Lee", on_call: undefined })]} loading={false} />);
    expect(screen.getByRole("status").textContent).toBe("Ana's request for Mon 28 Dec to Tue 29 Dec was rejected by Lee.");
    rerender(<Elsewhere item="r1" people={[ana]} pto={[ask()]} loading={false} />);
    expect(screen.queryByRole("status")).toBeNull(); // the card itself is on the page
  });
});
