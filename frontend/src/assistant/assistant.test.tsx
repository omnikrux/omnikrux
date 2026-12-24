import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { act, cleanup, fireEvent, render, renderHook, screen, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { get, put, setWin, useAssistantContext, useProposals, type Proposal } from "../features/shell/assistant";
import { useContext_ } from "./ctx";
import { chip } from "./chip";
import Frame, { fit, MIN_H, MIN_W, resized } from "./Frame";
import Launcher from "./Launcher";
import { FloatWindow } from "../features/shell/FloatWindow";
import { parseHash } from "../route";

let status: { configured: boolean } | Error = { configured: true };
let admin = true;
const one = { id: "p1", app: "kubernetes", kind: "x", title: "Scale" };
let waiting: unknown[] = [one];
vi.mock("../api/http", () => ({ HttpError: class extends Error {}, getJson: vi.fn(async (url: string) => {
  if (url.endsWith("/status")) { if (status instanceof Error) throw status; return status; }
  return { proposals: waiting };
}) }));
vi.mock("../api/session", () => ({ useMe: () => ({ data: { grants: [] } }) }));
vi.mock("../api/useCan", () => ({ canDo: () => admin }));
vi.mock("./Body", () => ({ default: () => <input aria-label="typed here" /> }));
vi.mock("../features/shell/apps", () => ({ appName: (id: string) => id }));

const reset = () => { put({ base: null, detail: null, proposals: [], win: { mode: "min" }, hold: false }); localStorage.clear(); location.hash = ""; };
beforeEach(() => { reset(); status = { configured: true }; admin = true; waiting = [one]; });
afterEach(() => { cleanup(); reset(); });

const pr = (id: string, app: string, ref?: Proposal["ref"]): Proposal => ({ id, app, kind: "k", title: id, ref });
const wrap = ({ children }: { children: React.ReactNode }) => <QueryClientProvider client={new QueryClient()}>{children}</QueryClientProvider>;
const launcher = () => render(<Launcher app="kubernetes" page="Workloads" />, { wrapper: wrap });

it("joins the shell page with the app's detail, caps the selection at 20 and clears on unmount", () => {
  put({ base: { app: "kubernetes", page: "Workloads" } });
  const rows = Array.from({ length: 30 }, (_, i) => ({ name: `p${i}` }));
  const { unmount } = renderHook(() => { useAssistantContext({ app: "kubernetes", selection: rows, ref: { kind: "Deployment", name: "web" } }); return useContext_(); });
  const c = get("detail")!;
  expect(c.ref?.name).toBe("web");
  unmount();
  expect(get("detail")).toBeNull();
  put({ detail: { app: "kubernetes", selection: rows } });
  const { result } = renderHook(() => useContext_());
  expect(result.current?.selection).toHaveLength(20);
  expect(result.current?.page).toBe("Workloads");
  act(() => put({ detail: { app: "email" } }));
  expect(result.current).toEqual({ app: "kubernetes", page: "Workloads" });
});

it("filters proposals by app and by every field of the ref", () => {
  put({ proposals: [pr("a", "kubernetes", { name: "web" }), pr("b", "kubernetes", { name: "db" }), pr("c", "email")] });
  expect(renderHook(() => useProposals("kubernetes")).result.current.map(p => p.id)).toEqual(["a", "b"]);
  expect(renderHook(() => useProposals("kubernetes", { name: "web" })).result.current.map(p => p.id)).toEqual(["a"]);
});

it("keeps the window inside the browser, never fully off screen, never below the minimum", () => {
  expect(fit({ x: -900, y: -50, w: 100, h: 100 }, 1000, 800)).toMatchObject({ w: MIN_W, h: MIN_H, y: 0 });
  const off = fit({ x: 5000, y: 5000, w: 420, h: 620 }, 1000, 800);
  expect(off.x).toBeLessThan(1000);
  expect(off.y).toBeLessThan(800);
  expect(resized("nw", { x: 100, y: 100, w: 400, h: 400 }, 300, 300)).toEqual({ x: 160, y: 140, w: MIN_W, h: MIN_H });
});

it("describes what is in view", () => {
  expect(chip({ app: "kubernetes", page: "Workloads", ref: { kind: "Deployment", name: "web" }, selection: [{}, {}] }, "Kubernetes")).toContain("2 selected");
});

it("routes #/settings/assistant", () => {
  expect(parseHash("#/settings/assistant")).toMatchObject({ settingsTab: "assistant" });
});

it("shows admins 'Set up the OmniKrux assistant' when nothing is configured, others nothing", async () => {
  status = { configured: false }; waiting = [];
  launcher();
  expect(await screen.findByRole("button", { name: "Set up the OmniKrux assistant" })).toBeTruthy();
  cleanup();
  admin = false;
  launcher();
  await waitFor(() => expect(get("base")).not.toBeNull());
  expect(screen.queryByRole("button")).toBeNull();
});

it("sends an admin to the setup page when Alt+A or the palette asks before a provider exists", async () => {
  status = { configured: false }; waiting = [];
  launcher();
  await screen.findByRole("button", { name: "Set up the OmniKrux assistant" });
  location.hash = "";
  act(() => { window.dispatchEvent(new CustomEvent("omnikrux:assistant", { detail: "open" })); });
  expect(location.hash).toBe("#/settings/assistant");
  cleanup();
  admin = false; location.hash = "";
  launcher();
  await waitFor(() => expect(get("base")).not.toBeNull());
  act(() => { window.dispatchEvent(new CustomEvent("omnikrux:assistant", { detail: "open" })); });
  expect(location.hash).toBe("");
});

it("opens and minimizes on the event, counts proposals on the pill", async () => {
  launcher();
  const pill = await screen.findByRole("button", { name: /Open the OmniKrux assistant/ });
  await screen.findByRole("status");
  fireEvent.click(pill);
  expect(get("win").mode).toBe("normal");
  act(() => { window.dispatchEvent(new CustomEvent("omnikrux:assistant", { detail: "toggle" })); });
  expect(get("win").mode).toBe("min");
  act(() => { window.dispatchEvent(new CustomEvent("omnikrux:assistant", { detail: "open" })); });
  expect(get("win").mode).toBe("normal");
});

it("keeps what is inside when minimized, so typed text and a running answer survive", async () => {
  launcher();
  fireEvent.click(await screen.findByRole("button", { name: /Open the OmniKrux assistant/ }));
  const box = await screen.findByLabelText("typed here") as HTMLInputElement;
  fireEvent.change(box, { target: { value: "half a question" } });
  fireEvent.click(screen.getByRole("button", { name: "Minimize to the pill" }));
  expect(screen.queryByRole("dialog", { name: "OmniKrux assistant" })).toBeNull(); // hidden
  fireEvent.click(screen.getByRole("button", { name: /Open the OmniKrux assistant/ }));
  expect(screen.getByLabelText("typed here")).toBe(box);
  expect(box.value).toBe("half a question");
});

it("waits as the pill while a dialog is open and opens on #/assistant", async () => {
  launcher();
  await screen.findByRole("button", { name: /Open the OmniKrux assistant/ });
  act(() => { location.hash = "#/assistant/p1"; window.dispatchEvent(new HashChangeEvent("hashchange")); });
  expect(get("win").mode).toBe("normal");
  expect(location.hash).toBe("");
  const dlg = document.createElement("div");
  dlg.setAttribute("aria-modal", "true");
  document.body.append(dlg);
  await waitFor(() => expect(get("hold")).toBe(true));
  dlg.remove();
  await waitFor(() => expect(get("hold")).toBe(false));
  setWin({ mode: "min" });
});

it("frame: double click toggles fullscreen, arrows move 16 px, Esc returns focus to the page", () => {
  document.body.insertAdjacentHTML("beforeend", '<main data-page-keys tabindex="-1"></main>');
  setWin({ mode: "normal", x: 100, y: 100, w: 420, h: 500 });
  render(<Frame phone={false} />);
  const bar = screen.getByLabelText(/OmniKrux assistant window/);
  fireEvent.doubleClick(bar);
  expect(get("win").mode).toBe("full");
  fireEvent.doubleClick(bar);
  expect(get("win").mode).toBe("normal");
  bar.focus();
  fireEvent.keyDown(bar, { key: "ArrowRight" });
  fireEvent.keyDown(bar, { key: "ArrowDown" });
  expect(get("win")).toMatchObject({ x: 116, y: 116 });
  fireEvent.keyDown(bar, { key: "Escape" });
  expect(document.activeElement).toBe(document.querySelector("main"));
  document.querySelector("main")?.remove();
});

it("keeps the window mounted, hidden, while a dialog is open", async () => {
  setWin({ mode: "normal" });
  launcher();
  const win = await screen.findByRole("dialog", { name: "OmniKrux assistant" });
  const dlg = document.createElement("div");
  dlg.setAttribute("aria-modal", "true");
  document.body.append(dlg);
  await waitFor(() => expect(get("hold")).toBe(true));
  expect(win.isConnected).toBe(true);
  expect(win.hidden).toBe(true);
  dlg.remove();
  await waitFor(() => expect(win.hidden).toBe(false));
  setWin({ mode: "min" });
});

it("shows a person who cannot set it up no pill, and the sentence where they look for the assistant", async () => {
  status = { configured: false }; admin = false; waiting = [];
  launcher();
  expect(screen.queryByText("The assistant is not set up. Ask an admin.")).toBeNull();
  // the key is pressed until the status answer is in
  await waitFor(() => { window.dispatchEvent(new CustomEvent("omnikrux:assistant", { detail: "toggle" })); expect(screen.getByText("The assistant is not set up. Ask an admin.")).toBeTruthy(); });
  expect(screen.queryByRole("button")).toBeNull();
});

it("shows no raw ids in the chip and starts a new window below the page header", () => {
  expect(chip({ app: "monitoring", page: "dashboard", ref: { kind: "dashboard", id: "ready:430cd0b5:nodes" } }, "Monitoring")).toBe("Monitoring, dashboard: dashboard");
  expect(chip({ app: "kubernetes", ref: { kind: "Pod", name: "crasher" } }, "Kubernetes")).toBe("Kubernetes: Pod crasher");
  expect(fit({}, 1280, 800).y).toBeGreaterThanOrEqual(72);
});

import { differing } from "./Card";
it("a change card compares by position, and says where the change sits", () => {
  const top = "kind: Deployment\nmetadata:\n  name: coredns";
  const d = differing(`${top}\nspec:\n  replicas: 2`, `${top}\nspec:\n  replicas: 3`);
  expect([d.removed, d.added, d.at]).toEqual([["  replicas: 2"], ["  replicas: 3"], "spec"]);
  // a value equal to another line
  const two = (x: string) => `spec:\n  containers:\n  - name: web\n    image: ${x}\n  - name: db\n    image: b`;
  const e = differing(two("a"), two("b"));
  expect([e.removed, e.added, e.at]).toEqual([["    image: a"], ["    image: b"], "spec › containers › web"]);
  // a line added, a line removed
  expect(differing("a\nb", "a\nx\nb")).toMatchObject({ removed: [], added: ["x"] });
  expect(differing("a\nx\nb", "a\nb")).toMatchObject({ removed: ["x"], added: [] });
  // two changes far apart keep both, and the lines between stay out
  const far = differing("1\n2\n3\n4\n5", "1x\n2\n3\n4\n5x");
  expect([far.removed, far.added]).toEqual([["1", "5"], ["1x", "5x"]]);
  // identical, and a create
  expect(differing("same", "same")).toMatchObject({ removed: [], added: [] });
  expect(differing("", "a\nb")).toMatchObject({ removed: [], added: ["a", "b"] });
});

it("with no model and changes waiting, the pill counts them for anyone and opens the window; it stays after the last one is gone", async () => {
  status = { configured: false }; admin = false; waiting = [one, { ...one, id: "p2" }];
  launcher();
  const pill = await screen.findByRole("button", { name: /Open the OmniKrux assistant/ });
  expect((await screen.findByText("2 changes waiting"))).toBeTruthy();
  fireEvent.click(pill);
  expect(get("win").mode).toBe("normal");
  expect(await screen.findByRole("dialog", { name: "OmniKrux assistant" })).toBeTruthy();
  act(() => { put({ proposals: [] }); });
  expect(screen.getByRole("dialog", { name: "OmniKrux assistant" })).toBeTruthy();
});

it("with no model and nothing waiting, an admin is still sent to setup and a link to #/assistant shows no window", async () => {
  status = { configured: false }; waiting = [];
  launcher();
  await screen.findByRole("button", { name: "Set up the OmniKrux assistant" });
  expect(screen.queryByRole("dialog", { name: "OmniKrux assistant" })).toBeNull();
});

it("opens from #/assistant when no model is connected and a change waits", async () => {
  status = { configured: false }; admin = false; waiting = [one]; location.hash = "#/assistant";
  launcher();
  expect(await screen.findByRole("dialog", { name: "OmniKrux assistant" })).toBeTruthy();
});

it("gives focus back to the page when a focused window is minimised", () => {
  const win = (hidden: boolean) => <><button type="button">opener</button><FloatWindow win={{ mode: "normal" }} setWin={() => {}} limits={{ w: 400, h: 500, minW: 300, minH: 300 }} phone={false} label="W" title="W" closeLabel="Close" onMin={() => {}} onClose={() => {}} hidden={hidden}><input aria-label="inside" /></FloatWindow></>;
  const { rerender } = render(win(true));
  screen.getByRole("button", { name: "opener" }).focus();
  rerender(win(false));
  screen.getByRole("textbox", { name: "inside" }).focus();
  rerender(win(true));
  expect(document.activeElement).toBe(screen.getByRole("button", { name: "opener" }));
});

it("tells the page how wide its pill is, and takes it back when the pill goes", async () => {
  const room = () => document.documentElement.style.getPropertyValue("--okx-assist-pill");
  const { unmount } = launcher();
  await screen.findByRole("button", { name: /Open the OmniKrux assistant/ });
  expect(room()).toBe("8px"); // jsdom has no width: the gap alone
  unmount();
  expect(room()).toBe("");
});
