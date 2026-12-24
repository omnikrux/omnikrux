import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeWebSocket } from "../features/logs/fakeWebSocket";

const fake = vi.hoisted(() => {
  class FakeTerminal {
    static last: FakeTerminal;
    options = { fontSize: 13 }; cols = 80; rows = 24; written: string[] = []; resets = 0;
    constructor() { FakeTerminal.last = this; }
    loadAddon() {} open() {} focus() {} dispose() {}
    write(d: string) { this.written.push(d); }
    reset() { this.resets += 1; }
    onData() { return { dispose() {} }; }
    onResize() { return { dispose() {} }; }
    handler: ((e: KeyboardEvent) => boolean) | null = null; selection = "";
    attachCustomKeyEventHandler(h: (e: KeyboardEvent) => boolean) { this.handler = h; }
    getSelection() { return this.selection; }
    hasSelection() { return !!this.selection; }
    clearSelection() { this.selection = ""; }
  }
  return { FakeTerminal };
});
vi.mock("@xterm/xterm", () => ({ Terminal: fake.FakeTerminal }));
vi.mock("@xterm/addon-fit", () => ({ FitAddon: class { fit() {} } }));
vi.mock("@xterm/xterm/css/xterm.css", () => ({}));

import AgentsApp from "./AgentsApp";

const programs = (over: object[] = [{}]) => [
  { id: "codex", title: "Codex", installed: false, version: null, connected: false, ...over[0] },
];
let seq = 0;
const sess = (agent = "shell", number = 1, over: object = {}) => { seq += 1; return { id: `s${seq}`, agent, name: null, number, position: seq, started_at: "x", attached: true, ...over }; };
const base = { shell: "ready", owner: { name: "Ada" }, mine: true, agents: programs(), sessions: [] as ReturnType<typeof sess>[], programs: [] as object[] };
let status: (typeof base) | null = base, connectFails = false, replaces: string | null = null, programRefusal = false, claimError = false;
let calls: { method: string; url: string; body?: any }[] = [];

beforeEach(() => {
  fake.FakeTerminal.last = undefined as never;
  calls = []; status = { ...base, sessions: [] }; connectFails = false; replaces = null; programRefusal = false; claimError = false; seq = 0; sessionStorage.clear(); localStorage.clear();
  FakeWebSocket.instances = [];
  vi.stubGlobal("WebSocket", FakeWebSocket);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(init.body as string) : undefined });
    const json = (b: unknown, s = 200) => new Response(JSON.stringify(b), { status: s, headers: { "content-type": "application/json" } });
    if (url === "/api/agents/status") return status ? json(status) : json({ detail: { code: "down", message: "No" } }, 502);
    if (url === "/api/agents/claim" && claimError) return json({ detail: { code: "owned", message: "Somebody else took it." } }, 409);
    if (url === "/api/hub/my-tokens") return json({ id: "tk1", token: "okx_SECRET_TOKEN_VALUE_123" });
    if (url.endsWith("/connect") && connectFails) return json({ detail: { code: "x", message: "No" } }, 500);
    if (url.endsWith("/connect")) return json({ connected: true, replaces: replaces });
    if (url.endsWith("/install")) return json({ session: "s99" });
    if (url === "/api/agents/programs" && programRefusal) return json({ detail: { code: "claude_code_not_offered", message: "No" } }, 409);
    if (url === "/api/agents/programs") return json({ id: "abcd1234", name: "Top", command: "top", install: "" });
    if (url === "/api/agents/sessions" && method === "POST") { const agent = calls.at(-1)!.body.agent, n = sess(agent, (status?.sessions.filter((x) => x.agent === agent).length ?? 0) + 1); status?.sessions.push(n); return json({ id: n.id }); }
    return json({});
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

// The pane shows before its effects have made the terminal and opened the socket, which a loaded machine makes visible.
const inSession = async () => {
  const pane = await screen.findByRole("group", { name: /^Terminal: / }, { timeout: 4000 });
  await waitFor(() => { expect(FakeWebSocket.instances.length).toBeGreaterThan(0); expect(fake.FakeTerminal.last?.handler).toBeTruthy(); });
  return pane;
};
const show = (props: object = {}) => render(<QueryClientProvider client={new QueryClient()}><AgentsApp {...props} /></QueryClientProvider>);
const withSessions = (...s: ReturnType<typeof sess>[]) => { status = { ...base, sessions: s }; };
const openPrograms = async () => { fireEvent.click(await screen.findByRole("button", { name: "Choose what to open" })); fireEvent.click(await screen.findByRole("menuitem", { name: "Programs…" })); return screen.findByRole("dialog", { name: "Programs" }); };
const more = async (name: string, item: string | RegExp) => { fireEvent.click(await screen.findByRole("button", { name: `More for ${name}` })); fireEvent.click(await screen.findByRole("menuitem", { name: item })); };

describe("agent terminal page", () => {
  it("says how to turn it on when the container is not running", async () => {
    status = null; show();
    expect(await screen.findByText("docker compose --profile agents up -d")).toBeTruthy();
  });
  it("says when the shell is unreachable", async () => {
    status = { ...base, shell: "unreachable" }; show();
    expect(await screen.findByText("The terminal does not answer")).toBeTruthy();
  });
  it("takes the first visit with one button and one claim call, and never asks for a password", async () => {
    status = { ...base, owner: null as never, mine: false }; show();
    expect(await screen.findByText("This terminal is yours")).toBeTruthy();
    expect(screen.queryByLabelText("Your password")).toBeNull();
    expect(screen.queryByText("Continue")).toBeNull();
    fireEvent.click(screen.getByText("Take this terminal"));
    await waitFor(() => expect(calls.filter((c) => c.url === "/api/agents/claim")).toHaveLength(1));
    expect(calls.some((c) => c.url === "/api/agents/unlock")).toBe(false);
  });
  it("shows a refused claim's error in the panel", async () => {
    status = { ...base, owner: null as never, mine: false }; claimError = true; show();
    fireEvent.click(await screen.findByText("Take this terminal"));
    expect((await screen.findByRole("alert")).textContent).toBeTruthy();
    expect(screen.queryByLabelText("Your password")).toBeNull();
  });
  it("has no intro sentence and no 'larger screen' text, and opens one terminal ready to type when none runs", async () => {
    const { container } = show();
    await waitFor(() => expect(calls.find((c) => c.url === "/api/agents/sessions")?.body).toEqual({ agent: "shell" }));
    await inSession();
    expect(calls.filter((c) => c.url === "/api/agents/sessions" && c.method === "POST")).toHaveLength(1);
    expect(container.textContent).not.toMatch(/Run Codex or a shell|larger screen/);
  });
  it("starts nothing when a terminal already runs", async () => {
    withSessions(sess()); show();
    await inSession();
    expect(calls.some((c) => c.url === "/api/agents/sessions" && c.method === "POST")).toBe(false);
  });
  it("shows the maker's page before Install, then the installer session", async () => {
    withSessions(sess()); show();
    await openPrograms();
    expect(screen.getAllByText(/You sign in with your own account and their terms apply/)).toHaveLength(1);
    await more("Codex", /About it, from OpenAI/);
    fireEvent.click(screen.getByRole("button", { name: "Install" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/codex/install")).toBe(true));
  });
  it("connects with a 90 day token that is never shown or kept", async () => {
    status = { ...base, agents: programs([{ installed: true, version: "codex-cli 1.0" }]), sessions: [sess()] }; const { container } = show();
    await openPrograms();
    expect(screen.getByText("Codex 1.0")).toBeTruthy();
    fireEvent.click(await screen.findByRole("button", { name: "Connect" }));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/codex/connect")).toBe(true));
    expect(calls.find((c) => c.url === "/api/hub/my-tokens")?.body).toEqual({ name: "Codex in the agent terminal", expires_in_days: 90 });
    expect(calls.find((c) => c.url.endsWith("/connect"))?.body).toEqual({ token: "okx_SECRET_TOKEN_VALUE_123", token_id: "tk1" });
    expect(container.textContent).not.toContain("SECRET_TOKEN");
    expect(JSON.stringify(sessionStorage) + JSON.stringify(localStorage)).not.toContain("SECRET_TOKEN");
  });
  it("revokes the token it made when the connect fails", async () => {
    connectFails = true;
    status = { ...base, agents: programs([{ installed: true, version: "1.0" }]), sessions: [sess()] }; show();
    await openPrograms();
    fireEvent.click(await screen.findByRole("button", { name: "Connect" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/hub/my-tokens/tk1")).toBe(true));
  });
  it("connects again and revokes only the token the server says it replaced, after the new one is written", async () => {
    replaces = "old1";
    status = { ...base, agents: programs([{ installed: true, connected: true }]), sessions: [sess()] }; show();
    await openPrograms();
    await more("Codex", "Connect again");
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/hub/my-tokens/old1")).toBe(true));
    const at = (f: (c: { method: string; url: string }) => boolean) => calls.findIndex(f);
    expect(at((c) => c.url.endsWith("/connect"))).toBeLessThan(at((c) => c.method === "DELETE"));
    expect(calls.some((c) => c.method === "DELETE" && c.url.endsWith("/tk1"))).toBe(false);
  });
  it("starts a connected program from the list and shows it as a tab", async () => {
    status = { ...base, agents: programs([{ installed: true, connected: true }]), sessions: [sess()] }; show();
    await openPrograms();
    fireEvent.click(await screen.findByRole("button", { name: "Start" }));
    await waitFor(() => expect(calls.find((c) => c.url === "/api/agents/sessions")?.body).toEqual({ agent: "codex" }));
    expect(await screen.findByRole("tab", { name: /^Codex/ })).toBeTruthy();
    expect(screen.queryByRole("dialog", { name: "Programs" })).toBeNull();
  });
  it("shows what a program is told at the start, from the server", async () => {
    status = { ...base, agents: programs([{ installed: true, connected: true }]), sessions: [sess()] };
    const f = fetch as unknown as ReturnType<typeof vi.fn>, was = f.getMockImplementation()!;
    f.mockImplementation(async (url: string, init?: RequestInit) => url === "/api/agents/instructions" ? new Response(JSON.stringify({ text: "You are in OmniKrux.", begin: "b", end: "e", files: { codex: "~/.codex/AGENTS.md" } }), { status: 200, headers: { "content-type": "application/json" } }) : (was as (u: string, i?: RequestInit) => Promise<Response>)(url, init));
    show();
    await openPrograms();
    await more("Codex", "What it is told at the start");
    expect(await screen.findByText("You are in OmniKrux.")).toBeTruthy();
    expect(screen.getByText(/outside the two marker lines/)).toBeTruthy();
  });
  it("adds a program of your own, and shows the Claude Code notice when the server refuses it", async () => {
    withSessions(sess()); show();
    await openPrograms();
    fireEvent.click(screen.getByRole("button", { name: "Add" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Top" } });
    fireEvent.change(screen.getByLabelText("Command that starts it"), { target: { value: "top" } });
    fireEvent.click(screen.getByRole("button", { name: "Add program" }));
    await waitFor(() => expect(calls.find((c) => c.url === "/api/agents/programs")?.body).toEqual({ name: "Top", command: "top", install: "" }));
    programRefusal = true;
    fireEvent.click(await screen.findByRole("button", { name: "Add" }));
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "C" } });
    fireEvent.change(screen.getByLabelText("Command that starts it"), { target: { value: "claude" } });
    fireEvent.click(screen.getByRole("button", { name: "Add program" }));
    expect(await screen.findByRole("dialog", { name: "Claude Code doesn't run in this terminal" })).toBeTruthy();
  });
  it("starts a program of your own from the plus menu, and names its tab", async () => {
    status = { ...base, programs: [{ id: "abcd1234", name: "Top", command: "top", install: "" }], sessions: [sess("custom:abcd1234")] }; show();
    expect(await screen.findByRole("tab", { name: "Top" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Choose what to open" }));
    fireEvent.click(await screen.findByRole("menuitem", { name: "Top" }));
    await waitFor(() => expect(calls.find((c) => c.url === "/api/agents/sessions")?.body).toEqual({ agent: "custom:abcd1234" }));
  });
  it("reconnects by itself and clears the screen for the replay", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      withSessions(sess()); show();
      await inSession();
      act(() => FakeWebSocket.last.drop(1006));
      expect(screen.getByText(/Reconnecting by itself/)).toBeTruthy();
      await act(async () => { await vi.advanceTimersByTimeAsync(1100); });
      expect(FakeWebSocket.instances).toHaveLength(2);
    } finally { vi.useRealTimers(); }
  });
  it("shows the last output and Start again when the program ended, and the tab says it ended", async () => {
    withSessions(sess()); show();
    await inSession();
    act(() => FakeWebSocket.last.emit({ type: "stdout", data: "bye" }));
    status = { ...base, sessions: [] }; // the server forgot it
    act(() => FakeWebSocket.last.emit({ type: "exit", code: 0, message: "done" }));
    const first = fake.FakeTerminal.last;
    fireEvent.click(await screen.findByText("Start again"));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/sessions" && c.method === "POST")).toBe(true));
    expect(first.written).toContain("bye");
    expect(await screen.findByText("ended")).toBeTruthy(); // its tab stays, marked, until it is closed
  });
  it("keeps a background tab that ended with its mark, and the server forgets it when the tab is closed", async () => {
    withSessions(sess(), sess("shell", 2, { ended: true })); show();
    await inSession();
    expect(screen.getAllByText("ended")).toHaveLength(1); // the tab of the second terminal, which is not on screen
    fireEvent.click(screen.getByRole("tab", { name: /Terminal 2/ }));
    await waitFor(() => expect(FakeWebSocket.instances.length).toBeGreaterThan(1));
    fireEvent.click(screen.getByRole("button", { name: "End Terminal 2" }));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url.endsWith("/s2"))).toBe(true));
  });
  it("starts one terminal when only ended ones are listed", async () => {
    withSessions(sess("shell", 1, { ended: true })); show();
    await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/sessions" && c.method === "POST")).toBe(true));
  });
  it("gives the focus back to the tab after a rename, and Keys is not a menu", async () => {
    withSessions(sess()); show();
    await inSession();
    const tab = await screen.findByRole("tab", { name: /Terminal/ });
    fireEvent.keyDown(tab, { key: "F2" });
    const box = await screen.findByLabelText(/Name of/);
    fireEvent.keyDown(box, { key: "Escape" });
    await waitFor(() => expect(document.activeElement).toBe(screen.getByRole("tab", { name: /Terminal/ })));
    fireEvent.click(screen.getByRole("button", { name: "Keys" }));
    expect(screen.getByRole("dialog", { name: "Keys" })).toBeTruthy();
    expect(screen.queryByRole("menu")).toBeNull();
  });
  it("says the terminal is not open any more when the socket closes with 4403, with no word about a password", async () => {
    withSessions(sess()); show();
    await inSession();
    act(() => FakeWebSocket.last.drop(4403));
    const text = screen.getByRole("alert").textContent ?? "";
    expect(text).toMatch(/not open to you any more/);
    expect(text).not.toMatch(/password|locked/i);
  });
  it("asks an administrator to type the owner's name before taking over", async () => {
    status = { ...base, mine: false, owner: { name: "Bo" } }; show();
    const name = await screen.findByLabelText(/Type their name/);
    const go = screen.getAllByText("Take over").find((e) => e.tagName === "BUTTON") as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.change(name, { target: { value: "Bo" } });
    expect(go.disabled).toBe(false);
  });
});

describe("tabs, panes and keys", () => {
  const two = () => withSessions(sess("shell", 1), sess("shell", 2));
  const key = (init: KeyboardEventInit) => new KeyboardEvent("keydown", { cancelable: true, ...init });
  const tabNames = () => screen.getAllByRole("tab").map((t) => t.textContent);
  it("ends a terminal with a middle click at once and brings it back with Undo, and nothing is renamed", async () => {
    two(); show();
    await inSession();
    fireEvent(screen.getByRole("tab", { name: "Terminal" }), new MouseEvent("auxclick", { button: 1, bubbles: true, cancelable: true }));
    expect(tabNames()).toEqual(["Terminal 2"]); // gone at once, still called Terminal 2
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText(/Terminal ended\./)).toBeTruthy();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false); // the program is still running
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findAllByRole("tab")).toHaveLength(2);
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
  });
  it("says '2 ended, Undo all' when several are ended", async () => {
    two(); show();
    await inSession();
    fireEvent.click(screen.getByRole("button", { name: "End Terminal" }));
    fireEvent.click(screen.getByRole("button", { name: "End Terminal 2" }));
    expect(screen.getByText(/2 ended\./)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Undo all" })).toBeTruthy();
  });
  it("really ends it after five seconds", async () => {
    two(); show();
    await inSession();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      fireEvent.click(screen.getByRole("button", { name: "End Terminal" }));
      await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
      expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/agents/sessions/s1")).toBe(true);
    } finally { vi.useRealTimers(); }
  });
  it("renames a tab with F2 and keeps the name on the server", async () => {
    two(); show();
    await inSession();
    fireEvent.keyDown(screen.getByRole("tab", { name: "Terminal" }), { key: "F2" });
    const input = screen.getByLabelText("Name of Terminal");
    fireEvent.change(input, { target: { value: "Build" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")).toMatchObject({ url: "/api/agents/sessions/s1", body: { name: "Build" } }));
  });
  it("moves a tab with Ctrl Shift and the arrow keys", async () => {
    two(); show();
    await inSession();
    fireEvent.keyDown(screen.getByRole("tab", { name: "Terminal" }), { key: "ArrowRight", ctrlKey: true, shiftKey: true });
    await waitFor(() => expect(calls.find((c) => c.method === "PATCH")?.body).toEqual({ position: 1 }));
  });
  it("moves the focus to the current tab on Alt and Up Arrow, and Left, Right work from there", async () => {
    two(); show();
    await inSession();
    const e = key({ altKey: true, key: "ArrowUp" });
    expect(fake.FakeTerminal.last.handler!(e)).toBe(false);
    expect(e.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(screen.getByRole("tab", { name: "Terminal" }));
    // Alt is not keyboard use to the browser, so the ring is asked for by name; a mouse press takes it away.
    const tab = screen.getByRole("tab", { name: "Terminal" });
    expect(tab.hasAttribute("data-ring")).toBe(true);
    fireEvent.mouseDown(tab);
    expect(tab.hasAttribute("data-ring")).toBe(false);
    expect(fake.FakeTerminal.last.handler!(key({ altKey: true, key: "ArrowUp" }))).toBe(false);
    fireEvent.blur(tab); // the window lost focus, the tab did not
    expect(tab.hasAttribute("data-ring")).toBe(true);
    tab.blur();
    expect(tab.hasAttribute("data-ring")).toBe(false);
    tab.focus();
    fireEvent.keyDown(document.activeElement!, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Terminal 2" }).getAttribute("aria-selected")).toBe("true");
  });
  it("plus shows a new terminal in the pane and keeps the old tab", async () => {
    withSessions(sess()); show();
    await inSession();
    fireEvent.click(screen.getByRole("button", { name: "New terminal" }));
    await waitFor(() => expect(tabNames()).toEqual(["Terminal", "Terminal 2"]));
    expect(screen.getByRole("tab", { name: "Terminal 2" }).getAttribute("aria-selected")).toBe("true");
  });
  const splitTo = (side: string) => { fireEvent.click(screen.getByRole("button", { name: "Split" })); fireEvent.click(screen.getByRole("menuitem", { name: `Split ${side}` })); };
  const groups = () => screen.queryAllByRole("group", { name: /^Terminal: / });
  const press = (init: KeyboardEventInit) => { const e = key(init); act(() => { fake.FakeTerminal.last.handler!(e); }); return e; };
  const currentPane = () => document.querySelector("[data-pane][data-current]")!.getAttribute("data-pane");
  it("splits into a running terminal at once, with no picker, and closing the pane gives the room back", async () => {
    withSessions(sess()); show();
    await inSession();
    splitTo("right");
    await waitFor(() => expect(screen.getAllByRole("group", { name: /^Terminal: / })).toHaveLength(2));
    expect(screen.queryByText("Show a session here")).toBeNull();
    fireEvent.click(screen.getAllByRole("button", { name: "Close pane" })[0]);
    await waitFor(() => expect(screen.getAllByRole("group", { name: /^Terminal: / })).toHaveLength(1));
    expect(tabNames()).toHaveLength(2); // its terminal stays as a tab
  });
  it("splits into at most four panes", async () => {
    withSessions(sess()); show();
    await inSession();
    for (let i = 0; i < 3; i++) { splitTo("down"); await waitFor(() => expect(screen.getAllByRole("group", { name: /^Terminal: / })).toHaveLength(i + 2)); }
    expect(screen.getAllByRole("separator")).toHaveLength(3);
    expect((screen.getByRole("button", { name: "Split" }) as HTMLButtonElement).disabled).toBe(true);
    expect(screen.getByRole("button", { name: "Split" }).title).toMatch(/Four panes/);
    press({ ctrlKey: true, shiftKey: true, key: "ArrowLeft" }); // the key says why it does nothing
    expect((await screen.findAllByRole("status")).map((n) => n.textContent).join("|")).toMatch(/Four panes are open/);
    expect(groups()).toHaveLength(4);
  });
  it("moves a divider with the arrow keys", async () => {
    withSessions(sess()); show();
    await inSession();
    splitTo("right");
    const d = await screen.findByRole("separator");
    fireEvent.keyDown(d, { key: "ArrowRight" });
    expect(d.getAttribute("aria-valuenow")).toBe("55");
  });
  it("says on which side the arrow splits: the pad, its arrow keys and Ctrl Shift with an arrow", async () => {
    withSessions(sess()); show();
    await inSession();
    const order = () => [...document.querySelectorAll("[data-pane]")].map((n) => n.getAttribute("data-pane"));
    const first = order()[0]!;
    splitTo("left");
    await waitFor(() => expect(groups()).toHaveLength(2));
    expect(order()[1]).toBe(first); // the new pane is to the left, the old one stays
    expect(currentPane()).toBe(order()[0]);
    fireEvent.click(screen.getByRole("button", { name: "Split" }));
    fireEvent.keyDown(screen.getByRole("menuitem", { name: "Split down" }), { key: "ArrowDown" });
    await waitFor(() => expect(groups()).toHaveLength(3));
    expect(screen.queryByRole("menuitem", { name: "Split down" })).toBeNull(); // the pad closed
    const e = press({ ctrlKey: true, shiftKey: true, key: "ArrowRight" });
    expect(e.defaultPrevented).toBe(true);
    await waitFor(() => expect(groups()).toHaveLength(4));
  });
  it("goes to the pane on a side with Alt and an arrow, and Alt Up with no pane above goes to the tabs", async () => {
    withSessions(sess()); show();
    await inSession();
    splitTo("right");
    await waitFor(() => expect(groups()).toHaveLength(2));
    const [left, right] = [...document.querySelectorAll("[data-pane]")].map((n) => n.getAttribute("data-pane"));
    expect(currentPane()).toBe(right);
    press({ altKey: true, key: "ArrowLeft" });
    await waitFor(() => expect(currentPane()).toBe(left));
    press({ altKey: true, key: "ArrowRight" });
    await waitFor(() => expect(currentPane()).toBe(right));
    press({ altKey: true, key: "ArrowUp" });
    expect(document.activeElement).toBe(screen.getAllByRole("tab").find((t) => t.getAttribute("aria-selected") === "true"));
  });
  it("with one pane Alt Left and Right go to the previous and next program", async () => {
    two(); show();
    await inSession();
    expect(screen.getByRole("tab", { name: "Terminal" }).getAttribute("aria-selected")).toBe("true");
    press({ altKey: true, key: "ArrowRight" });
    await waitFor(() => expect(screen.getByRole("tab", { name: "Terminal 2" }).getAttribute("aria-selected")).toBe("true"));
    press({ altKey: true, key: "ArrowLeft" });
    await waitFor(() => expect(screen.getByRole("tab", { name: "Terminal" }).getAttribute("aria-selected")).toBe("true"));
  });
  it("moves the divider with Alt Shift and an arrow", async () => {
    withSessions(sess()); show();
    await inSession();
    splitTo("right");
    const d = await screen.findByRole("separator");
    press({ altKey: true, shiftKey: true, key: "ArrowLeft" }); // the new pane is on the right: its divider moves left, it grows
    expect(d.getAttribute("aria-valuenow")).toBe("45");
    press({ altKey: true, shiftKey: true, key: "ArrowDown" }); // no pane above or below: nothing moves
    expect(d.getAttribute("aria-valuenow")).toBe("45");
  });
  it("fills the area with Ctrl Shift X and puts the others back with the same key", async () => {
    withSessions(sess()); show();
    await inSession();
    splitTo("down");
    await waitFor(() => expect(groups()).toHaveLength(2));
    press({ ctrlKey: true, shiftKey: true, key: "X", code: "KeyX" });
    await waitFor(() => expect(groups()).toHaveLength(1));
    expect(screen.queryByRole("separator")).toBeNull();
    press({ ctrlKey: true, shiftKey: true, key: "X", code: "KeyX" });
    await waitFor(() => expect(groups()).toHaveLength(2));
  });
  it("opens as a window and puts it back with Ctrl Shift O", async () => {
    withSessions(sess()); const onWhere = vi.fn(); show({ canWindow: true, onWhere });
    await inSession();
    press({ ctrlKey: true, shiftKey: true, key: "O", code: "KeyO" });
    expect(onWhere).toHaveBeenCalledWith("window");
  });
  it("closes the current terminal with Ctrl Shift K, with the Undo, and the focus goes to the pane that took the room", async () => {
    withSessions(sess()); show();
    await inSession();
    splitTo("right");
    await waitFor(() => expect(groups()).toHaveLength(2));
    press({ ctrlKey: true, shiftKey: true, key: "K", code: "KeyK" });
    await waitFor(() => expect(groups()).toHaveLength(1));
    expect(await screen.findByRole("button", { name: "Undo" })).toBeTruthy();
    expect(tabNames()).toHaveLength(1);
  });
  it("puts a closed terminal back in its own pane with Undo, split and all", async () => {
    withSessions(sess()); show();
    await inSession();
    splitTo("right");
    await waitFor(() => expect(groups()).toHaveLength(2));
    press({ ctrlKey: true, shiftKey: true, key: "K", code: "KeyK" });
    await waitFor(() => expect(groups()).toHaveLength(1));
    await userEvent.click(await screen.findByRole("button", { name: "Undo" }));
    await waitFor(() => expect(groups()).toHaveLength(2));
    expect(tabNames()).toHaveLength(2);
  });
  it("brings it back as a tab when the layout changed since", async () => {
    withSessions(sess()); show();
    await inSession();
    splitTo("right");
    await waitFor(() => expect(groups()).toHaveLength(2));
    press({ ctrlKey: true, shiftKey: true, key: "K", code: "KeyK" });
    await waitFor(() => expect(groups()).toHaveLength(1));
    press({ ctrlKey: true, shiftKey: true, key: "K", code: "KeyK" }); // the layout changed meanwhile
    await waitFor(() => expect(groups()).toHaveLength(0));
    await userEvent.click(await screen.findByRole("button", { name: "Undo all" }));
    await waitFor(() => expect(groups()).toHaveLength(1)); // one pane and one tab, not the old split
    expect(tabNames()).toHaveLength(2);
  });
  it("shows one centred block and only the controls that have something to act on when no tab is open", async () => {
    withSessions(sess()); show({ canWindow: true, onWhere: vi.fn() });
    await inSession();
    fireEvent.click(screen.getByRole("button", { name: "End Terminal" }));
    expect(await screen.findByRole("heading", { name: "No terminals are open" })).toBeTruthy();
    expect(screen.getAllByRole("button", { name: "New terminal" }).length).toBeGreaterThan(0);
    expect(screen.getByRole("button", { name: "Programs" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "Open as a window" })).toBeTruthy();
    for (const name of ["Split", "Find", "Text size"]) expect(screen.queryByRole("button", { name })).toBeNull();
  });
  it("keeps the toolbar the same whatever has the focus, and stops at ten terminals with the reason", async () => {
    withSessions(...Array.from({ length: 10 }, () => sess())); show();
    await inSession();
    const bar = () => screen.getAllByRole("button").map((b) => b.getAttribute("aria-label") ?? b.textContent).join("|");
    const before = bar();
    fireEvent.focus(screen.getByRole("group", { name: /^Terminal: / }));
    fireEvent.pointerDown(screen.getByRole("group", { name: /^Terminal: / }));
    expect(bar()).toBe(before);
    expect(screen.queryByRole("button", { name: /End session/ })).toBeNull();
    const plus = screen.getByRole("button", { name: "New terminal" }) as HTMLButtonElement;
    expect(plus.disabled).toBe(true);
    expect(plus.title).toBe("Ten terminals are open. End one first.");
  });
  it("copies the selection on Ctrl C and lets it reach the program otherwise", async () => {
    two(); show();
    await inSession();
    const writeText = vi.fn(async () => undefined);
    vi.stubGlobal("navigator", { ...navigator, clipboard: { writeText } });
    const t = fake.FakeTerminal.last;
    expect(t.handler!(key({ ctrlKey: true, key: "c", code: "KeyC" }))).toBe(true);
    t.selection = "kubectl get pods";
    expect(t.handler!(key({ ctrlKey: true, key: "c", code: "KeyC" }))).toBe(false);
    expect(writeText).toHaveBeenCalledWith("kubectl get pods");
    expect(t.selection).toBe("");
  });
  it("leaves Ctrl and the backquote key to the page", async () => {
    two(); show();
    await inSession();
    expect(fake.FakeTerminal.last.handler!(key({ ctrlKey: true, key: "`", code: "Backquote" }))).toBe(false);
  });
  it("changes the text size with Ctrl plus and minus, within 10 and 20, and keeps it", async () => {
    two(); show();
    await inSession();
    const t = fake.FakeTerminal.last;
    for (let i = 0; i < 30; i++) t.handler!(key({ ctrlKey: true, key: "+" }));
    expect(localStorage.getItem("omnikrux.agents.size")).toBe("20");
    for (let i = 0; i < 30; i++) t.handler!(key({ ctrlKey: true, key: "-" }));
    expect(localStorage.getItem("omnikrux.agents.size")).toBe("10");
    t.handler!(key({ ctrlKey: true, key: "0" }));
    expect(localStorage.getItem("omnikrux.agents.size")).toBe("13");
  });
  it("opens find with Ctrl Shift F", async () => {
    two(); show();
    await inSession();
    expect(fake.FakeTerminal.last.handler!(key({ ctrlKey: true, shiftKey: true, code: "KeyF", key: "F" }))).toBe(false);
    expect(await screen.findByRole("textbox", { name: "Find in the terminal" })).toBeTruthy();
  });
  it("shows the notice from the Claude Code line, installs and starts nothing, and gives focus back", async () => {
    withSessions(sess()); show();
    await openPrograms();
    const button = await screen.findByRole("button", { name: "Use Claude Code" });
    button.focus(); fireEvent.click(button);
    const dialog = await screen.findByRole("dialog", { name: "Claude Code doesn't run in this terminal" });
    expect(dialog.textContent).toContain("OmniKrux has not accepted them");
    expect(dialog.textContent).toContain("claude mcp add --scope user --transport http omnikrux");
    expect(dialog.textContent).toContain("Bearer YOUR_TOKEN");
    expect(dialog.textContent).toContain(`${location.origin}/api/assistant/mcp`);
    expect(dialog.textContent).toContain("claude mcp list");
    expect(within(dialog).getByRole("link", { name: "Read Anthropic's page" }).getAttribute("href")).toBe("https://code.claude.com/docs/en/legal-and-compliance");
    fireEvent.keyDown(dialog, { key: "Escape" });
    await waitFor(() => expect(screen.queryByRole("dialog", { name: /Claude Code/ })).toBeNull());
    expect(calls.filter((c) => c.method === "POST")).toEqual([]);
  });
  it("lists Claude Code last, after your own programs", async () => {
    withSessions(sess()); show();
    const sheet = await openPrograms();
    const names = [...sheet.querySelectorAll("li")].map((li) => li.textContent ?? "");
    expect(names.at(-1)).toMatch(/^Claude Code/);
    expect(names.findIndex((n) => n.startsWith("Add a program"))).toBeLessThan(names.length - 1);
  });
  it("goes to Settings from the notice", async () => {
    withSessions(sess()); show();
    await openPrograms();
    fireEvent.click(await screen.findByRole("button", { name: "Use Claude Code" }));
    fireEvent.click(await screen.findByRole("button", { name: "Connect your own agent" }));
    expect(location.hash).toBe("#/settings/assistant");
  });
  it("shows the notice, not a new session, when an old Claude Code session is started again", async () => {
    withSessions(sess("claude-code")); show();
    await inSession();
    act(() => FakeWebSocket.last.emit({ type: "exit", code: 0 }));
    fireEvent.click(await screen.findByText("Start again"));
    expect(await screen.findByRole("dialog", { name: "Claude Code doesn't run in this terminal" })).toBeTruthy();
    expect(calls.filter((c) => c.url === "/api/agents/sessions" && c.method === "POST")).toEqual([]);
  });
  it("says the terminal is a window and can show it or put it back", async () => {
    const onShow = vi.fn(), onWhere = vi.fn();
    show({ where: "window", onShow, onWhere, canWindow: true });
    fireEvent.click(await screen.findByText("Show the window"));
    fireEvent.click(screen.getByText("Put it back on this page"));
    expect(onShow).toHaveBeenCalled(); expect(onWhere).toHaveBeenCalledWith("page");
  });
});

import { anyGrant } from "../api/useCan";
describe("who sees the agent terminal", () => {
  const grant = (app: string, role: string) => ({ app, role, scope: null }) as never;
  it("is the administrators of OmniKrux itself", () => {
    expect(anyGrant([grant("omnikrux", "admin")], "agents")).toBe(true);
    expect(anyGrant([grant("omnikrux", "viewer"), grant("kubernetes", "admin")], "agents")).toBe(false);
  });
});
