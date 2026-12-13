import { afterEach, describe, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import EmailApp from "./EmailApp";
import { installFakeEmailApi } from "./test/fakeEmailApi";
import { grantsFixture } from "../test/grants";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });
const show = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><EmailApp onOpenSettings={vi.fn()} /></QueryClientProvider>);

describe("EmailApp access", () => {
  // OmniKrux's own admin has no role on Email either: the hub would answer 403.
  it.each([[[]], [[{ app: "omnikrux", role: "admin" as const, scope: {} }]]])("says there is no access, offers no Write and asks for nothing: %j", (grants) => {
    const fetched = vi.fn();
    vi.stubGlobal("fetch", fetched);
    grantsFixture.current = grants;
    show();
    expect(screen.getByRole("heading", { name: "No access to Email yet" })).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Write" })).toBeNull();
    expect(fetched).not.toHaveBeenCalled();
  });

  it("opens for a Viewer on Email", async () => {
    installFakeEmailApi({});
    grantsFixture.current = [{ app: "email", role: "viewer", scope: {} }];
    show();
    expect(await screen.findByRole("navigation", { name: "Folders" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "No access to Email yet" })).toBeNull();
  });
});
