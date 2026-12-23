import { afterEach, describe, it, expect, vi } from "vitest";
import { cleanup, render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { Gate } from "../../App";
import { SESSION_CLOSED } from "../../api/ws";
import { ME_KEY, type Grant, type Me } from "../../api/session";
import { installSessionWatch } from "../../api/sessionWatch";
import { canDo } from "../../api/useCan";

vi.mock("../shell/Shell", () => ({ Shell: () => <div>the shell</div> }));

const sso = { configured: true, provider: "entra", label: "Microsoft Entra ID" };
const user = { id: "u1", kind: "user" as const, name: "Tomas", email: "tomas@example.test", method: "sso" as const, actor: "tomas" };
const me = (o: Partial<Me>): Me => ({ setup: "done", user, grants: [{ role: "admin", app: "omnikrux", scope: null }], sso, ...o });
const json = (status: number, body: unknown) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function mount(m: Me | "down", extra: (url: string, init?: RequestInit) => Response | undefined = () => undefined) {
  const f = vi.fn(async (url: string, init?: RequestInit) => {
    if (url === "/api/hub/me") return m === "down" ? Promise.reject(new TypeError("x")) : json(200, m);
    return extra(url, init) ?? json(500, {});
  });
  vi.stubGlobal("fetch", f);
  const client = new QueryClient();
  render(<QueryClientProvider client={client}><Gate /></QueryClientProvider>);
  return { f, client };
}
afterEach(() => { cleanup(); vi.unstubAllGlobals(); window.location.hash = ""; });

describe("canDo", () => {
  const g = (role: Grant["role"], scope: Grant["scope"] = null, app = "kubernetes"): Grant => ({ role, app, scope });
  it("role satisfaction", () => {
    expect(canDo([g("admin")], "kubernetes", "member")).toBe(true);
    expect(canDo([g("operator")], "kubernetes", "viewer")).toBe(true);
    expect(canDo([g("viewer")], "kubernetes", "operator")).toBe(false);
    expect(canDo([g("auditor")], "kubernetes", "viewer")).toBe(true);
    expect(canDo([g("auditor")], "kubernetes", "operator")).toBe(false);
    expect(canDo([g("member")], "kubernetes", "viewer")).toBe(false);
    expect(canDo([g("admin")], "monitoring", "viewer")).toBe(false);
  });
  it("scope", () => {
    const ns = [g("operator", { cluster: "a", namespace: "x" })];
    expect(canDo(ns, "kubernetes", "operator")).toBe(false);
    expect(canDo(ns, "kubernetes", "operator", { cluster: "a", namespace: "x" })).toBe(true);
    expect(canDo(ns, "kubernetes", "operator", { cluster: "a", namespace: "y" })).toBe(false);
    expect(canDo([g("viewer", { cluster: "a" })], "kubernetes", "viewer", { cluster: "a", namespace: "y" })).toBe(true);
    expect(canDo([g("viewer", { environment: "prod" })], "kubernetes", "viewer", { environment: "dev" })).toBe(false);
  });
});

describe("gate", () => {
  it("shows the app when signed in with grants", async () => { mount(me({})); expect(await screen.findByText("the shell")).toBeTruthy(); });
  it("shows the app when the hub cannot be reached", async () => { mount("down"); expect(await screen.findByText("the shell")).toBeTruthy(); });
  it("shows no access with who you are", async () => {
    mount(me({ grants: [] }));
    expect(await screen.findByText(/signed in as tomas@example.test/)).toBeTruthy();
    expect(screen.getByRole("button", { name: "Sign out" })).toBeTruthy();
  });
  it("shows sign in with the SSO button going to the provider", async () => {
    window.location.hash = "#/pods";
    mount(me({ user: null, grants: [] }));
    await screen.findByRole("button", { name: "Sign in with Microsoft Entra ID" });
    const assign = vi.fn();
    vi.stubGlobal("location", { ...window.location, hash: "#/pods", assign });
    await userEvent.click(screen.getByRole("button", { name: /Sign in with/ }));
    expect(assign).toHaveBeenCalledWith("/api/hub/signin/sso?next=%23%2Fpods");
  });
  it("shows the password form directly when SSO is not configured, and goes to the page asked for", async () => {
    window.location.hash = "#/calendar";
    mount(me({ user: null, grants: [], sso: { configured: false, provider: null, label: null } }), (url) =>
      url === "/api/hub/signin/break-glass" ? json(200, { ok: true }) : undefined);
    await userEvent.type(await screen.findByLabelText("Email or username"), "bg");
    await userEvent.type(screen.getByLabelText("Password"), "pw");
    expect(screen.queryByRole("button", { name: /Sign in with/ })).toBeNull();
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(window.location.hash).toBe("#/calendar"));
  });
  it("keeps the page asked for on the way through the password form", async () => {
    window.location.hash = "#/audit";
    mount(me({ user: null, grants: [] }), (url) => url === "/api/hub/signin/break-glass" ? json(200, { ok: true }) : undefined);
    await userEvent.click(await screen.findByRole("link", { name: "Sign in with a password" }));
    await userEvent.type(await screen.findByLabelText("Email or username"), "bg");
    await userEvent.type(screen.getByLabelText("Password"), "pw");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    await waitFor(() => expect(window.location.hash).toBe("#/audit"));
  });
  it("shows the provider error from the address and cleans it", async () => {
    window.location.hash = "#/signin?error=Your%20account%20is%20disabled";
    mount(me({ user: null, grants: [] }));
    expect((await screen.findByRole("alert")).textContent).toBe("Your account is disabled");
    expect(window.location.hash).toBe("#/signin");
  });
  it("break-glass posts and shows the server message", async () => {
    window.location.hash = "#/signin/break-glass";
    const { f } = mount(me({ user: null, grants: [] }), (url) => url === "/api/hub/signin/break-glass" ? json(401, { detail: { code: "bad_sign_in", message: "Those details did not match." } }) : undefined);
    await userEvent.type(await screen.findByLabelText("Email or username"), "bg");
    await userEvent.type(screen.getByLabelText("Password"), "pw");
    await userEvent.type(screen.getByLabelText("6-digit code"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Those details did not match.");
    const call = f.mock.calls.find(([u]) => u === "/api/hub/signin/break-glass")!;
    expect(JSON.parse(String(call[1]?.body))).toEqual({ username: "bg", password: "pw", code: "123456" });
  });
  it("break-glass asks for an authenticator when the server says to enrol, then sends the key", async () => {
    window.location.hash = "#/signin/break-glass";
    let n = 0;
    const { f } = mount(me({ user: null, grants: [] }), (url) => url === "/api/hub/signin/break-glass"
      ? (n++ === 0 ? json(200, { enrol: { totp_key: "ABCDEFGHIJKLMNOP", otpauth: "otpauth://totp/x" } }) : json(401, { detail: { code: "bad_sign_in", message: "Wrong code." } }))
      : undefined);
    await userEvent.type(await screen.findByLabelText("Email or username"), "bg");
    await userEvent.type(screen.getByLabelText("Password"), "pw");
    await userEvent.click(screen.getByRole("button", { name: "Sign in" }));
    expect(await screen.findByText("ABCD EFGH IJKL MNOP")).toBeTruthy();
    await userEvent.type(screen.getByLabelText("6-digit code from the app"), "654321");
    await userEvent.click(screen.getByRole("button", { name: "Add and sign in" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Wrong code.");
    const calls = f.mock.calls.filter(([u]) => u === "/api/hub/signin/break-glass").map((c) => JSON.parse(String(c[1]?.body)));
    expect(calls).toEqual([{ username: "bg", password: "pw", code: "" }, { username: "bg", password: "pw", code: "654321", totp_key: "ABCDEFGHIJKLMNOP" }]);
  });
  it("setup without an authenticator code sends no key", async () => {
    const { f } = mount(me({ setup: "needed", user: null, grants: [] }), (url) =>
      url === "/api/hub/setup/check" ? json(200, { totp_key: "ABCDEFGHIJKLMNOP", otpauth: "otpauth://totp/x" })
      : url === "/api/hub/setup" ? json(422, { detail: { code: "weak_password", message: "Use a longer password." } }) : undefined);
    await userEvent.type(await screen.findByLabelText("Setup code"), "AAAA-BBBB-CCCC");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    await userEvent.type(await screen.findByLabelText("Username"), "bg");
    await userEvent.type(screen.getByLabelText("Password"), "short-but-long-enough");
    await userEvent.type(screen.getByLabelText("Password again"), "short-but-long-enough");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    await screen.findByRole("alert");
    const call = f.mock.calls.find(([u]) => u === "/api/hub/setup")!;
    expect(JSON.parse(String(call[1]?.body))).toEqual({ code: "AAAA-BBBB-CCCC", username: "bg", password: "short-but-long-enough" });
  });
  it("setup checks the code, then creates the account", async () => {
    const { f } = mount(me({ setup: "needed", user: null, grants: [] }), (url) =>
      url === "/api/hub/setup/check" ? json(200, { totp_key: "ABCDEFGHIJKLMNOP", otpauth: "otpauth://totp/x" })
      : url === "/api/hub/setup" ? json(422, { detail: { code: "weak_password", message: "Use a longer password." } }) : undefined);
    await userEvent.type(await screen.findByLabelText("Setup code"), "AAAA-BBBB-CCCC");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    expect(await screen.findByText("ABCD EFGH IJKL MNOP")).toBeTruthy();
    expect(screen.getByRole("img", { name: "QR code for the authenticator app" }).querySelector("svg")).toBeTruthy();
    await userEvent.type(screen.getByLabelText("Username"), "bg");
    await userEvent.type(screen.getByLabelText("Password"), "short-but-long-enough");
    await userEvent.type(screen.getByLabelText("Password again"), "short-but-long-enough");
    await userEvent.type(screen.getByLabelText(/6-digit code/), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect((await screen.findByRole("alert")).textContent).toBe("Use a longer password.");
    const call = f.mock.calls.find(([u]) => u === "/api/hub/setup")!;
    expect(JSON.parse(String(call[1]?.body))).toMatchObject({ code: "AAAA-BBBB-CCCC", username: "bg", totp_key: "ABCDEFGHIJKLMNOP", totp_code: "123456" });
  });
});

describe("setup passwords", () => {
  it("refuses two different passwords before sending anything", async () => {
    const { f } = mount(me({ setup: "needed", user: null, grants: [] }), (url) =>
      url === "/api/hub/setup/check" ? json(200, { totp_key: "ABCDEFGHIJKLMNOP", otpauth: "otpauth://totp/x" }) : undefined);
    await userEvent.type(await screen.findByLabelText("Setup code"), "AAAA-BBBB-CCCC");
    await userEvent.click(screen.getByRole("button", { name: "Continue" }));
    await userEvent.type(await screen.findByLabelText("Username"), "bg");
    await userEvent.type(screen.getByLabelText("Password"), "long-enough-password");
    await userEvent.type(screen.getByLabelText("Password again"), "long-enough-passwore");
    await userEvent.click(screen.getByRole("button", { name: "Create account" }));
    expect((await screen.findByRole("alert")).textContent).toBe("The two passwords are not the same.");
    expect(f.mock.calls.some(([u]) => u === "/api/hub/setup")).toBe(false);
  });
});

describe("invite link", () => {
  const key = { totp_key: "ABCDEFGHIJKLMNOP", otpauth: "otpauth://totp/x" };
  it("sets a password and an authenticator, then signs in", async () => {
    window.location.hash = "#/invite/secret-abcdefghijklmnopqrstu";
    const { f } = mount(me({ user: null, grants: [], sso: { configured: false } as Me["sso"] }), (url) =>
      url === "/api/hub/signin/invite/check" ? json(200, { email: "ana@example.test", name: "Ana", reset: false, ...key })
      : url === "/api/hub/signin/invite" ? json(200, {}) : undefined);
    expect(await screen.findByText("Welcome, Ana")).toBeTruthy();
    await userEvent.type(screen.getByLabelText("Password"), "a long enough password");
    await userEvent.type(screen.getByLabelText("Password again"), "a long enough password");
    await userEvent.type(screen.getByLabelText("6-digit code from the app"), "123456");
    await userEvent.click(screen.getByRole("button", { name: "Join and sign in" }));
    await waitFor(() => expect(window.location.hash).toBe("#/today"));
    const sent = f.mock.calls.filter(([u]) => u === "/api/hub/signin/invite").map((c) => JSON.parse(String(c[1]?.body)));
    expect(sent).toEqual([{ token: "secret-abcdefghijklmnopqrstu", password: "a long enough password", totp_key: key.totp_key, code: "123456" }]);
  });
  it("says so when the link was used or has expired", async () => {
    window.location.hash = "#/invite/used-abcdefghijklmnopqrstuv";
    mount(me({ user: null, grants: [] }), (url) => url === "/api/hub/signin/invite/check" ? json(410, { detail: { code: "invite_gone", message: "This invite link was used or has expired." } }) : undefined);
    expect(await screen.findByText("This invite link doesn't work")).toBeTruthy();
    expect(screen.getByText("This invite link was used or has expired.")).toBeTruthy();
  });
  it("asks a signed-in browser to sign out first", async () => {
    window.location.hash = "#/invite/other-abcdefghijklmnopqrstu";
    const { f } = mount(me({}));
    expect(await screen.findByText("Sign out to accept this invite")).toBeTruthy();
    expect(screen.getByText(/You are signed in as tomas@example\.test\. Sign out to accept this invite/)).toBeTruthy();
    expect(f.mock.calls.some(([u]) => u === "/api/hub/signin/invite/check")).toBe(false);
  });
  it("opens an invite pasted into a signed-out tab that shows the sign-in form", async () => {
    window.location.hash = "#/signin";
    mount(me({ user: null, grants: [], sso: { configured: false } as Me["sso"] }), (url) =>
      url === "/api/hub/signin/invite/check" ? json(200, { email: "ana@example.test", name: "Ana", reset: false, ...key }) : undefined);
    await screen.findByLabelText("Password");
    history.replaceState(null, "", "#/invite/secret-abcdefghijklmnopqrstu");
    window.dispatchEvent(new PopStateEvent("popstate"));  // what a browser fires first on a typed address
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    expect(await screen.findByText("Welcome, Ana")).toBeTruthy();
  });
  it("opens the invite pasted into a signed-in tab, though the shell rewrites the address on popstate", async () => {
    mount(me({}));
    await screen.findByText("the shell");
    // What the shell's history does on Back or a typed address: the app's own address goes back in.
    const shell = () => history.replaceState(null, "", "#/today");
    window.addEventListener("popstate", shell);
    history.replaceState(null, "", "#/invite/other-abcdefghijklmnopqrstu");
    window.dispatchEvent(new PopStateEvent("popstate"));
    window.dispatchEvent(new HashChangeEvent("hashchange"));
    expect(await screen.findByText("Sign out to accept this invite")).toBeTruthy();
    expect(window.location.hash).toBe("#/invite/other-abcdefghijklmnopqrstu");
    window.removeEventListener("popstate", shell);
  });
});

describe("session watch", () => {
  it("asks for me again on a signed_out answer and still returns the response", async () => {
    const orig = window.fetch;
    const base = vi.fn(async () => json(401, { detail: { code: "signed_out", message: "Sign in." } }));
    window.fetch = base as unknown as typeof fetch;
    const client = new QueryClient();
    const spy = vi.spyOn(client, "invalidateQueries");
    installSessionWatch(client);
    const res = await fetch("/api/clusters");
    expect(res.status).toBe(401);
    await waitFor(() => expect(spy).toHaveBeenCalledWith({ queryKey: ME_KEY }));
    window.dispatchEvent(new Event(SESSION_CLOSED));
    await waitFor(() => expect(spy).toHaveBeenCalledTimes(2));
    window.fetch = orig;
  });
});
