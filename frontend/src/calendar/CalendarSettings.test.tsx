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
      return answer({ current, choices: [{ account_id: "a1", calendar_id: "work", name: "Work", account: "me@x.test" }], unavailable: [] });
    }));
    render(<QueryClientProvider client={new QueryClient()}><CalendarSettings onOpenGeneral={() => {}} /></QueryClientProvider>);
    const select = await screen.findByLabelText(/Add accepted invites to/);
    await userEvent.selectOptions(select, "Work (me@x.test)");
    await waitFor(() => expect((select as HTMLSelectElement).value).toBe("a1|work"));
    expect(puts[0]).toEqual({ account_id: "a1", calendar_id: "work" });
    await userEvent.selectOptions(select, "None");
    await waitFor(() => expect(puts[1]).toEqual({ account_id: null, calendar_id: null }));
  });

  it("does not say nothing is connected when the server only could not be reached", async () => {
    vi.stubGlobal("fetch", vi.fn(async () => ({ ok: true, status: 200, json: async () => ({ current: null, choices: [], unavailable: ["Radicale"], connected: 1 }), text: async () => "{}" }) as Response));
    render(<QueryClientProvider client={new QueryClient()}><CalendarSettings onOpenGeneral={() => {}} /></QueryClientProvider>);
    expect(await screen.findByText(/Could not reach Radicale/)).toBeTruthy();
    expect(screen.queryByText(/No CalDAV calendar is connected/)).toBeNull();
    expect(screen.getAllByRole("button", { name: "Retry" }).length).toBe(1);
  });
});
