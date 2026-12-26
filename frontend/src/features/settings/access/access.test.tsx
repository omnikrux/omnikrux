import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import AccessSettings from "./AccessSettings";
import { grantsFixture } from "../../../test/grants";
import { SignedIn, SignedInGrants, type Me } from "../../../api/session";

const grant = { id: "g1", subject_kind: "group", subject: "platform", role: "operator", app: "monitoring", scope: null };

const compliance = {
  on: true, scan_id: "scan-1", changed_at: "2026-12-12T10:00:00+00:00", changed_by: "compliance", reason: null,
  settings: [{ id: "idle_timeout", title: "Idle timeout in minutes", value: 30, on_requires: "30 minutes or less" }, { id: "audit_retention", title: "Audit retention in days (0: for ever)", value: 0, on_requires: "For ever, or at least 400 days" }, { id: "x1", title: "Break glass", value: true, on_requires: "A break raises an alert" }, { id: "x2", title: "Sign-in", value: true, on_requires: "OIDC only" }],
  checks: [{ id: "sso", title: "Single sign-on configured", value: false }],
  plain_connections: [{ kind: "mail", id: "m1", name: "ana@example.com" }],
};

function serve(role: "admin" | "viewer", refuseDelete = false, user: Me["user"] = null, more: Record<string, unknown> = {}) {
  grantsFixture.current = [{ role, app: "omnikrux", scope: null }];
  const sent: [string, string, unknown][] = [];
  const answers: Record<string, unknown> = {
    "/api/hub/me": { setup: "done", user: { id: "u" }, grants: [{ role, app: "omnikrux", scope: null }], sso: {} },
    "/api/hub/people": { users: [{ id: "bg", kind: "break_glass", name: "bg-admin", username: "bg-admin", email: null, groups: [], last_seen_at: null }], grants: [grant] },
    "/api/hub/sso": { configured: false, provider: null, label: null, settings: null, redirect_uri: "https://console.example/api/hub/signin/sso/callback" },
    "/api/hub/tokens": [],
    "/api/hub/invites": [],
    "/api/hub/session-settings": { idle_minutes: 60, absolute_hours: 12, max_idle_minutes: 1440, max_absolute_hours: 720 },
    "/api/hub/compliance": compliance,
    "/api/hub/apps": { apps: [] },
    "/api/clusters": [],
    "/api/hub/me/totp/new": { totp_key: "ABCDEFGHIJKLMNOP", otpauth: "otpauth://totp/x" },
    ...more,
  };
  vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) => {
    const method = init?.method ?? "GET";
    if (method !== "GET") sent.push([method, String(input), init?.body ? JSON.parse(String(init.body)) : null]);
    if (method === "DELETE" && refuseDelete) return new Response(JSON.stringify({ detail: "You may not do that." }), { status: 403 });
    if (answers[String(input)] instanceof Error && method === "GET") return new Response(JSON.stringify({ detail: (answers[String(input)] as Error).message }), { status: 500 });
    return method === "DELETE" ? new Response(null, { status: 204 }) : new Response(JSON.stringify(answers[`${method} ${input}`] ?? answers[String(input)] ?? {}), { status: method === "POST" ? 201 : 200 });
  }));
  render(<QueryClientProvider client={new QueryClient()}><SignedIn.Provider value={user}>{(["account", "people", "tokens", "sign-in", "compliance"] as const).map(page => <AccessSettings key={page} page={page} />)}</SignedIn.Provider></QueryClientProvider>);
  return sent;
}

afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

describe("People and roles", () => {
  it("invites a person who looks at everything and shows the link once", async () => {
    const invite = { id: "i1", email: "ana@example.test", name: "Ana", grants: [], reset: false, created_by: "bg-admin", created_at: "2026-12-17T10:00:00+00:00", expires_at: "2026-12-19T10:00:00+00:00" };
    const sent = serve("admin", false, null, { "POST /api/hub/invites": { invite, link: "https://console.example/#/invite/s3cret" } });
    fireEvent.click(await screen.findByRole("button", { name: "Invite a person" }));
    fireEvent.change(screen.getByLabelText(/^Email/), { target: { value: "ana@example.test" } });
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Ana" } });
    expect(screen.getByRole("radio", { name: /Looks at everything/ })).toHaveProperty("checked", true);
    expect(screen.getByText(/Single sign-on is still the better way/)).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Create invite link" }));
    expect(await screen.findByLabelText("Invite link")).toHaveProperty("value", "https://console.example/#/invite/s3cret");
    const [method, url, body] = sent[0] as [string, string, { email: string; grants: { role: string }[] }];
    expect([method, url, body.email]).toEqual(["POST", "/api/hub/invites", "ana@example.test"]);
    expect(body.grants.length).toBeGreaterThan(1);
    // Looking at everything also reads the audit log.
    expect(body.grants.filter(g => g.role !== "viewer")).toEqual([{ role: "auditor", app: "omnikrux" }]);
  });

  it("sends people to single sign-on when it is on", async () => {
    serve("admin", false, null, { "/api/hub/sso": { configured: true, provider: "entra", label: "Microsoft Entra ID", settings: null, redirect_uri: "x" } });
    fireEvent.click(await screen.findByRole("button", { name: "Invite a person" }));
    expect(await screen.findByText(/sign in with Microsoft Entra ID/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: "Create invite link" })).toBeNull();
  });

  it("shows everything read only to someone who is not an admin", async () => {
    serve("viewer");
    await screen.findByText("platform");
    await screen.findByLabelText(/Sign out when not used for/);
    expect(screen.queryByRole("button", { name: /Add grant|Invite a person|Create token|Set up|Save timeouts|More for/ })).toBeNull();
    expect(screen.getByLabelText(/Sign out when not used for/)).toHaveProperty("disabled", true);
  });

  it("saves an edited grant by adding the new one, then removing the old one", async () => {
    const sent = serve("admin");
    fireEvent.click(await screen.findByRole("button", { name: /Operator\s*Monitoring/ }));
    fireEvent.click(screen.getByRole("radio", { name: /^Viewer/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save grant" }));
    await waitFor(() => expect(sent).toEqual([
      ["POST", "/api/hub/grants", { subject_kind: "group", subject: "platform", role: "viewer", app: "monitoring" }],
      ["DELETE", "/api/hub/grants/g1", null],
    ]));
  });

  it("removes a person after a confirmation that says what goes and what stays, never yourself", async () => {
    const users = [
      { id: "bg", kind: "break_glass", name: "bg-admin", username: "bg-admin", email: null, groups: [], last_seen_at: null },
      { id: "a1", kind: "sso", name: "Ana", email: "ana@example.test", groups: [], last_seen_at: null },
      { id: "u", kind: "sso", name: "Me", email: "me@example.test", groups: [], last_seen_at: null },
    ];
    const sent = serve("admin", false, { id: "u", kind: "user", name: "Me", email: null, method: "sso", actor: "me" }, { "/api/hub/people": { users, grants: ["a1", "u"].map(id => ({ id: `g-${id}`, subject_kind: "user", subject: id, role: "viewer", app: "monitoring", scope: null })) } });
    fireEvent.click(await screen.findByRole("button", { name: "More for Me" }));
    expect(screen.queryByRole("menuitem", { name: "Remove person" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "More for bg-admin" }));
    expect(screen.queryByRole("menuitem", { name: "Remove person" })).toBeNull();
    fireEvent.click(screen.getByRole("button", { name: "More for Ana" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "Remove person" }));
    const dialog = screen.getByRole("alertdialog", { name: "Remove Ana from OmniKrux?" });
    expect(dialog.textContent).toMatch(/Goes: .*sessions.*tokens.*invites and reset links \(also the ones they made\).*grant.*accounts only they use\. A shared account goes to someone who already uses it and can open Accounts, or else goes too\. Stays: the audit history.*alert channels/);
    expect(sent).toEqual([]);
    fireEvent.click(within(dialog).getByRole("button", { name: "Remove person" }));
    await screen.findByText("Ana was removed.");
    expect(sent).toEqual([["DELETE", "/api/hub/people/a1", null]]);
  });

  it("tells someone who is not an admin which role they have and who to ask", async () => {
    serve("viewer");
    expect((await screen.findAllByRole("note")).map(n => n.textContent)).toContain("You have Viewer on OmniKrux. Changes here need Admin. Ask an administrator.");
  });

  it("puts focus back on the row menu after Cancel in a question", async () => {
    const sent = serve("admin");
    const more = await screen.findByRole("button", { name: "More for bg-admin" });
    fireEvent.click(more);
    fireEvent.click(screen.getByRole("menuitem", { name: "End sessions" }));
    fireEvent.click(within(screen.getByRole("alertdialog", { name: "Sign bg-admin out everywhere?" })).getByRole("button", { name: "Cancel" }));
    await waitFor(() => expect(screen.queryByRole("alertdialog")).toBeNull());
    await waitFor(() => expect(document.activeElement).toBe(more));
    expect(sent).toEqual([]);
  });

  it("ends a person's sessions after a confirmation", async () => {
    const sent = serve("admin");
    fireEvent.click(await screen.findByRole("button", { name: "More for bg-admin" }));
    fireEvent.click(screen.getByRole("menuitem", { name: "End sessions" }));
    expect(sent).toEqual([]);
    fireEvent.click(within(screen.getByRole("alertdialog", { name: "Sign bg-admin out everywhere?" })).getByRole("button", { name: "End sessions" }));
    await screen.findByText("bg-admin is signed out everywhere.");
    expect(sent).toEqual([["DELETE", "/api/hub/people/bg/sessions", null]]);
  });

  it("shows compliance mode as facts and turns it off only with the typed words and a reason", async () => {
    const sent = serve("admin");
    expect(await screen.findByText(/after scan scan-1/)).toBeTruthy();
    expect(screen.getByText("For ever")).toBeTruthy();
    expect(screen.getByText("Idle timeout")).toBeTruthy();
    expect(screen.getByText("30 minutes")).toBeTruthy();
    expect(screen.getByText("30 minutes or less")).toBeTruthy();
    expect(screen.getByText("A break raises an alert")).toBeTruthy();
    expect(screen.getByText("OIDC only")).toBeTruthy();
    expect(screen.getByText("ana@example.com")).toBeTruthy();
    const button = screen.getByRole("button", { name: "Turn off compliance mode" });
    fireEvent.change(screen.getByLabelText("Reason"), { target: { value: "moving clusters" } });
    fireEvent.change(screen.getByLabelText(/Type turn off/), { target: { value: "turn of" } });
    expect(button).toHaveProperty("disabled", true);
    fireEvent.change(screen.getByLabelText(/Type turn off/), { target: { value: " Turn Off " } });
    fireEvent.click(button);
    await waitFor(() => expect(sent).toEqual([["POST", "/api/hub/compliance/off", { confirm: " Turn Off ", reason: "moving clusters" }]]));
  });

  it("offers no switch to someone who is not an admin, and none to turn it on", async () => {
    serve("viewer");
    await screen.findByText(/after scan scan-1/);
    expect(screen.queryByRole("button", { name: /compliance mode/i })).toBeNull();
  });

  it("offers a break-glass admin without an authenticator to add one", async () => {
    const sent = serve("admin", false, { id: "bg", kind: "user", name: "bg-admin", email: null, method: "break_glass", actor: "bg-admin (break-glass)", totp: false });
    fireEvent.click(await screen.findByRole("button", { name: "Add an authenticator" }));
    expect(await screen.findByText("ABCD EFGH IJKL MNOP")).toBeTruthy();
    fireEvent.change(screen.getByLabelText("6-digit code from the app"), { target: { value: "123456" } });
    fireEvent.click(screen.getByRole("button", { name: "Add authenticator" }));
    await waitFor(() => expect(sent).toEqual([["POST", "/api/hub/me/totp/new", null], ["PUT", "/api/hub/me/totp", { totp_key: "ABCDEFGHIJKLMNOP", code: "123456" }]]));
  });

  it("shows a failed directory read as failed, keeps the last list, and never shows the secret", async () => {
    const readAt = new Date(Date.now() - 3600_000).toISOString();
    const directory = {
      provider: "entra", supported: true, reuses_sign_in: true, reading: false,
      settings: { client_id: null, admin_email: null, group: "g1", secret_saved: true },
      read_at: readAt, error: "The directory answered 403.", failed_at: new Date().toISOString(),
      people: 40, counted: 12, signed_in: 9, groups: [{ id: "g1", name: "Staff" }],
    };
    const sent = serve("admin", false, null, { "/api/hub/sso/directory": directory });
    expect((await screen.findByText(/failed: The directory answered 403/)).textContent).toContain("is kept");
    expect(screen.getByText("Last read failed")).toBeTruthy();
    expect(screen.getByText("12 in Staff")).toBeTruthy();
    expect(screen.getByText("9 of 12")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "Read now" }));
    await waitFor(() => expect(sent).toEqual([["POST", "/api/hub/sso/directory/read", null]]));
    fireEvent.click(screen.getByRole("button", { name: "Edit" }));
    expect(screen.getByText(/A secret is saved and is never shown/)).toBeTruthy();
    expect(screen.getByLabelText(/^Client secret/)).toHaveProperty("value", "");
    fireEvent.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() => expect(sent[1]).toEqual(["PUT", "/api/hub/sso/directory", { provider: "entra" }]));
  });

  it("says plainly when the sign-in provider has no directory to read", async () => {
    serve("admin", false, null, { "/api/hub/sso/directory": { provider: "oidc", supported: false, reuses_sign_in: false, reading: false, settings: null, read_at: null, error: null, failed_at: null, people: 0, counted: 0, signed_in: 0, groups: [] } });
    expect(await screen.findByText(/has no directory OmniKrux reads/)).toBeTruthy();
    expect(screen.queryByRole("button", { name: /directory read/ })).toBeNull();
  });

  it("keeps the drawer open and says why when removing the old grant fails", async () => {
    serve("admin", true);
    fireEvent.click(await screen.findByRole("button", { name: /Operator\s*Monitoring/ }));
    fireEvent.click(screen.getByRole("radio", { name: /^Viewer/ }));
    fireEvent.click(screen.getByRole("button", { name: "Save grant" }));
    expect((await screen.findByRole("alert")).textContent).toContain("You may not do that.");
    expect(screen.getByRole("dialog")).toBeTruthy();
  });
});

describe("Service tokens", () => {
  it("keeps the one-time token on screen when the dimmed page is clicked", async () => {
    serve("admin", false, null, { "POST /api/hub/tokens": { token: "okx_secret_value" } });
    fireEvent.click(await screen.findByRole("button", { name: "Create token" }));
    fireEvent.change(await screen.findByLabelText("Name"), { target: { value: "ci" } });
    await waitFor(() => expect((screen.getAllByRole("button", { name: "Create token" }).pop() as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(screen.getAllByRole("button", { name: "Create token" }).pop()!);
    const field = await screen.findByLabelText("Token");
    expect((field as HTMLInputElement).value).toBe("okx_secret_value");
    fireEvent.click(document.querySelector("[class*=overlay]")!);
    expect(screen.queryByLabelText("Token")).not.toBeNull();
  });
});

describe("A refresh that fails", () => {
  const failing = (url: string, on: () => boolean) => {
    const base = globalThis.fetch;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) =>
      on() && String(input) === url && (init?.method ?? "GET") === "GET" ? new Response(JSON.stringify({ detail: "The hub is busy." }), { status: 500 }) : base(input, init)));
  };

  it("keeps a one-time invite link on screen", async () => {
    const invite = { id: "i1", email: "ana@example.test", name: "Ana", grants: [], reset: false, created_by: "bg-admin", created_at: "2026-12-17T10:00:00+00:00", expires_at: "2026-12-19T10:00:00+00:00" };
    let broken = false;
    serve("admin", false, null, { "POST /api/hub/invites": { invite, link: "https://console.example/#/invite/s3cret" } });
    failing("/api/hub/people", () => broken);
    fireEvent.click(await screen.findByRole("button", { name: "Invite a person" }));
    fireEvent.change(screen.getByLabelText(/^Email/), { target: { value: "ana@example.test" } });
    fireEvent.change(screen.getByLabelText("Name"), { target: { value: "Ana" } });
    broken = true;
    fireEvent.click(screen.getByRole("button", { name: "Create invite link" }));
    expect(await screen.findByText(/This could not be refreshed/)).toBeTruthy();
    expect(screen.getByLabelText("Invite link")).toHaveProperty("value", "https://console.example/#/invite/s3cret");
  });

  it("says that open invites could not be read", async () => {
    serve("admin", false, null, { "/api/hub/invites": new Error("The hub is busy.") });
    expect(await screen.findByText(/Open invites could not be read/)).toBeTruthy();
  });

  it("watches a running directory read until it ends", async () => {
    const directory = {
      provider: "entra", supported: true, reuses_sign_in: true, reading: true,
      settings: { client_id: null, admin_email: null, group: null, secret_saved: true },
      read_at: null, error: null, failed_at: null, people: 0, counted: 0, signed_in: 0, groups: [],
    };
    const more: Record<string, unknown> = { "/api/hub/sso/directory": directory };
    serve("admin", false, null, more);
    const base = globalThis.fetch;
    let reads = 0;
    vi.stubGlobal("fetch", vi.fn(async (input: RequestInfo, init?: RequestInit) =>
      String(input) === "/api/hub/sso/directory" && ++reads > 0 ? new Response(JSON.stringify({ ...directory, reading: false })) : base(input, init)));
    await screen.findByRole("button", { name: "Reading…" });
    expect(await screen.findByRole("button", { name: "Read now" }, { timeout: 5000 })).toHaveProperty("disabled", false);
  }, 10000);
});

describe("Read tokens", () => {
  const me = { id: "u", kind: "user", name: "Me", email: null, method: "sso", actor: "me" } as Me["user"];
  const held = [{ app: "monitoring", role: "viewer", scope: {} }, { app: "secops", role: "operator", scope: {} }, { app: "email", role: "admin", scope: {} }] as never[];
  const mine = [{ id: "r1", name: "weekly report", expires_at: "2099-01-01T00:00:00Z", revoked_at: null, last_used_at: null, read_only: true, grants: [{ app: "monitoring" }] },
    { id: "a1", name: "my agent", expires_at: "2099-01-01T00:00:00Z", revoked_at: null, last_used_at: null, read_only: false, grants: [{ app: "assistant" }] }];
  function account(more: Record<string, unknown> = {}) {
    const sent = serve("viewer", false, me, { "/api/hub/my-tokens": mine, ...more });
    cleanup(); // the same answers, on My account alone with this person's own grants
    render(<QueryClientProvider client={new QueryClient()}><SignedIn.Provider value={me}><SignedInGrants.Provider value={held}><AccessSettings page="account" /></SignedInGrants.Provider></SignedIn.Provider></QueryClientProvider>);
    return sent;
  }

  it("lists only read tokens and offers only the apps the person can read", async () => {
    account();
    expect(await screen.findByText("weekly report")).toBeTruthy();
    expect(screen.queryByText("my agent")).toBeNull(); // an agent token stays on the Assistant page
    fireEvent.click(screen.getByRole("button", { name: "Create read token" }));
    const apps = within(screen.getByRole("group", { name: "Apps it reads" })).getAllByRole("checkbox").map(b => b.closest("label")!.textContent);
    expect(apps).toEqual(["Monitoring", "Security"]); // no Email, no Kubernetes
    expect(screen.getByText("Pick at least one app.")).toBeTruthy();
  });

  it("shows the secret once with an example that does not hold it", async () => {
    const sent = account({ "POST /api/hub/my-tokens": { id: "r2", token: "okx_read_secret" } });
    fireEvent.click(await screen.findByRole("button", { name: "Create read token" }));
    const dialog = screen.getByRole("dialog");
    const create = within(dialog).getByRole("button", { name: "Create read token" }) as HTMLButtonElement;
    fireEvent.change(within(dialog).getByLabelText("Name"), { target: { value: "sheet" } });
    expect(create.disabled).toBe(true); // no app picked yet
    fireEvent.click(within(dialog).getByRole("checkbox", { name: "Security" }));
    fireEvent.click(create);
    expect(((await screen.findByLabelText("Token")) as HTMLInputElement).value).toBe("okx_read_secret");
    const curl = (screen.getByLabelText("Example command") as HTMLTextAreaElement).value;
    expect(curl).toContain("$OMNIKRUX_TOKEN");
    expect(curl).toContain("/api/secops/findings");
    expect(curl).not.toContain("okx_read_secret");
    expect(sent).toContainEqual(["POST", "/api/hub/my-tokens", { name: "sheet", expires_in_days: 90, apps: ["secops"] }]);
  });

  it("asks before it revokes one", async () => {
    const sent = account();
    fireEvent.click(await screen.findByRole("button", { name: "Revoke" }));
    expect(await screen.findByText("Revoke weekly report?")).toBeTruthy();
    expect(sent.filter(([m]) => m === "DELETE")).toEqual([]);
    fireEvent.click(within(screen.getByRole("alertdialog", { name: "Revoke weekly report?" })).getByRole("button", { name: "Revoke" }));
    await waitFor(() => expect(sent).toContainEqual(["DELETE", "/api/hub/my-tokens/r1", null]));
  });

  it("shows read only on a read token in the admin list", async () => {
    serve("admin", false, null, { "/api/hub/tokens": [{ ...mine[0], created_by: "Me", created_at: "2026-12-01T00:00:00Z", grants: [{ role: "viewer", app: "monitoring", scope: null }] }] });
    expect(await screen.findByText("Read only")).toBeTruthy();
  });
});
