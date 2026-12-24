import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, expect, it, vi } from "vitest";
import { SignedIn } from "../../api/session";
import { NoteBox } from "./DayNotes";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

it("a day note changed by someone else keeps the typed words, Save mine sends the live stamp", async () => {
  let note = { text: "Mine start", version: "v1" };
  const puts: { text: string; version?: string }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => {
    const json = (b: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", json: async () => b, text: async () => JSON.stringify(b) }) as Response;
    if (init?.method === "PUT") {
      const b = JSON.parse(String(init.body));
      puts.push(b);
      return puts.length === 1 ? json({ detail: { code: "changed", message: "This was changed by someone else since you opened it." } }, 409) : json({ text: b.text, version: "v3" });
    }
    return json(note);
  }));
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><NoteBox kind="day" noteKey="2026-12-23" label="Note" hint="Private" /></QueryClientProvider>);
  const box = await screen.findByDisplayValue("Mine start");
  fireEvent.change(box, { target: { value: "Mine typed" } });
  note = { text: "Theirs", version: "v2" };
  fireEvent.click(screen.getByRole("button", { name: "Save note" }));
  await screen.findByText(/changed by someone else/);
  expect(puts[0]).toMatchObject({ text: "Mine typed", version: "v1" });
  expect((screen.getByRole("textbox") as HTMLTextAreaElement).value).toBe("Mine typed");
  fireEvent.click(await screen.findByRole("button", { name: "Save mine over it" }));
  fireEvent.click(screen.getByRole("button", { name: "Save mine" }));
  await waitFor(() => expect(puts.length).toBe(2));
  expect(puts[1]).toMatchObject({ text: "Mine typed", version: "v2" });
});

it("a note that could not be saved is still there after the box is closed and opened again", async () => {
  const json = (b: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", json: async () => b, text: async () => JSON.stringify(b) }) as Response;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => (init?.method === "PUT" ? json({ detail: { code: "server_down", message: "The server is down." } }, 500) : json({ text: "Stored", version: "v1" }))));
  const view = () => <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><NoteBox kind="day" noteKey="2026-12-24" label="Note" hint="Private" /></QueryClientProvider>;
  const first = render(view());
  fireEvent.change(await screen.findByDisplayValue("Stored"), { target: { value: "Long words typed" } });
  fireEvent.blur(screen.getByRole("textbox"));
  await screen.findByText(/server is down/i);
  first.unmount();
  render(view());
  expect(((await screen.findByRole("textbox")) as HTMLTextAreaElement).value).toBe("Long words typed");
  await waitFor(() => expect((screen.getByRole("button", { name: "Save note" }) as HTMLButtonElement).disabled).toBe(false));
});

it("words that could not be saved by one person are not shown to the next person in the tab", async () => {
  const json = (b: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", json: async () => b, text: async () => JSON.stringify(b) }) as Response;
  vi.stubGlobal("fetch", vi.fn(async (_url: string, init?: RequestInit) => (init?.method === "PUT" ? json({ detail: { code: "server_down", message: "The server is down." } }, 500) : json({ text: "Stored", version: "v1" }))));
  const person = (id: string) => ({ id, kind: "user" as const, name: id, email: null, method: "password" as const, actor: id });
  const view = (id: string) => <SignedIn.Provider value={person(id)}><QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><NoteBox kind="day" noteKey="2026-12-27" label="Note" hint="Private" /></QueryClientProvider></SignedIn.Provider>;
  const first = render(view("a"));
  fireEvent.change(await screen.findByDisplayValue("Stored"), { target: { value: "A private words" } });
  fireEvent.blur(screen.getByRole("textbox"));
  await screen.findByText(/server is down/i);
  first.unmount();
  render(view("b"));
  expect(await screen.findByDisplayValue("Stored")).toBeTruthy();
  expect(screen.queryByDisplayValue("A private words")).toBeNull();
});

