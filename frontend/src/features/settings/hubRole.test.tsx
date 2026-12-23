import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { SettingsView } from "./SettingsView";
import { KINDS } from "../../test/kinds";
import { grantsFixture } from "../../test/grants";
import { hubApp, hubFixture } from "../../test/hubApps";

const fetched = vi.fn((_path: string) => Promise.resolve(new Response("[]", { status: 200, headers: { "content-type": "application/json" } })));
const asked = () => fetched.mock.calls.map(c => c[0]);
const view = (tab?: "look" | "cloud-accounts" | "channels" | "encryption" | "address" | "audit") => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><SettingsView kinds={KINDS.kinds} tab={tab} /></QueryClientProvider>);
const heading = (name: string) => screen.queryByRole("heading", { name });

beforeEach(() => {
  fetched.mockClear();
  vi.stubGlobal("fetch", fetched);
  hubFixture.current = { hub: { version: "0.1.0" }, apps: [hubApp("kubernetes"), hubApp("monitoring")], available: [] };
  // Bob: a role on an app, none on OmniKrux itself.
  grantsFixture.current = [{ app: "kubernetes", role: "admin", scope: {} }];
});
afterEach(() => { cleanup(); vi.unstubAllGlobals(); });

/** A page link: only the open group shows its pages, so look through the groups. */
const link = (name: string) => {
  for (const group of ["Connections", "System", "People", "You"]) {
    const g = screen.queryByRole("link", { name: group });
    if (g) fireEvent.click(g);
    const l = screen.queryByRole("link", { name });
    if (l?.classList.contains("okx-pages__pill")) return l;
  }
  return null;
};

it.each(["cloud-accounts", "channels", "encryption", "address"] as const)("without a role on OmniKrux there is no %s page, and nothing is asked for", tab => {
  view(tab);
  for (const name of ["Cloud accounts", "Channels", "Address and secret key"]) expect(link(name)).toBeNull();
  for (const name of ["Cloud accounts", "Channels", "Public address", "Secret key"]) expect(heading(name)).toBeNull();
  for (const path of ["/api/hub/channels", "/api/hub/address", "/api/settings", "/api/cloud/logins"]) expect(asked()).not.toContain(path);
});

it("shows the hub pages to a Viewer on OmniKrux", () => {
  grantsFixture.current = [{ app: "omnikrux", role: "viewer", scope: {} }];
  view("encryption");
  for (const name of ["Cloud accounts", "Channels", "Address and secret key"]) expect(link(name)).toBeTruthy();
  expect(heading("Secret key")).toBeTruthy();
});

it("a link to a hidden page says so, and Mail and calendars opens to a role on Email", () => {
  view("channels");
  expect(screen.getByRole("status").textContent).toBe("Your roles do not open Channels. Ask an administrator.");
  expect(link("Mail and calendars")).toBeNull();
  cleanup();
  grantsFixture.current = [{ app: "email", role: "viewer", scope: {} }];
  hubFixture.current = { hub: { version: "0.1.0" }, apps: ["kubernetes", "monitoring", "email"].map((id) => hubApp(id)), available: [] };
  view("look");
  expect(link("Mail and calendars")).toBeTruthy();
});

it("a Viewer sees a changeable page read only, with the reason", () => {
  grantsFixture.current = [{ app: "omnikrux", role: "viewer", scope: {} }];
  const { container } = view("channels");
  expect(screen.getByText(/Changing it needs Admin on OmniKrux/)).toBeTruthy();
  expect(container.querySelector("[class*=readOnly] select, [class*=readOnly] input, [class*=readOnly] button:not([data-reads])")).toBeTruthy();
  for (const e of container.querySelectorAll<HTMLButtonElement>("[class*=readOnly] select, [class*=readOnly] input, [class*=readOnly] button:not([data-reads])")) expect(e.disabled).toBe(true);
});

it.each([["channels", "Retry channels", "/api/hub/channels"], ["address", "Retry address", "/api/hub/address"], ["encryption", "Retry encryption settings", "/api/settings"]] as const)("a Viewer can still retry a failed read on %s", async (tab, label, path) => {
  grantsFixture.current = [{ app: "omnikrux", role: "viewer", scope: {} }];
  fetched.mockImplementation((p: string) => Promise.resolve(new Response(p.startsWith(path) ? "{}" : "[]", { status: p.startsWith(path) ? 500 : 200, headers: { "content-type": "application/json" } })));
  view(tab);
  const retry = await screen.findByRole("button", { name: label }) as HTMLButtonElement;
  expect(retry.disabled).toBe(false);
  fetched.mockImplementation(() => Promise.resolve(new Response("[]", { status: 200, headers: { "content-type": "application/json" } })));
});

it("a Viewer gets a locked row menu on Channels, not one that opens", async () => {
  grantsFixture.current = [{ app: "omnikrux", role: "viewer", scope: {} }];
  const channels = { default_id: "c1", channels: [{ id: "c1", name: "Ops", kind: "ntfy", builtin: false, is_default: true, settings: { server: "https://ntfy.example", topic: "ops" }, last_ok: null, last_message: null, last_sent_at: null }] };
  fetched.mockImplementation((p: string) => Promise.resolve(new Response(p === "/api/hub/channels" ? JSON.stringify(channels) : "[]", { status: 200, headers: { "content-type": "application/json" } })));
  view("channels");
  const more = await screen.findByRole("button", { name: "More for Ops" }) as HTMLButtonElement;
  await waitFor(() => expect(more.disabled).toBe(true));
  fetched.mockImplementation(() => Promise.resolve(new Response("[]", { status: 200, headers: { "content-type": "application/json" } })));
});

const mine = (c: HTMLElement) => c.querySelectorAll<HTMLButtonElement>("[class*=readOnly] select, [class*=readOnly] input, [class*=readOnly] button:not([data-reads])");

it("roles arriving late as Admin leave the controls on", () => {
  grantsFixture.current = [];
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  const ui = () => <QueryClientProvider client={client}><SettingsView kinds={KINDS.kinds} tab="channels" /></QueryClientProvider>;
  const { container, rerender } = render(ui());
  grantsFixture.current = [{ app: "omnikrux", role: "admin", scope: {} }];
  rerender(ui());
  expect([...mine(container)].some(e => e.disabled)).toBe(false);
});

it("a Viewer's button stays off after it was busy", async () => {
  grantsFixture.current = [{ app: "omnikrux", role: "viewer", scope: {} }];
  const { container } = view("channels");
  const b = mine(container)[0];
  b.disabled = false;
  await new Promise(r => setTimeout(r, 0));
  expect(b.disabled).toBe(true);
});

it("an Admin gets the same page editable", () => {
  grantsFixture.current = [{ app: "omnikrux", role: "admin", scope: {} }];
  const { container } = view("channels");
  expect(screen.queryByText(/Changing it needs Admin on OmniKrux/)).toBeNull();
  for (const e of container.querySelectorAll<HTMLButtonElement>("[class*=readOnly] select, [class*=readOnly] input, [class*=readOnly] button")) expect(e.disabled).toBe(false);
});

it("a page your roles hide keeps the address you asked for and says so", () => {
  history.replaceState(null, "", "#/settings/audit");
  view("audit");
  expect(screen.getByRole("status").textContent).toBe("Your roles do not open Audit log. Ask an administrator.");
  expect(location.hash).toBe("#/settings/audit");
});

it("App settings lists only the apps a person has a role in", async () => {
  grantsFixture.current = [{ app: "monitoring", role: "viewer", scope: {} }];
  view("look");
  fireEvent.click(screen.getByRole("link", { name: "App settings" }));
  await waitFor(() => expect(screen.getAllByRole("link").map(l => l.textContent).join("|")).toContain("Monitoring"));
  const pills = screen.getAllByRole("link").map(l => l.textContent).join("|");
  expect(pills).not.toContain("Kubernetes");
});

it("lists Clusters, Cloud accounts and Mail only when an installed app reads them, and still opens a page asked for by address", () => {
  grantsFixture.current = [{ app: "omnikrux", role: "admin", scope: {} }];
  hubFixture.current = { hub: { version: "0.1.0" }, apps: ["email"].map((id) => hubApp(id)), available: [] };
  view("look");
  expect(link("Mail and calendars")).toBeTruthy();
  expect(link("Clusters")).toBeNull();
  expect(link("Cloud accounts")).toBeNull();
  cleanup();
  view("cloud-accounts");
  expect(heading("Cloud accounts")).toBeTruthy();
});

it("Compliance and Security alone still list Clusters and Cloud accounts: both read the cluster list", () => {
  grantsFixture.current = [{ app: "omnikrux", role: "admin", scope: {} }];
  hubFixture.current = { hub: { version: "0.1.0" }, apps: ["compliance", "secops"].map((id) => hubApp(id)), available: [] };
  view("look");
  expect(link("Clusters")).toBeTruthy();
  expect(link("Cloud accounts")).toBeTruthy();
  expect(link("Mail and calendars")).toBeNull();
});
