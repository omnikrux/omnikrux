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
