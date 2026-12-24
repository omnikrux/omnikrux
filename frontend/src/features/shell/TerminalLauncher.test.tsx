import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import TerminalLauncher from "./TerminalLauncher";
import { setTermWin } from "./terminalWin";
import type { HubApp } from "./hubApps";

vi.mock("../../api/http", () => ({ getJson: vi.fn(async () => ({ shell: "ready", mine: true, sessions: [{}, {}] })) }));

afterEach(() => { cleanup(); setTermWin({ where: "page", mode: "normal" }); });

it("is a compact pill: the number only, the full name for the ear and as a tooltip, and it tells the page its width", async () => {
  setTermWin({ where: "window", mode: "min" });
  const { unmount } = render(<QueryClientProvider client={new QueryClient()}><TerminalLauncher app={{ id: "agents" } as HubApp} onRetry={() => {}} /></QueryClientProvider>);
  const pill = await screen.findByRole("button", { name: "Open the agent terminal window, 2 terminals" });
  expect(pill.textContent).toBe("2");
  expect(pill.title).toBe("Agent terminal");
  expect(document.documentElement.style.getPropertyValue("--okx-term-pill")).toBe("8px"); // jsdom has no width: the gap alone
  unmount();
  expect(document.documentElement.style.getPropertyValue("--okx-term-pill")).toBe("");
});
