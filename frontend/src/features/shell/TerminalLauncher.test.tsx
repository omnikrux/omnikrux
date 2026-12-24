import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import TerminalLauncher from "./TerminalLauncher";
import { getTermWin, setTermWin } from "./terminalWin";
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

// A stand-in for the open assistant window: a dialog in the bottom right corner of a 1600 x 900 screen.
const assistantOpen = (left: number, top = 300) => {
  Object.assign(window, { innerWidth: 1600, innerHeight: 900 });
  const el = document.createElement("section");
  el.setAttribute("aria-label", "OmniKrux assistant");
  el.getBoundingClientRect = () => ({ left, top, right: 1580, bottom: 880, width: 1580 - left, height: 880 - top }) as DOMRect;
  document.body.append(el);
  return el;
};
const draw = () => render(<QueryClientProvider client={new QueryClient()}><TerminalLauncher app={{ id: "agents" } as HubApp} onRetry={() => {}} /></QueryClientProvider>);

it("keeps the pill out from behind the open assistant window: to its left, or above it when there is no room", async () => {
  vi.spyOn(HTMLElement.prototype, "offsetWidth", "get").mockReturnValue(60);
  const win = assistantOpen(1100);
  setTermWin({ where: "window", mode: "min" });
  const { unmount } = draw();
  const pill = await screen.findByRole("button", { name: /Open the agent terminal window/ });
  await waitFor(() => expect(pill.style.right).toBe("508px")); // 1600 - 1100 + 8
  unmount(); win.remove();
  const wide = assistantOpen(40); // no room on its left
  const { unmount: unmount2 } = draw();
  const again = await screen.findByRole("button", { name: /Open the agent terminal window/ });
  await waitFor(() => expect(again.style.bottom).toBe("608px")); // 900 - 300 + 8: above the window
  wide.remove();
  unmount2();
  const full = assistantOpen(70, 64); // a full screen assistant: no room on the left, and above it is the top bar
  const { unmount: unmount3 } = draw();
  const stay = await screen.findByRole("button", { name: /Open the agent terminal window/ });
  await new Promise((r) => setTimeout(r, 100));
  expect([stay.style.right, stay.style.bottom]).toEqual(["", ""]);
  full.remove(); unmount3();
  const edge = document.createElement("div"); // the page area starts after the side menu
  edge.setAttribute("data-assistant-bounds", ""); edge.getBoundingClientRect = () => ({ left: 88 }) as DOMRect; document.body.append(edge);
  const dragged = assistantOpen(88, 300); // dragged to the page area's left edge: those 88 px are the side menu
  draw();
  const clear = await screen.findByRole("button", { name: /Open the agent terminal window/ });
  await new Promise((r) => setTimeout(r, 100));
  expect(clear.style.right).toBe("");
  dragged.remove(); edge.remove(); vi.restoreAllMocks();
});

it("opens the window beside the open assistant the first time, and never moves a place the person chose", async () => {
  const win = assistantOpen(1100);
  setTermWin({ where: "window", mode: "normal" });
  const { unmount } = draw();
  await waitFor(() => expect(getTermWin().x).toBe(188), { timeout: 4000 }); // 1100 - 12 - 900
  unmount();
  setTermWin({ where: "window", mode: "normal", x: 300, y: 100, w: 700, h: 400 });
  draw();
  await new Promise((r) => setTimeout(r, 300)); // long enough for the window to be ready and the place to be checked
  expect(getTermWin().x).toBe(300);
  win.remove();
}, 20000); // the terminal's own chunk loads first
