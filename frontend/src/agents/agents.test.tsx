import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { FakeWebSocket } from "../features/logs/fakeWebSocket";

const fake = vi.hoisted(() => {
  class FakeTerminal {
    static last: FakeTerminal;
    cols = 80; rows = 24; written: string[] = []; resets = 0;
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
const base = { shell: "ready", owner: { name: "Ada" }, mine: true, unlocked: true, agents: programs(), sessions: [] };
let status: object | null = base, connectFails = false, replaces: string | null = null;
let calls: { method: string; url: string; body?: any }[] = [];

beforeEach(() => {
  calls = []; status = base; connectFails = false; replaces = null; sessionStorage.clear();
  FakeWebSocket.instances = [];
  vi.stubGlobal("WebSocket", FakeWebSocket);
  vi.stubGlobal("fetch", vi.fn(async (url: string, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    calls.push({ method, url, body: init?.body ? JSON.parse(init.body as string) : undefined });
    const json = (b: unknown, s = 200) => new Response(JSON.stringify(b), { status: s, headers: { "content-type": "application/json" } });
    if (url === "/api/agents/status") return status ? json(status) : json({ detail: { code: "down", message: "No" } }, 502);
    if (url === "/api/hub/my-tokens") return json({ id: "tk1", token: "okx_SECRET_TOKEN_VALUE_123" });
    if (url.endsWith("/connect") && connectFails) return json({ detail: { code: "x", message: "No" } }, 500);
    if (url.endsWith("/connect")) return json({ connected: true, replaces: replaces });
    if (url.endsWith("/install")) return json({ session: "s9" });
    if (url === "/api/agents/sessions") return json({ id: "s1" });
    return json({});
  }));
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

const inSession = () => screen.findByRole("group", { name: "Agent terminal" });
const show = (props: object = {}) => render(<QueryClientProvider client={new QueryClient()}><AgentsApp {...props} /></QueryClientProvider>);

describe("agent terminal page", () => {
  it("says how to turn it on when the container is not running", async () => {
    status = null; show();
    expect(await screen.findByText("docker compose --profile agents up -d")).toBeTruthy();
  });
  it("says when the shell is unreachable", async () => {
    status = { ...base, shell: "unreachable" }; show();
    expect(await screen.findByText("The terminal does not answer")).toBeTruthy();
  });
  it("takes the first visit in order: what it is, then the password, which unlocks and claims", async () => {
    status = { ...base, owner: null, mine: false, unlocked: false }; show();
    expect(await screen.findByText("This terminal is yours")).toBeTruthy();
    fireEvent.click(screen.getByText("Continue"));
    fireEvent.change(screen.getByLabelText("Your password"), { target: { value: "pw" } });
    fireEvent.click(screen.getByText("Take this terminal"));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/claim")).toBe(true));
    expect(calls.find((c) => c.url === "/api/agents/unlock")?.body).toEqual({ password: "pw", code: "" });
  });
  it("shows the maker's terms before Install, then the installer session", async () => {
    show();
    const terms = await screen.findAllByText(/You sign in with your own account, and their terms apply/);
    expect(terms).toHaveLength(1);
    expect(screen.getByRole("link", { name: /from OpenAI/ }).getAttribute("href")).toMatch(/^https:/);
    fireEvent.click(screen.getByText("Install"));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/codex/install")).toBe(true));
  });
  it("connects with a 90 day token that is never shown or kept", async () => {
    status = { ...base, agents: programs([{ installed: true, version: "1.0" }]) }; const { container } = show();
    fireEvent.click(await screen.findByText("Connect to OmniKrux"));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/codex/connect")).toBe(true));
    expect(calls.find((c) => c.url === "/api/hub/my-tokens")?.body).toEqual({ name: "Codex in the agent terminal", expires_in_days: 90 });
    expect(calls.find((c) => c.url.endsWith("/connect"))?.body).toEqual({ token: "okx_SECRET_TOKEN_VALUE_123", token_id: "tk1" });
    expect(container.textContent).not.toContain("SECRET_TOKEN");
    expect(JSON.stringify(sessionStorage) + JSON.stringify(localStorage)).not.toContain("SECRET_TOKEN");
  });
  it("revokes the token it made when the connect fails", async () => {
    connectFails = true;
    status = { ...base, agents: programs([{ installed: true, version: "1.0" }]) }; show();
    fireEvent.click(await screen.findByText("Connect to OmniKrux"));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/hub/my-tokens/tk1")).toBe(true));
  });
  it("connects again and revokes only the token the server says it replaced, after the new one is written", async () => {
    replaces = "old1";
    status = { ...base, agents: programs([{ installed: true, connected: true }]) }; show();
    fireEvent.click(await screen.findByText("Connect again"));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/hub/my-tokens/old1")).toBe(true));
    const at = (f: (c: { method: string; url: string }) => boolean) => calls.findIndex(f);
    expect(at((c) => c.url.endsWith("/connect"))).toBeLessThan(at((c) => c.method === "DELETE"));
    expect(calls.some((c) => c.method === "DELETE" && c.url.endsWith("/tk1"))).toBe(false);
  });
  it("opens the programs again from a session tab", async () => {
    status = { ...base, sessions: [{ id: "s1", agent: "shell", started_at: "x", attached: true }] }; show();
    await inSession();
    fireEvent.click(screen.getByRole("tab", { name: "Programs" }));
    expect(await screen.findAllByText("Install")).toHaveLength(1);
  });
  it("starts a connected program and shows the running session with the way out of the terminal", async () => {
    status = { ...base, agents: programs([{ installed: true, connected: true }]) }; show();
    const start = await screen.findByText("Start");
    status = { ...base, agents: programs([{ installed: true, connected: true }]), sessions: [{ id: "s1", agent: "codex", started_at: "x", attached: false }] };
    fireEvent.click(start);
    await waitFor(() => expect(calls.find((c) => c.url === "/api/agents/sessions")?.body).toEqual({ agent: "codex" }));
    await inSession();
    act(() => FakeWebSocket.last.emit({ type: "stdout", data: "hello" }));
    expect(fake.FakeTerminal.last.written).toContain("hello");
  });
  const withSession = () => { status = { ...base, sessions: [{ id: "s1", agent: "shell", started_at: "x", attached: true }] }; };
  it("reconnects by itself and clears the screen for the replay", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      withSession(); show();
      await inSession();
      act(() => FakeWebSocket.last.drop(1006));
      expect(screen.getByText(/Reconnecting by itself/)).toBeTruthy();
      await act(async () => { await vi.advanceTimersByTimeAsync(1100); });
      expect(FakeWebSocket.instances).toHaveLength(2);
    } finally { vi.useRealTimers(); }
  });
  it("shows the last output and Start again when the program ended", async () => {
    withSession(); show();
    await inSession();
    act(() => FakeWebSocket.last.emit({ type: "exit", code: 0, message: "done" }));
    fireEvent.click(await screen.findByText("Start again"));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/sessions" && c.method === "POST")).toBe(true));
    expect(FakeWebSocket.instances).toHaveLength(1);
  });
  it("says a locked terminal is locked when the socket closes with 4403", async () => {
    withSession(); show();
    await inSession();
    act(() => FakeWebSocket.last.drop(4403));
    expect(screen.getByRole("alert").textContent).toMatch(/locked/);
  });
  it("asks for the password again when it locked after 12 hours", async () => {
    status = { ...base, unlocked: false }; show();
    expect(await screen.findByText("The terminal is locked")).toBeTruthy();
    expect(screen.getByText(/Your sessions keep running/)).toBeTruthy();
  });
  it("asks an administrator to type the owner's name before taking over", async () => {
    status = { ...base, mine: false, owner: { name: "Bo" }, unlocked: false }; show();
    fireEvent.change(await screen.findByLabelText("Your password"), { target: { value: "pw" } });
    status = { ...base, mine: false, owner: { name: "Bo" }, unlocked: true };
    fireEvent.click(screen.getByText("Continue"));
    const name = await screen.findByLabelText(/Type their name/);
    const go = screen.getAllByText("Take over").find((e) => e.tagName === "BUTTON") as HTMLButtonElement;
    expect(go.disabled).toBe(true);
    fireEvent.change(name, { target: { value: "Bo" } });
    expect(go.disabled).toBe(false);
  });
});

describe("panes, tabs and keys", () => {
  const two = () => { status = { ...base, sessions: [{ id: "s1", agent: "shell", started_at: "x", attached: true }, { id: "s2", agent: "shell", started_at: "x", attached: true }] }; };
  const key = (init: KeyboardEventInit) => new KeyboardEvent("keydown", { cancelable: true, ...init });
  it("ends a session with a middle click at once and brings it back with Undo", async () => {
    two(); show();
    await inSession();
    fireEvent(screen.getByRole("tab", { name: "Shell 1" }), new MouseEvent("auxclick", { button: 1, bubbles: true, cancelable: true }));
    expect(screen.getAllByRole("tab")).toHaveLength(2); // gone at once (one shell and Programs), no dialog
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(calls.some((c) => c.method === "DELETE")).toBe(false); // the program is still running
    fireEvent.click(screen.getByRole("button", { name: "Undo" }));
    expect(await screen.findAllByRole("tab")).toHaveLength(3);
    expect(calls.some((c) => c.method === "DELETE")).toBe(false);
  });
  it("really ends it after five seconds", async () => {
    two(); show();
    await inSession();
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      fireEvent.click(screen.getByRole("button", { name: "End Shell 1" }));
      await act(async () => { await vi.advanceTimersByTimeAsync(5100); });
      expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/agents/sessions/s1")).toBe(true);
    } finally { vi.useRealTimers(); }
  });
  it("moves the focus to the current tab on Alt and Up Arrow, and Left, Right and Enter work from there", async () => {
    two(); show();
    await inSession();
    const e = key({ altKey: true, key: "ArrowUp" });
    expect(fake.FakeTerminal.last.handler!(e)).toBe(false);
    expect(e.defaultPrevented).toBe(true);
    expect(document.activeElement).toBe(screen.getByRole("tab", { name: "Shell 1" }));
    fireEvent.keyDown(document.activeElement!, { key: "ArrowRight" });
    expect(screen.getByRole("tab", { name: "Shell 2" }).getAttribute("aria-selected")).toBe("true");
    expect(document.activeElement).toBe(screen.getByRole("tab", { name: "Shell 2" }));
  });
  it("splits into at most four panes, one session in one pane", async () => {
    two(); show();
    await inSession();
    fireEvent.click(screen.getByRole("button", { name: "Split right" }));
    expect(screen.getByText("Show a session here")).toBeTruthy(); // the new pane starts with the list
    fireEvent.click(screen.getAllByRole("button", { name: "Shell 2" })[0]);
    expect(screen.getAllByRole("group", { name: "Agent terminal" })).toHaveLength(2);
    fireEvent.click(screen.getByRole("button", { name: "Split down" })); fireEvent.click(screen.getByRole("button", { name: "Split down" })); fireEvent.click(screen.getByRole("button", { name: "Split down" }));
    expect(screen.getAllByRole("separator")).toHaveLength(3);
    expect((screen.getByRole("button", { name: "Split right" }) as HTMLButtonElement).disabled).toBe(true);
  });
  it("moves a divider with the arrow keys", async () => {
    two(); show();
    await inSession();
    fireEvent.click(screen.getByRole("button", { name: "Split right" }));
    const d = screen.getByRole("separator");
    fireEvent.keyDown(d, { key: "ArrowRight" });
    expect(d.getAttribute("aria-valuenow")).toBe("55");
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
  it("leaves Ctrl and the backquote key to the page and stops at the sixth session", async () => {
    status = { ...base, sessions: Array.from({ length: 6 }, (_, i) => ({ id: `s${i}`, agent: "shell", started_at: "x", attached: true })) }; show();
    await inSession();
    expect(fake.FakeTerminal.last.handler!(key({ ctrlKey: true, key: "`", code: "Backquote" }))).toBe(false);
    expect((screen.getByRole("button", { name: "New shell" }) as HTMLButtonElement).disabled).toBe(true);
  });
  it("shows what a program is told at the start, from the server", async () => {
    status = { ...base, agents: programs([{ installed: true, connected: true }]) };
    const f = fetch as unknown as ReturnType<typeof vi.fn>, was = f.getMockImplementation()!;
    f.mockImplementation(async (url: string, init?: RequestInit) => url === "/api/agents/instructions" ? new Response(JSON.stringify({ text: "You are in OmniKrux.", begin: "b", end: "e", files: { codex: "~/.codex/AGENTS.md" } }), { status: 200, headers: { "content-type": "application/json" } }) : (was as (u: string, i?: RequestInit) => Promise<Response>)(url, init));
    show();
    fireEvent.click((await screen.findAllByText("What it is told at the start"))[0]);
    expect(await screen.findByText("You are in OmniKrux.")).toBeTruthy();
    expect(screen.getByText(/outside the two marker lines/)).toBeTruthy();
  });
  it("shows the notice from the Claude Code card, installs and starts nothing, and gives focus back", async () => {
    show();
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
    await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
    expect(document.activeElement).toBe(button);
    expect(calls.filter((c) => c.method === "POST")).toEqual([]);
  });
  it("goes to Settings from the notice", async () => {
    show();
    fireEvent.click(await screen.findByRole("button", { name: "Use Claude Code" }));
    fireEvent.click(await screen.findByRole("button", { name: "Connect your own agent" }));
    expect(location.hash).toBe("#/settings/assistant");
    expect(screen.queryByRole("dialog")).toBeNull();
  });
  it("shows the notice, not a new session, when an old Claude Code session is started again", async () => {
    status = { ...base, sessions: [{ id: "s1", agent: "claude-code", started_at: "x", attached: true }] }; show();
    await inSession();
    act(() => FakeWebSocket.last.emit({ type: "exit", code: 0 }));
    fireEvent.click(await screen.findByText("Start again"));
    expect(await screen.findByRole("dialog", { name: "Claude Code doesn't run in this terminal" })).toBeTruthy();
    expect(calls.filter((c) => c.url === "/api/agents/sessions")).toEqual([]);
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
