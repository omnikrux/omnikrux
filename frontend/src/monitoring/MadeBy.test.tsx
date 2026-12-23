import { afterEach, describe, expect, it, vi } from "vitest";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, render, screen } from "@testing-library/react";
import { MadeBy } from "./MadeBy";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

function show(body: object) {
  vi.stubGlobal("fetch", vi.fn(async () => new Response(JSON.stringify(body), { status: 200, headers: { "content-type": "application/json" } })));
  render(<QueryClientProvider client={new QueryClient()}><MadeBy kind="rule" id="r1" /></QueryClientProvider>);
}

describe("Created by", () => {
  it("names the person who made it", async () => {
    show({ made_by: "Ada Lovelace", made_at: "2026-12-01T10:00:00Z" });
    expect(await screen.findByText(/^Created by Ada Lovelace, /)).toBeTruthy();
  });

  it("says OmniKrux made it when no person did", async () => {
    show({ made_by: null, made_at: "2026-12-01T10:00:00Z", automatic: true });
    expect(await screen.findByText("Made by OmniKrux automatically")).toBeTruthy();
  });

  it("shows nothing for an older thing, never a guess", async () => {
    show({ made_by: null, made_at: null });
    await new Promise((r) => setTimeout(r, 50));
    expect(screen.queryByText(/Created by/)).toBeNull();
  });
});
