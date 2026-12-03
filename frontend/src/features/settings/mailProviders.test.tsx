import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MailAccountsSection } from "./MailAccountsSection";
import { guessByDomain, guessByMx, PROVIDERS } from "./mailProviders";
import { calls, fakeHub, refusal } from "../../test/fakeHub";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const wrap = () => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}><MailAccountsSection /></QueryClientProvider>);
const base = { "GET /accounts": { accounts: [] }, "GET /oauth-clients": [] };
const saved = (b: object) => ({ id: "acc_1", name: "x", state: "connected", needs: [], missing: [], used_by: [], last_used_at: null, last_error: null, server: null, ...b });
const body = (f: ReturnType<typeof fakeHub>, key: string, n = 0) => JSON.parse(String(calls(f, key)[n][1]!.body));

async function open() {
  const user = userEvent.setup();
  wrap();
  await screen.findByText(/No accounts yet/);
  await user.click(screen.getByRole("button", { name: "Add an account" }));
  return { user, picker: within(await screen.findByRole("dialog", { name: "Connect an account" })) };
}

it("every provider has a guide link to its own app password page, and no host is a guess", () => {
  for (const p of PROVIDERS) {
    expect(p.guide.link).toMatch(/^https:\/\//);
    expect(p.imap.host && p.smtp.host).toBeTruthy();
    expect(p.guide.steps.length).toBeGreaterThan(0);
  }
  expect(PROVIDERS.map(p => p.name)).toEqual(["Yahoo", "AOL", "iCloud", "Proton Mail", "Fastmail", "Zoho Mail", "GMX", "mail.com", "Yandex"]);
});

it("an address picks the provider by its domain, then by the MX hosts of a custom domain", () => {
  expect(guessByDomain("someone@yahoo.com")).toMatchObject({ kind: "provider", provider: { id: "yahoo" } });
  expect(guessByDomain("a@gmail.com")).toEqual({ kind: "sign-in", provider: "google" });
  expect(guessByDomain("a@outlook.com")).toEqual({ kind: "sign-in", provider: "microsoft" });
  expect(guessByDomain("a@example.org")).toBeNull();
  expect(guessByMx(["aspmx.l.google.com"])).toEqual({ kind: "sign-in", provider: "google" });
  expect(guessByMx(["in1-smtp.messagingengine.com"])).toMatchObject({ provider: { id: "fastmail" } });
  expect(guessByMx(["mail.example.net"])).toBeNull();
});

it("typing a Yahoo address opens Yahoo, asks only for the app password, and one save connects mail and calendar", async () => {
  const f = fakeHub({ ...base, "POST /accounts/password": (b: object) => saved(b) });
  const { user, picker } = await open();
  await user.type(picker.getByLabelText(/^Email address/), "ana@yahoo.com");
  await user.click(picker.getByRole("button", { name: "Continue" }));
  const form = within(await screen.findByRole("dialog", { name: "Yahoo" }));
  expect(form.queryByLabelText("IMAP server")).toBeNull();
  expect((form.getByLabelText(/^Email address/) as HTMLInputElement).value).toBe("ana@yahoo.com");
  const link = form.getByRole("link", { name: "Create app password" }) as HTMLAnchorElement;
  expect(link.href).toBe("https://login.yahoo.com/account/security");
  await user.type(form.getByLabelText("App password"), "abcd");
  await user.click(form.getByRole("button", { name: "Connect account" }));
  await waitFor(() => expect(calls(f, "POST /accounts/password")).toHaveLength(2));
  expect(body(f, "POST /accounts/password", 0)).toMatchObject({ provider: "imap", username: "ana@yahoo.com", imap: { host: "imap.mail.yahoo.com", port: 993, security: "tls" }, smtp: { host: "smtp.mail.yahoo.com", port: 465 } });
  expect(body(f, "POST /accounts/password", 1)).toMatchObject({ provider: "caldav", caldav: { url: "https://caldav.calendar.yahoo.com" } });
});

it("a custom domain hosted by Google is suggested Sign in with Google", async () => {
  const f = fakeHub({ ...base, "GET /accounts/mx?domain=example.org": { hosts: ["aspmx.l.google.com"] } });
  const { user, picker } = await open();
  await user.type(picker.getByLabelText(/^Email address/), "ana@example.org");
  await user.click(picker.getByRole("button", { name: "Continue" }));
  expect((await picker.findByRole("status")).textContent).toContain("hosted by Google");
  expect(picker.getByRole("button", { name: "Use Sign in with Google" })).toBeTruthy();
  expect(calls(f, "GET /accounts/mx?domain=example.org")).toHaveLength(1);
});

it("Test names the half that failed, and its result goes away when a field changes", async () => {
  fakeHub({ ...base, "POST /accounts/password/test": { receiving: { ok: true, message: null }, sending: { ok: false, message: "The server refused the user name or password." }, calendar: { ok: true, message: null } } });
  const { user, picker } = await open();
  await user.click(picker.getByRole("button", { name: /^Fastmail/ }));
  const form = within(await screen.findByRole("dialog", { name: "Fastmail" }));
  await user.type(form.getByLabelText(/^Email address/), "ana@fastmail.com");
  await user.type(form.getByLabelText("App password"), "abcd");
  await user.click(form.getByRole("button", { name: "Test" }));
  const result = await form.findByRole("status");
  expect(result.textContent).toContain("Receiving works.");
  expect(result.textContent).toContain("Sending: The server refused the user name or password.");
  await user.type(form.getByLabelText("App password"), "e");
  expect(form.queryByRole("status")).toBeNull();
});

it("Proton refuses an unconfirmed certificate, and connects pinned to the confirmed one", async () => {
  const print = "ab".repeat(32);
  const f = fakeHub({ ...base, "POST /accounts/cert-fingerprint": { sha256: print }, "POST /accounts/password": (b: object) => saved(b) });
  const { user, picker } = await open();
  await user.click(picker.getByRole("button", { name: /^Proton Mail/ }));
  const form = within(await screen.findByRole("dialog", { name: "Proton Mail" }));
  expect(form.getByText(/free Proton plan cannot connect/)).toBeTruthy();
  expect((form.getByLabelText("IMAP port") as HTMLInputElement).value).toBe("1143");
  await user.type(form.getByLabelText(/^Email address/), "ana@proton.me");
  await user.type(form.getByLabelText("Bridge password"), "bridge-pass");
  expect(form.getByRole("button", { name: "Connect account" }).hasAttribute("disabled")).toBe(true);
  await user.click(form.getByRole("button", { name: "Show certificate" }));
  await form.findByText(print.toUpperCase().match(/.{2}/g)!.join(":"));
  expect(form.getByRole("button", { name: "Connect account" }).hasAttribute("disabled")).toBe(true);
  await user.click(form.getByRole("checkbox"));
  await user.click(form.getByRole("button", { name: "Connect account" }));
  await waitFor(() => expect(calls(f, "POST /accounts/password")).toHaveLength(1));
  expect(body(f, "POST /accounts/password")).toMatchObject({ provider: "imap", cert_sha256: print, imap: { host: "127.0.0.1", port: 1143, security: "starttls" } });
  expect(calls(f, "POST /accounts/password")).toHaveLength(1); // Proton has no calendar
});

it("a changed Bridge address drops the confirmation", async () => {
  fakeHub({ ...base, "POST /accounts/cert-fingerprint": { sha256: "cd".repeat(32) } });
  const { user, picker } = await open();
  await user.click(picker.getByRole("button", { name: /^Proton Mail/ }));
  const form = within(await screen.findByRole("dialog", { name: "Proton Mail" }));
  await user.click(form.getByRole("button", { name: "Show certificate" }));
  await user.click(await form.findByRole("checkbox"));
  await user.type(form.getByLabelText("IMAP server"), "x");
  expect(form.queryByRole("checkbox")).toBeNull();
});

it("the calendar failing after mail connected says so and retries only the calendar", async () => {
  let n = 0;
  const f = fakeHub({ ...base, "POST /accounts/password": (b: object) => (++n === 2 ? refusal(422, "auth_failed", "The server refused the user name or password.") : saved(b)) });
  const { user, picker } = await open();
  await user.click(picker.getByRole("button", { name: /^iCloud/ }));
  const form = within(await screen.findByRole("dialog", { name: "iCloud" }));
  await user.type(form.getByLabelText(/^Email address/), "ana@icloud.com");
  await user.type(form.getByLabelText("App password"), "abcd");
  await user.click(form.getByRole("button", { name: "Connect account" }));
  expect((await form.findByRole("alert")).textContent).toContain("Mail is connected. The calendar did not connect");
  await user.click(form.getByRole("button", { name: "Try the calendar again" }));
  await waitFor(() => expect(calls(f, "POST /accounts/password")).toHaveLength(3));
  expect(body(f, "POST /accounts/password", 2).provider).toBe("caldav");
});

it("a half-saved account refreshes the list at once, and editing after a partial failure saves the mail again", async () => {
  let n = 0;
  const f = fakeHub({ ...base, "POST /accounts/password": (b: object) => (++n === 2 ? refusal(422, "auth_failed", "The server refused the user name or password.") : saved(b)) });
  const { user, picker } = await open();
  await user.click(picker.getByRole("button", { name: /^iCloud/ }));
  const form = within(await screen.findByRole("dialog", { name: "iCloud" }));
  await user.type(form.getByLabelText(/^Email address/), "ana@icloud.com");
  await user.type(form.getByLabelText("App password"), "abcd");
  const before = calls(f, "GET /accounts").length;
  await user.click(form.getByRole("button", { name: "Connect account" }));
  await form.findByRole("alert");
  await waitFor(() => expect(calls(f, "GET /accounts").length).toBeGreaterThan(before));
  await user.type(form.getByLabelText("App password"), "x");
  await user.click(form.getByRole("button", { name: "Connect account" }));
  await waitFor(() => expect(calls(f, "POST /accounts/password")).toHaveLength(4));
  expect(body(f, "POST /accounts/password", 2).provider).toBe("imap");
});

it("Yandex signs in with the part before the @ only for its own domains", () => {
  const yandex = PROVIDERS.find(p => p.id === "yandex")!;
  expect(yandex.domains).toContain("yandex.com");
  expect(yandex.username).toBe("local");
});
