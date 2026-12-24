import { afterEach, expect, it, vi } from "vitest";
import { api, EmailError, words } from "./api";

afterEach(() => vi.unstubAllGlobals());

it("a 200 answer that is not JSON becomes an EmailError with a plain sentence", async () => {
  vi.stubGlobal("fetch", vi.fn(async () => new Response("<html>proxy page</html>", { status: 200 })));
  const err = await api.templates().catch((e: unknown) => e);
  expect(err).toBeInstanceOf(EmailError);
  expect(words(err)).toMatch(/could not be read/);
  expect(words(err)).not.toMatch(/Unexpected|<html>/);
});

it("words shows only EmailError messages", () => {
  expect(words(new Error("Unexpected token"), "Fallback.")).toBe("Fallback.");
  expect(words(new EmailError(500, "x", "Plain words."))).toBe("Plain words.");
});

it("a thread's message ids are sent one by one: a folder name may hold a comma", async () => {
  const fetch = vi.fn(async () => new Response("{}", { status: 200, headers: { "Content-Type": "application/json" } }));
  vi.stubGlobal("fetch", fetch);
  await api.thread("a", "t", { ids: ["Invoices, 2026|1", "INBOX|2"] });
  const url = new URL((fetch.mock.calls[0] as unknown as [string])[0], "http://x");
  expect(url.searchParams.getAll("ids")).toEqual(["Invoices, 2026|1", "INBOX|2"]);
});
