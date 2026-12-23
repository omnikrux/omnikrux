import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FOUR_COLUMNS } from "../testColumns";
import CalendarApp from "../CalendarApp";

const row = (version: string, title: string) => ({ id: "c1", version, title, label: "patching", steps: [{ text: "Snapshot", done: false }], schedule: { every: "week", day: 1, due_after_days: 2 }, during_freeze: false, next: "2027-01-01", last: null });
let live: ReturnType<typeof row> | null;
let puts: { version: string; title: string }[];
let refuse: number;
let listGate: Promise<void> | null;
let listFails: boolean;

beforeEach(() => {
  localStorage.clear();
  live = row("v1", "Patch Tuesday");
  puts = [];
  refuse = 1;
  listGate = null;
  listFails = false;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    const answer = (v: unknown, status = 200) => ({ ok: status < 400, status, json: async () => v, text: async () => "" }) as Response;
    if (url.startsWith("/api/calendar/events?")) return answer({ calendars: [], events: [] });
    if (url === "/api/calendar/columns") return answer(FOUR_COLUMNS);
    if (url.startsWith("/api/calendar/tasks")) return answer({ tasks: [], labels: [] });
    if (url.startsWith("/api/calendar/checklists/c1") && method === "PUT") {
      const b = JSON.parse(String(init!.body));
      puts.push({ version: b.version, title: b.title });
      if (!live) return answer({ detail: "Checklist not found." }, 404);
      if (refuse-- > 0) return answer({ detail: { code: "changed", message: "This was changed by someone else since you opened it." } }, 409);
      return answer(row("v3", b.title));
    }
    if (url.startsWith("/api/calendar/checklists")) {
      if (listGate) await listGate;
      if (listFails) return answer({ detail: "down" }, 500);
      return answer(live ? [live] : []);
    }
    if (url === "/api/calendar/oncall-settings") return answer({ handover: "09:00", pto_days: 25 });
    if (url === "/api/calendar/people" || url === "/api/calendar/pto") return answer([]);
    if (url.startsWith("/api/calendar/windows") || url.startsWith("/api/calendar/oncall")) return answer([]);
    if (url.startsWith("/api/calendar/status")) return answer({ zone: Intl.DateTimeFormat().resolvedOptions().timeZone, dropped: [], reminder_problems: [] });
    if (url.startsWith("/api/calendar/channels")) return answer({ channels: [], default_id: null });
    return answer(null);
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

async function open() {
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><CalendarApp onOpenSettings={vi.fn()} /></QueryClientProvider>);
  await userEvent.click(screen.getByRole("tab", { name: "Checklists" }));
  await userEvent.click(await screen.findByRole("button", { name: /Patch Tuesday/ }));
  return qc;
}

describe("Checklists and other people's changes", () => {
  it("a refresh behind typed text keeps the stamp and the text, and both choices ask first", async () => {
    const qc = await open();
    const name = await screen.findByLabelText("Checklist name");
    await userEvent.type(name, " mine");
    live = row("v2", "Theirs"); // someone else saved, then the list refreshed behind the typed text
    await act(async () => { await qc.invalidateQueries(); });
    expect((screen.getByLabelText("Checklist name") as HTMLInputElement).value).toBe("Patch Tuesday mine");
    await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
    const notice = await screen.findByText(/changed by someone else/);
    expect(puts).toEqual([{ version: "v1", title: "Patch Tuesday mine" }]); // the stamp it was opened from
    expect(document.activeElement).toBe(notice.closest("[role=alert]"));
    await userEvent.click(await screen.findByRole("button", { name: "Save mine over it" }));
    expect(puts.length).toBe(1); // asks first
    await userEvent.click(screen.getByRole("button", { name: "Save mine" }));
    await waitFor(() => expect(puts.length).toBe(2));
    expect(puts[1]).toEqual({ version: "v2", title: "Patch Tuesday mine" });
  });

  it("Load the saved one shows the other person's text after asking", async () => {
    const qc = await open();
    await userEvent.type(await screen.findByLabelText("Checklist name"), " mine");
    live = row("v2", "Theirs");
    await act(async () => { await qc.invalidateQueries(); });
    await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
    await screen.findByText(/changed by someone else/);
    await userEvent.click(await screen.findByRole("button", { name: "Load the saved one" }));
    await userEvent.click(screen.getByRole("button", { name: "Load it" }));
    await waitFor(() => expect((screen.getByLabelText("Checklist name") as HTMLInputElement).value).toBe("Theirs"));
  });

  it("the buttons wait for the saved copy to be read again, so Load never loads the old one", async () => {
    await open();
    await userEvent.type(await screen.findByLabelText("Checklist name"), " mine");
    live = row("v2", "Theirs");
    let release!: () => void;
    listGate = new Promise<void>(r => { release = r; });
    await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
    await screen.findByText(/Reading the saved copy/);
    expect(screen.queryByRole("button", { name: "Load the saved one" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Save mine over it" })).toBeNull();
    release();
    await userEvent.click(await screen.findByRole("button", { name: "Load the saved one" }));
    await userEvent.click(screen.getByRole("button", { name: "Load it" }));
    await waitFor(() => expect((screen.getByLabelText("Checklist name") as HTMLInputElement).value).toBe("Theirs"));
  });

  it("a saved copy that cannot be read says so, offers to try again and never loads the old one", async () => {
    await open();
    await userEvent.type(await screen.findByLabelText("Checklist name"), " mine");
    live = row("v2", "Theirs");
    listFails = true;
    await userEvent.click(screen.getByRole("button", { name: "Save checklist" }));
    await screen.findByText(/could not be read/);
    expect(screen.queryByRole("button", { name: "Load the saved one" })).toBeNull();
    expect((screen.getByLabelText("Checklist name") as HTMLInputElement).value).toBe("Patch Tuesday mine");
    listFails = false;
    await userEvent.click(screen.getByRole("button", { name: "Try again" }));
    await userEvent.click(await screen.findByRole("button", { name: "Load the saved one" }));
  });

  it("a checklist deleted by someone else keeps the typed text on screen and cannot be saved", async () => {
    const qc = await open();
    await userEvent.type(await screen.findByLabelText("Checklist name"), " mine");
    live = null;
    await act(async () => { await qc.invalidateQueries(); });
    expect(await screen.findByText("This was deleted by someone else. Your text is still here, copy it if you need it.")).toBeTruthy();
    expect((screen.getByLabelText("Checklist name") as HTMLInputElement).value).toBe("Patch Tuesday mine");
    expect((screen.getByRole("button", { name: "Save checklist" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("New after looking at one starts empty, not from the one last seen", async () => {
    await open();
    await screen.findByLabelText("Checklist name");
    await userEvent.click(screen.getByRole("button", { name: /^New$/ }));
    await waitFor(() => expect((screen.getByLabelText("Checklist name") as HTMLInputElement).value).toBe(""));
  });
});
