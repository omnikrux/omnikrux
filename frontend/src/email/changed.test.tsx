import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { EmailSettings } from "./EmailSettings";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function setup(options: { gone?: boolean } = {}) {
  let live: { id: number; name: string; shortcut: string; body: string; version: string }[] = [{ id: 1, name: "Thanks", shortcut: "/ty", body: "Thank you", version: "v1" }];
  const puts: { version: string; body: string }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const json = (b: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", json: async () => b, text: async () => JSON.stringify(b) }) as Response;
    if (init?.method === "PUT" && url.endsWith("/templates/1")) {
      const b = JSON.parse(String(init.body));
      puts.push({ version: b.version, body: b.body });
      if (!live.length) return json({ detail: "That template is not there." }, 404);
      return puts.length === 1 && !options.gone ? json({ detail: { code: "changed", message: "This was changed by someone else since you opened it." } }, 409) : json({});
    }
    return json(url.endsWith("/templates") ? { templates: live } : url.endsWith("/accounts") ? { accounts: [] } : {});
  }));
  const qc = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(<QueryClientProvider client={qc}><EmailSettings /></QueryClientProvider>);
  return { qc, puts, set: (v: typeof live) => { live = v; } };
}

it("a template changed by someone else: the stamp stays, the text stays, both choices ask first", async () => {
  const { qc, puts, set } = setup();
  fireEvent.click(await screen.findByRole("button", { name: "Edit Thanks" }));
  const text = await screen.findByLabelText("Template text");
  fireEvent.change(text, { target: { value: "Mine" } });
  set([{ id: 1, name: "Thanks", shortcut: "/ty", body: "Theirs", version: "v2" }]);
  await act(async () => { await qc.invalidateQueries({ queryKey: ["email", "templates"] }); });
  expect((screen.getByLabelText("Template text") as HTMLTextAreaElement).value).toBe("Mine");
  fireEvent.click(screen.getByRole("button", { name: "Save template" }));
  const notice = await screen.findByText(/changed by someone else/);
  expect(puts).toEqual([{ version: "v1", body: "Mine" }]);
  expect(document.activeElement).toBe(notice.closest("[role=alert]"));
  fireEvent.click(await screen.findByRole("button", { name: "Save mine over it" }));
  expect(puts.length).toBe(1);
  fireEvent.click(screen.getByRole("button", { name: "Save mine" }));
  await waitFor(() => expect(puts.length).toBe(2));
  expect(puts[1]).toEqual({ version: "v2", body: "Mine" });
});

it("Load the saved one puts the other person's text in the form after asking", async () => {
  const { qc, set } = setup();
  fireEvent.click(await screen.findByRole("button", { name: "Edit Thanks" }));
  fireEvent.change(await screen.findByLabelText("Template text"), { target: { value: "Mine" } });
  set([{ id: 1, name: "Thanks", shortcut: "/ty", body: "Theirs", version: "v2" }]);
  await act(async () => { await qc.invalidateQueries({ queryKey: ["email", "templates"] }); });
  fireEvent.click(screen.getByRole("button", { name: "Save template" }));
  await screen.findByText(/changed by someone else/);
  fireEvent.click(await screen.findByRole("button", { name: "Load the saved one" }));
  fireEvent.click(screen.getByRole("button", { name: "Load it" }));
  await waitFor(() => expect((screen.getByLabelText("Template text") as HTMLTextAreaElement).value).toBe("Theirs"));
});

it("a template deleted by someone else keeps the typed text and cannot be saved", async () => {
  const { qc, set } = setup();
  fireEvent.click(await screen.findByRole("button", { name: "Edit Thanks" }));
  fireEvent.change(await screen.findByLabelText("Template text"), { target: { value: "Mine" } });
  set([]);
  await act(async () => { await qc.invalidateQueries({ queryKey: ["email", "templates"] }); });
  expect(await screen.findByText("This was deleted by someone else. Your text is still here, copy it if you need it.")).toBeTruthy();
  expect((screen.getByLabelText("Template text") as HTMLTextAreaElement).value).toBe("Mine");
});

it("a signature changed by someone else: Save mine sends the live stamp, Load shows their text", async () => {
  let sig = { text: "Best", version: "v1" };
  const puts: { text: string; version: string }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const json = (b: unknown, status = 200) => ({ ok: status < 400, status, statusText: "", json: async () => b, text: async () => JSON.stringify(b) }) as Response;
    if (url.endsWith("/signatures/a1") && init?.method === "PUT") {
      const b = JSON.parse(String(init.body));
      puts.push(b);
      return puts.length === 1 ? json({ detail: { code: "changed", message: "This was changed by someone else since you opened it." } }, 409) : json({ text: b.text, version: "v3" });
    }
    if (url.endsWith("/signatures/a1")) return json(sig);
    if (url.endsWith("/accounts")) return json({ accounts: [{ id: "a1", provider: "imap", address: "me@x.test", name: "me", state: "connected", needs: [], missing: [], folders: [], status: { phase: "done", updated_at: null, stale: false, problem: null } }] });
    return json(url.endsWith("/templates") ? { templates: [] } : {});
  }));
  render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><EmailSettings /></QueryClientProvider>);
  fireEvent.change(await screen.findByDisplayValue("Best"), { target: { value: "Mine" } });
  sig = { text: "Theirs", version: "v2" };
  fireEvent.click(screen.getByRole("button", { name: "Save signature for me@x.test" }));
  await screen.findByText(/changed by someone else/);
  fireEvent.click(await screen.findByRole("button", { name: "Save mine over it" }));
  fireEvent.click(screen.getByRole("button", { name: "Save mine" }));
  await waitFor(() => expect(puts.length).toBe(2));
  expect(puts[1]).toEqual({ text: "Mine", version: "v2" });
}, 20000);
