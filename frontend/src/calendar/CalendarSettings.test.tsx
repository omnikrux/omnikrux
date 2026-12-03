import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import { CalendarSettings } from "./CalendarSettings";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Calendar settings", () => {
  it("lists CalDAV calendars, saves the choice and can clear it", async () => {
    const puts: unknown[] = [];
    let current: object | null = null;
    vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
      const answer = (v: unknown) => ({ ok: true, status: 200, json: async () => v, text: async () => JSON.stringify(v) }) as Response;
      if (init?.method === "PUT") { const b = JSON.parse(String(init.body)); puts.push(b); current = b.account_id ? { ...b, name: "Work" } : null; return answer({}); }
      return answer({ current, choices: [{ account_id: "a1", calendar_id: "work", name: "Work", account: "me@x.test" }], unavailable: false });
    }));
    render(<QueryClientProvider client={new QueryClient()}><CalendarSettings onOpenGeneral={() => {}} /></QueryClientProvider>);
    const select = await screen.findByLabelText(/Calendar for email invites/);
    await userEvent.selectOptions(select, "Work (me@x.test)");
    await waitFor(() => expect((select as HTMLSelectElement).value).toBe("a1|work"));
    expect(puts[0]).toEqual({ account_id: "a1", calendar_id: "work" });
    await userEvent.selectOptions(select, "None");
    await waitFor(() => expect(puts[1]).toEqual({ account_id: null, calendar_id: null }));
  });
});
