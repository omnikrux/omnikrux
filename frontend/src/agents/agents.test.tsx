import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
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
    attachCustomKeyEventHandler() {}
  }
  return { FakeTerminal };
});
vi.mock("@xterm/xterm", () => ({ Terminal: fake.FakeTerminal }));
vi.mock("@xterm/addon-fit", () => ({ FitAddon: class { fit() {} } }));
vi.mock("@xterm/xterm/css/xterm.css", () => ({}));

import AgentsApp from "./AgentsApp";

const programs = (over: object[] = [{}, {}]) => [
  { id: "claude-code", title: "Claude Code", installed: false, version: null, connected: false, ...over[0] },
  { id: "codex", title: "Codex", installed: false, version: null, connected: false, ...over[1] },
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

const show = () => render(<QueryClientProvider client={new QueryClient()}><AgentsApp /></QueryClientProvider>);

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
    expect(terms).toHaveLength(2);
    expect(screen.getAllByRole("link", { name: /from Anthropic|from OpenAI/ })[0].getAttribute("href")).toMatch(/^https:/);
    fireEvent.click(screen.getAllByText("Install")[0]);
    await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/claude-code/install")).toBe(true));
  });
  it("connects with a 90 day token that is never shown or kept", async () => {
    status = { ...base, agents: programs([{ installed: true, version: "1.0" }, {}]) }; const { container } = show();
    fireEvent.click(await screen.findByText("Connect to OmniKrux"));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/claude-code/connect")).toBe(true));
    expect(calls.find((c) => c.url === "/api/hub/my-tokens")?.body).toEqual({ name: "Claude Code in the agent terminal", expires_in_days: 90 });
    expect(calls.find((c) => c.url.endsWith("/connect"))?.body).toEqual({ token: "okx_SECRET_TOKEN_VALUE_123", token_id: "tk1" });
    expect(container.textContent).not.toContain("SECRET_TOKEN");
    expect(JSON.stringify(sessionStorage) + JSON.stringify(localStorage)).not.toContain("SECRET_TOKEN");
  });
  it("revokes the token it made when the connect fails", async () => {
    connectFails = true;
    status = { ...base, agents: programs([{ installed: true, version: "1.0" }, {}]) }; show();
    fireEvent.click(await screen.findByText("Connect to OmniKrux"));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/hub/my-tokens/tk1")).toBe(true));
  });
  it("connects again and revokes only the token the server says it replaced, after the new one is written", async () => {
    replaces = "old1";
    status = { ...base, agents: programs([{ installed: true, connected: true }, {}]) }; show();
    fireEvent.click(await screen.findByText("Connect again"));
    await waitFor(() => expect(calls.some((c) => c.method === "DELETE" && c.url === "/api/hub/my-tokens/old1")).toBe(true));
    const at = (f: (c: { method: string; url: string }) => boolean) => calls.findIndex(f);
    expect(at((c) => c.url.endsWith("/connect"))).toBeLessThan(at((c) => c.method === "DELETE"));
    expect(calls.some((c) => c.method === "DELETE" && c.url.endsWith("/tk1"))).toBe(false);
  });
  it("opens the programs again from a session tab", async () => {
    status = { ...base, sessions: [{ id: "s1", agent: "shell", started_at: "x", attached: true }] }; show();
    await screen.findByText(/leave it/);
    fireEvent.click(screen.getByRole("tab", { name: "Programs" }));
    expect(await screen.findAllByText("Install")).toHaveLength(2);
  });
  it("starts a connected program and shows the running session with the way out of the terminal", async () => {
    status = { ...base, agents: programs([{ installed: true, connected: true }, {}]) }; show();
    const start = await screen.findByText("Start");
    status = { ...base, agents: programs([{ installed: true, connected: true }, {}]), sessions: [{ id: "s1", agent: "claude-code", started_at: "x", attached: false }] };
    fireEvent.click(start);
    await waitFor(() => expect(calls.find((c) => c.url === "/api/agents/sessions")?.body).toEqual({ agent: "claude-code" }));
    expect(await screen.findByText(/Press Alt and Up Arrow to leave it/)).toBeTruthy();
    act(() => FakeWebSocket.last.emit({ type: "stdout", data: "hello" }));
    expect(fake.FakeTerminal.last.written).toContain("hello");
  });
  const withSession = () => { status = { ...base, sessions: [{ id: "s1", agent: "shell", started_at: "x", attached: true }] }; };
  it("reconnects by itself and clears the screen for the replay", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    try {
      withSession(); show();
      await screen.findByText(/leave it/);
      act(() => FakeWebSocket.last.drop(1006));
      expect(screen.getByText(/Reconnecting by itself/)).toBeTruthy();
      await act(async () => { await vi.advanceTimersByTimeAsync(1100); });
      expect(FakeWebSocket.instances).toHaveLength(2);
    } finally { vi.useRealTimers(); }
  });
  it("shows the last output and Start again when the program ended", async () => {
    withSession(); show();
    await screen.findByText(/leave it/);
    act(() => FakeWebSocket.last.emit({ type: "exit", code: 0, message: "done" }));
    fireEvent.click(await screen.findByText("Start again"));
    await waitFor(() => expect(calls.some((c) => c.url === "/api/agents/sessions" && c.method === "POST")).toBe(true));
    expect(FakeWebSocket.instances).toHaveLength(1);
  });
  it("says a locked terminal is locked when the socket closes with 4403", async () => {
    withSession(); show();
    await screen.findByText(/leave it/);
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

import { anyGrant } from "../api/useCan";
describe("who sees the agent terminal", () => {
  const grant = (app: string, role: string) => ({ app, role, scope: null }) as never;
  it("is the administrators of OmniKrux itself", () => {
    expect(anyGrant([grant("omnikrux", "admin")], "agents")).toBe(true);
    expect(anyGrant([grant("omnikrux", "viewer"), grant("kubernetes", "admin")], "agents")).toBe(false);
  });
});
