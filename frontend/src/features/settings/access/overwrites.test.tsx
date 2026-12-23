import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import AccessSettings from "./AccessSettings";
import { grantsFixture } from "../../../test/grants";
import { SignedIn } from "../../../api/session";
import { AssistantSettings } from "../../../assistant/Settings";

type Sent = [string, string, Record<string, unknown> | null];
const CHANGED = { detail: { code: "changed", message: "changed" } };
const sso = (version: string, issuer: string) => ({ configured: true, provider: "oidc", label: "Corp", version, redirect_uri: "https://c.example/cb", settings: { provider: "oidc", issuer, client_id: "cid", allowed_domain: null, label: "Corp" } });

/** A fake server: `answers` by "METHOD /path" or "/path"; a function answer sees the request and may return a Response. */
function serve(answers: Record<string, unknown>) {
  const sent: Sent[] = [];
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
    const method = init?.method ?? "GET", url = String(input);
    if (method !== "GET") sent.push([method, url, init?.body ? JSON.parse(String(init.body)) : null]);
    const a = answers[`${method} ${url}`] ?? answers[url];
    const out = typeof a === "function" ? (a as () => unknown)() : a;
    if (out instanceof Response) return out;
    return new Response(JSON.stringify(out ?? {}), { status: 200 });
  }));
  return sent;
}
const base = {
  "/api/hub/me": { setup: "done", user: { id: "u" }, grants: [{ role: "admin", app: "omnikrux", scope: null }], sso: {} },
  "/api/hub/people": { users: [], grants: [] }, "/api/hub/tokens": [], "/api/hub/invites": [], "/api/hub/apps": { apps: [] }, "/api/clusters": [],
  "/api/hub/compliance": { on: false, scan_id: null, changed_at: null, changed_by: null, reason: null, settings: [], checks: [], plain_connections: [] },
};
const mount = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);
const access = () => { grantsFixture.current = [{ role: "admin", app: "omnikrux", scope: null }]; mount(<SignedIn.Provider value={null}>{(["account", "people", "tokens", "sign-in", "compliance"] as const).map(page => <AccessSettings key={page} page={page} />)}</SignedIn.Provider>); };
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("Single sign-on", () => {
  it("refuses a stale save, keeps the typed text, loads the saved one, and saves mine with a fresh stamp", async () => {
    let live = sso("v1", "https://old.example");
    const sent = serve({ ...base, "/api/hub/sso": () => live,
      "PUT /api/hub/sso": () => new Response(JSON.stringify(CHANGED), { status: 409 }) });
    access();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    const issuer = await screen.findByLabelText(/^Issuer/);
    fireEvent.change(issuer, { target: { value: "https://mine.example" } });
    live = sso("v2", "https://theirs.example"); // a colleague saved in the meantime; a background refresh must not move the form's stamp
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(/changed by someone else/)).toBeTruthy();
    expect(sent[0][2]).toEqual({ version: "v1", issuer: "https://mine.example" }); // only what changed, with the stamp it was opened with
    expect((screen.getByLabelText(/^Issuer/) as HTMLInputElement).value).toBe("https://mine.example");
    // Save mine over it: asks first, then reads fresh and sends the fresh stamp
    fireEvent.click(screen.getByRole("button", { name: "Save mine over it" }));
    fireEvent.click(await screen.findByRole("button", { name: "Save mine" }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1][2]).toEqual({ version: "v2", issuer: "https://mine.example" });
    // Load the saved one instead
    fireEvent.click(await screen.findByRole("button", { name: "Load the saved one" }));
    fireEvent.click(await screen.findByRole("button", { name: "Load it" }));
    await waitFor(() => expect((screen.getByLabelText(/^Issuer/) as HTMLInputElement).value).toBe("https://theirs.example"));
  });

  it("says when the saved one cannot be read, and changes nothing", async () => {
    let down = false;
    const sent = serve({ ...base, "/api/hub/sso": () => (down ? new Response("{}", { status: 500 }) : sso("v1", "https://old.example")),
      "PUT /api/hub/sso": () => { down = true; return new Response(JSON.stringify(CHANGED), { status: 409 }); } });
    access();
    fireEvent.click(await screen.findByRole("button", { name: "Edit" }));
    fireEvent.change(await screen.findByLabelText(/^Issuer/), { target: { value: "https://mine.example" } });
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    fireEvent.click(await screen.findByRole("button", { name: "Save mine over it" }));
    fireEvent.click(await screen.findByRole("button", { name: "Save mine" }));
    expect((await screen.findByText(/could not be read, nothing was changed/)).textContent).toBeTruthy();
    expect(sent).toHaveLength(1);
  });
});

describe("Session settings", () => {
  it("sends only the value that was changed", async () => {
    const sent = serve({ ...base, "/api/hub/session-settings": { idle_minutes: 60, absolute_hours: 12, max_idle_minutes: 1440, max_absolute_hours: 720 } });
    access();
    fireEvent.change(await screen.findByLabelText(/Sign out when not used for/), { target: { value: "45" } });
    fireEvent.click(screen.getByRole("button", { name: "Save timeouts" }));
    await waitFor(() => expect(sent.find(s => s[1] === "/api/hub/session-settings")?.[2]).toEqual({ idle_minutes: 45 }));
  });
});

describe("Assistant rules", () => {
  const rules = (v: string, text: string) => ({ personal_keys: false, team_instructions: text, retention_days: 0, version: v });
  it("sends only what changed, keeps typed text on a refused save, and saves mine with the fresh stamp", async () => {
    grantsFixture.current = [{ role: "admin", app: "assistant", scope: null }];
    let live = rules("a1", "old");
    const sent = serve({ "/api/hub/me": { setup: "done", user: { id: "u" }, grants: [{ role: "admin", app: "assistant", scope: null }], sso: {} }, "/api/assistant/providers": { personal_keys: false, providers: [] }, "/api/assistant/settings": () => live, "/api/assistant/me": { instructions: "" },
      "/api/assistant/connections": [], "/api/hub/my-tokens": [], "/api/assistant/usage": { month: "2026-12", usage: [] }, "/api/hub/apps": { apps: [] },
      "PUT /api/assistant/settings": () => new Response(JSON.stringify(CHANGED), { status: 409 }) });
    mount(<SignedIn.Provider value={null}><AssistantSettings /></SignedIn.Provider>);
    const box = await screen.findByLabelText(/Team instructions/);
    await waitFor(() => expect((box as HTMLTextAreaElement).value).toBe("old"));
    fireEvent.change(box, { target: { value: "mine" } });
    live = rules("a2", "theirs");
    fireEvent.click(screen.getByRole("button", { name: "Save rules" }));
    expect(await screen.findByText(/changed by someone else/)).toBeTruthy();
    expect(sent[0][2]).toEqual({ team_instructions: "mine", version: "a1" });
    expect((screen.getByLabelText(/Team instructions/) as HTMLTextAreaElement).value).toBe("mine");
    fireEvent.click(screen.getByRole("button", { name: "Save mine over it" }));
    fireEvent.click(await screen.findByRole("button", { name: "Save mine" }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1][2]).toEqual({ team_instructions: "mine", version: "a2" });
  });
});

describe("Assistant connections", () => {
  it("sends the stamp with a switch, says a refusal, and repeats the switch on the fresh list", async () => {
    grantsFixture.current = [{ role: "admin", app: "assistant", scope: null }];
    let live = { token_id: "t1", client: "Agent", groups: ["read:kubernetes"], version: "c1" };
    const sent = serve({ "/api/hub/me": { setup: "done", user: { id: "u" }, grants: [{ role: "admin", app: "assistant", scope: null }], sso: {} }, "/api/assistant/providers": { personal_keys: false, providers: [] },
      "/api/assistant/settings": { personal_keys: false, team_instructions: "", retention_days: 0, version: "a" }, "/api/assistant/me": { instructions: "" }, "/api/assistant/connections": () => [live],
      "/api/hub/my-tokens": [{ id: "t1", name: "Laptop", expires_at: "2999-01-01T00:00:00Z", revoked_at: null, last_used_at: null, grants: [{ app: "assistant" }] }],
      "/api/assistant/usage": { month: "2026-12", usage: [] }, "/api/hub/apps": { apps: [] },
      "PUT /api/assistant/connections/t1": () => new Response(JSON.stringify(CHANGED), { status: 409 }) });
    mount(<SignedIn.Provider value={null}><AssistantSettings /></SignedIn.Provider>);
    fireEvent.click(await screen.findByRole("checkbox", { name: /Read Monitoring/ }));
    expect(await screen.findByText(/changed by someone else/)).toBeTruthy();
    expect(sent[0][2]).toMatchObject({ version: "c1", groups: ["read:kubernetes", "read:monitoring"] });
    live = { ...live, groups: ["read:kubernetes", "read:email"], version: "c2" };
    fireEvent.click(screen.getByRole("button", { name: "Save mine over it" }));
    fireEvent.click(await screen.findByRole("button", { name: "Save mine" }));
    await waitFor(() => expect(sent).toHaveLength(2));
    expect(sent[1][2]).toMatchObject({ version: "c2", groups: ["read:email", "read:kubernetes", "read:monitoring"] });
  });
  it("says so when the agent was deleted by someone else, and keeps the page as it is", async () => {
    grantsFixture.current = [{ role: "admin", app: "assistant", scope: null }];
    serve({ "/api/hub/me": { setup: "done", user: { id: "u" }, grants: [{ role: "admin", app: "assistant", scope: null }], sso: {} }, "/api/assistant/providers": { personal_keys: false, providers: [] },
      "/api/assistant/settings": { personal_keys: false, team_instructions: "", retention_days: 0, version: "a" }, "/api/assistant/me": { instructions: "" },
      "/api/assistant/connections": [{ token_id: "t1", client: "Agent", groups: [], version: "c1" }],
      "/api/hub/my-tokens": [{ id: "t1", name: "Laptop", expires_at: "2999-01-01T00:00:00Z", revoked_at: null, last_used_at: null, grants: [{ app: "assistant" }] }],
      "/api/assistant/usage": { month: "2026-12", usage: [] }, "/api/hub/apps": { apps: [] },
      "PUT /api/assistant/connections/t1": () => new Response(JSON.stringify({ detail: { code: "gone", message: "This was deleted by someone else." } }), { status: 404 }) });
    mount(<SignedIn.Provider value={null}><AssistantSettings /></SignedIn.Provider>);
    fireEvent.click(await screen.findByRole("checkbox", { name: /Read Monitoring/ }));
    expect(await screen.findByText(/deleted by someone else. Your text is still here/)).toBeTruthy();
  });
});
