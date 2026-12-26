import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LinkOut } from "../api/client";
import { BoardLinks } from "./BoardLinks";
import { PhoneLink } from "./PhoneLink";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const link = (over: Partial<LinkOut>): LinkOut => ({ id: "f1", kind: "feed", parts: ["tasks", "oncall", "daysoff", "team"], title: "", ends_at: null, created_at: "2026-12-01T09:00:00Z", last_used_at: null, ...over });

/** A fake Calendar and hub: the links list, the hub switch, and every POST and DELETE kept for checks. */
function serve(state: { on: boolean; feed?: LinkOut | null; boards?: LinkOut[] | null; hubFails?: boolean }) {
  const sent: { method: string; url: string; body?: unknown }[] = [];
  const answer = (v: unknown, status = 200) => ({ ok: status < 400, status, json: async () => v, text: async () => JSON.stringify(v) }) as Response;
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (url.endsWith("/api/hub/open-links")) return state.hubFails ? answer({ detail: "Not Found" }, 404) : answer({ on: state.on, address: "https://okx.example.test/" });
    if (method === "POST") {
      const body = JSON.parse(String(init!.body));
      sent.push({ method, url, body });
      const made = body.kind === "feed" ? link({ id: "f2", parts: body.parts }) : link({ id: `b${sent.length}`, kind: "board", title: body.title, ends_at: "2027-01-25T09:00:00Z" });
      if (body.kind === "feed") state.feed = made; else state.boards = [...(state.boards ?? []), made];
      return answer({ ...made, secret: "S3cr3t" });
    }
    if (method === "DELETE") {
      sent.push({ method, url });
      const id = url.split("/").pop();
      if (state.feed?.id === id) state.feed = null;
      state.boards = state.boards?.filter(b => b.id !== id) ?? null;
      return answer(null, 204);
    }
    return answer({ feed: state.feed ?? null, boards: state.boards === undefined ? null : state.boards });
  }));
  return sent;
}
const show = (ui: React.ReactNode) => render(<QueryClientProvider client={new QueryClient()}>{ui}</QueryClientProvider>);

describe("On your phone", () => {
  it("says links are off and offers no way to make one", async () => {
    serve({ on: false });
    show(<PhoneLink />);
    expect(await screen.findByText(/Links without sign-in are turned off/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Make link" })).toBeNull();
    expect(screen.queryByRole("checkbox")).toBeNull();
  });

  it("treats an older hub without the switch as off", async () => {
    serve({ on: true, hubFails: true });
    show(<PhoneLink />);
    expect(await screen.findByText(/Could not read whether links without sign-in are allowed/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Make link" })).toBeNull();
  });

  it("makes a link with the chosen parts and shows the address once", { timeout: 15_000 }, async () => {
    const sent = serve({ on: true });
    show(<PhoneLink />);
    await userEvent.click(await screen.findByRole("checkbox", { name: /The Team calendar/ }));
    await userEvent.click(screen.getByRole("button", { name: "Make link" }));
    const box = await screen.findByLabelText(/Your calendar address/);
    expect((box as HTMLInputElement).value).toBe("https://okx.example.test/calendar-feed/S3cr3t.ics");
    expect(sent[0].body).toEqual({ kind: "feed", parts: ["tasks", "oncall", "daysoff"] });
    expect(screen.getByText("How to add it to a phone")).toBeTruthy();
    expect(await screen.findByText(/No phone has read it yet/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Replace link" })).toBeTruthy();
  });

  it("will not make a link that shows nothing", async () => {
    serve({ on: true });
    show(<PhoneLink />);
    for (const name of [/open tasks/, /on-call/, /days off/, /Team calendar/]) await userEvent.click(await screen.findByRole("checkbox", { name }));
    expect((screen.getByRole("button", { name: "Make link" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByText("Choose at least one thing to show.")).toBeTruthy();
  });

  it("removes the link even while links are off, and shows when a phone last read it", async () => {
    const sent = serve({ on: false, feed: link({ last_used_at: "2026-12-20T08:00:00Z" }) });
    show(<PhoneLink />);
    expect(await screen.findByText(/A phone last read it on/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Replace link" })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Remove link" }));
    await waitFor(() => expect(sent[0]).toMatchObject({ method: "DELETE", url: "/api/calendar/links/f1" }));
    await waitFor(() => expect(screen.queryByRole("button", { name: "Remove link" })).toBeNull());
  });
});

describe("Share the board", () => {
  it("is not there for someone who is not a Calendar Admin", async () => {
    serve({ on: true, boards: null });
    const { container } = show(<BoardLinks />);
    await new Promise(r => setTimeout(r, 30));
    expect(container.textContent).toBe("");
  });

  it("makes a board link, lists it and removes it", { timeout: 15_000 }, async () => {
    const sent = serve({ on: true, boards: [] });
    show(<BoardLinks />);
    const make = await screen.findByRole("button", { name: "Make board link" });
    expect((make as HTMLButtonElement).disabled).toBe(true);
    await userEvent.type(screen.getByLabelText(/Who it is for/), "Platform status");
    const days = screen.getByLabelText(/Ends after/);
    await userEvent.clear(days);
    await userEvent.type(days, "400");
    expect((make as HTMLButtonElement).disabled).toBe(true);
    await userEvent.clear(days);
    await userEvent.type(days, "14");
    await userEvent.click(make);
    expect(sent[0].body).toEqual({ kind: "board", title: "Platform status", days: 14 });
    expect(((await screen.findByLabelText(/Address for Platform status/)) as HTMLInputElement).value).toBe("https://okx.example.test/shared-board/S3cr3t");
    const row = (await screen.findByRole("cell", { name: "Platform status" })).closest("tr")!;
    expect(within(row).getByText("Not yet")).toBeTruthy();
    await userEvent.click(within(row).getByRole("button", { name: "Remove Platform status" }));
    await waitFor(() => expect(screen.queryByRole("cell", { name: "Platform status" })).toBeNull());
  });

  it("stops at ten links", async () => {
    serve({ on: true, boards: Array.from({ length: 10 }, (_, i) => link({ id: `b${i}`, kind: "board", title: `Team ${i}`, ends_at: "2027-01-01T00:00:00Z" })) });
    show(<BoardLinks />);
    expect(await screen.findByText(/There are 10 board links/)).toBeTruthy();
    await userEvent.type(screen.getByLabelText(/Who it is for/), "One more");
    expect((screen.getByRole("button", { name: "Make board link" }) as HTMLButtonElement).disabled).toBe(true);
  });

  it("keeps the list but hides the form while links are off", async () => {
    serve({ on: false, boards: [link({ id: "b1", kind: "board", title: "Old share", ends_at: "2027-01-01T00:00:00Z" })] });
    show(<BoardLinks />);
    expect(await screen.findByRole("cell", { name: "Old share" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Make board link" })).toBeNull();
    expect(screen.getByText(/Links without sign-in are turned off/)).toBeTruthy();
  });
});
