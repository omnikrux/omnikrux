import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { AddressSection } from "./AddressSection";
import { grouped, leave, MailAccountsSection } from "./MailAccountsSection";
import type { Account, OauthClient } from "./api/hubAccounts";
import { calls, fakeHub, refusal } from "../../test/fakeHub";

afterEach(() => { cleanup(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const wrap = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);

const client = (provider: "microsoft" | "google", over: Partial<OauthClient> = {}): OauthClient =>
  ({ provider, client_id: null, secret_set: false, redirect_url: `https://omnikrux.example.org/api/hub/accounts/oauth/${provider}/callback`, ...over });
const account = (over: Partial<Account> = {}): Account => ({
  id: "acc_1", provider: "microsoft", address: "anna@contoso.example", name: "Microsoft 365", state: "connected",
  needs: ["mail.read", "mail.send"], missing: [], used_by: [{ id: "email", title: "Email" }], last_used_at: null, last_error: null, server: null, signin: "microsoft", mine: true, owner: "Anna", shared_with: [], ...over,
});
async function menuPick(user: ReturnType<typeof userEvent.setup>, scope: { findByRole: typeof screen.findByRole }, item: string) {
  await user.click(await scope.findByRole("button", { name: /^More for/ }));
  await user.click(await screen.findByRole("menuitem", { name: item }));
}

const list = (accounts: Account[], clients = [client("microsoft"), client("google")]) => ({
  "GET /accounts": { accounts }, "GET /oauth-clients": clients,
});

it("shows the HTTPS message for an http address on a non-local host", async () => {
  fakeHub({ "GET /address": { address: "http://omnikrux.example.org", effective: "http://omnikrux.example.org", needs_https: true } });
  wrap(<AddressSection />);
  expect((await screen.findByRole("alert")).textContent).toBe("Use https:// for any address other than localhost.");
});

it("saves the address and shows a refusal in words", async () => {
  const f = fakeHub({
    "GET /address": { address: null, effective: "http://localhost:8080", needs_https: false },
    "PUT /address": refusal(422, "needs_https", "Use https:// for any address other than localhost."),
  });
  wrap(<AddressSection />);
  const user = userEvent.setup();
  await user.type(await screen.findByRole("textbox", { name: /Public address/ }), "http://example.org");
  await user.click(screen.getByRole("button", { name: "Save address" }));
  expect((await screen.findByRole("alert")).textContent).toContain("Use https://");
  expect(JSON.parse(String(calls(f, "PUT /address")[0][1]!.body))).toEqual({ address: "http://example.org" });
  await user.type(screen.getByRole("textbox", { name: /Public address/ }), "x");
  expect(screen.queryByRole("alert")).toBeNull();
});

it("without a Google client, the guide first says who sets it up and offers an app password for Gmail", async () => {
  fakeHub(list([]));
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await screen.findByText(/No accounts yet/);
  await user.click(screen.getByRole("button", { name: "Add an account" }));
  await user.click(await screen.findByRole("button", { name: /Sign in with Google/ }));
  const guide = await screen.findByRole("dialog", { name: /Google/ });
  expect(guide.textContent).toContain("set up once by whoever runs OmniKrux");
  await user.click(within(guide).getByRole("button", { name: "Use an app password" }));
  const form = within(await screen.findByRole("dialog", { name: "Gmail" }));
  expect(form.getByRole("link", { name: "Create app password" }).getAttribute("href")).toBe("https://myaccount.google.com/apppasswords");
});

it("the guide shows the redirect URL with a copy button and the secret only as Set once saved", async () => {
  let saved = client("microsoft");
  const f = fakeHub({
    ...list([]),
    "GET /oauth-clients": () => [saved, client("google")],
    "PUT /oauth-clients/microsoft": (b: { client_id: string }) => (saved = { ...saved, client_id: b.client_id, secret_set: true }),
  });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  const write = vi.spyOn(navigator.clipboard, "writeText");
  await screen.findByText(/No accounts yet/);
  await user.click(screen.getByRole("button", { name: "Add an account" }));
  await user.click(await screen.findByRole("button", { name: /Sign in with Microsoft/ }));
  const guide = await screen.findByRole("dialog", { name: /Microsoft/ });
  // No app password way for Microsoft: it would be a dead end.
  expect(guide.textContent).toContain("ask them");
  expect(within(guide).queryByRole("button", { name: "Use an app password" })).toBeNull();
  const url = within(guide).getByLabelText("Redirect URL") as HTMLInputElement;
  expect(url.value).toBe("https://omnikrux.example.org/api/hub/accounts/oauth/microsoft/callback");
  await user.click(within(guide).getByRole("button", { name: "Copy" }));
  expect(write).toHaveBeenCalledWith(url.value);
  expect(within(guide).getByRole("button", { name: "Sign in with Microsoft" }).hasAttribute("disabled")).toBe(true);
  await user.type(within(guide).getByLabelText("Client ID"), "abc-123");
  await user.type(within(guide).getByLabelText(/Client secret/), "s3cret-value");
  await user.click(within(guide).getByRole("button", { name: "Save sign-in setup" }));
  const status = within(await screen.findByRole("list", { name: "Values status" }));
  await waitFor(() => expect(status.getByText("Client secret").parentElement!.textContent).toContain("Set"));
  expect(status.getByText("Client secret").parentElement!.textContent).not.toContain("Not set");
  expect((within(guide).getByLabelText(/Client secret/) as HTMLInputElement).value).toBe("");
  expect(guide.textContent).not.toContain("s3cret-value");
  expect(JSON.parse(String(calls(f, "PUT /oauth-clients/microsoft")[0][1]!.body))).toEqual({ client_id: "abc-123", client_secret: "s3cret-value" });
});

it("signs in through the provider when it is set up", async () => {
  fakeHub({ ...list([], [client("microsoft", { client_id: "x", secret_set: true }), client("google")]), "POST /accounts/oauth/start": { authorize_url: "https://login.example/auth" } });
  const go = vi.spyOn(leave, "to").mockImplementation(() => {});
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await screen.findByText(/No accounts yet/);
  await user.click(screen.getByRole("button", { name: "Add an account" }));
  await user.click(await screen.findByRole("button", { name: /Sign in with Microsoft/ }));
  await waitFor(() => expect(go).toHaveBeenCalledWith("https://login.example/auth"));
});

it("a returned error code is shown in words, and an unknown one generically", async () => {
  fakeHub(list([]));
  wrap(<MailAccountsSection ret={{ error: "access_denied" }} />);
  expect((await screen.findByRole("alert")).textContent).toBe("Sign-in was cancelled. Nothing was connected.");
  cleanup();
  wrap(<MailAccountsSection ret={{ error: "weird" }} />);
  expect((await screen.findByRole("alert")).textContent).toBe("Sign-in did not finish. Nothing was connected.");
});

it("a returned connected id focuses the new card", async () => {
  fakeHub(list([account({ id: "acc_1" }), account({ id: "acc_2", address: "new@contoso.example" })]));
  wrap(<MailAccountsSection ret={{ connected: "acc_2" }} />);
  const card = (await screen.findByRole("listitem", { name: /new@contoso.example/ }));
  await waitFor(() => expect(document.activeElement).toBe(card));
});

it("an expired account offers Sign in again and a missing need explains itself", async () => {
  fakeHub(list([account({ state: "sign_in_expired", missing: [{ id: "calendar", title: "Calendar", needs: ["calendar"] }] })]));
  wrap(<MailAccountsSection />);
  const card = within(await screen.findByRole("listitem", { name: /anna@contoso.example/ }));
  expect(card.getByText("Sign-in expired")).toBeTruthy();
  expect(card.getByRole("button", { name: "Sign in again" })).toBeTruthy();
  expect(card.getByText("Calendar cannot use this account yet. Sign in again to allow it.")).toBeTruthy();
});

it("remove asks first with focus on Cancel, then lists apps that did not answer", async () => {
  const f = fakeHub({
    ...list([account()]),
    "DELETE /accounts/acc_1": { forgotten_by: [], unanswered: [{ id: "calendar", title: "Calendar" }] },
  });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await menuPick(user, screen, "Remove");
  const dialog = within(await screen.findByRole("alertdialog"));
  await waitFor(() => expect(document.activeElement).toBe(dialog.getByRole("button", { name: "Cancel" })));
  expect(calls(f, "DELETE /accounts/acc_1")).toHaveLength(0);
  await user.click(dialog.getByRole("button", { name: "Remove account" }));
  expect((await screen.findByText("Calendar did not answer; it will drop this account's data when it next starts.")).textContent).toBeTruthy();
});

it("the Other IMAP form asks for the servers, and the named providers are cards", async () => {
  const f = fakeHub({ ...list([]), "POST /accounts/password": (b: object) => ({ ...account({ provider: "imap" }), ...b }) });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await screen.findByText(/No accounts yet/);
  await user.click(screen.getByRole("button", { name: "Add an account" }));
  const picker = within(await screen.findByRole("dialog", { name: "Connect an account" }));
  for (const n of ["Yahoo", "AOL", "iCloud", "Proton Mail", "Fastmail", "Zoho Mail", "GMX", "mail.com", "Yandex", "Other (IMAP and SMTP)", "Other calendar (CalDAV)"])
    expect(picker.getByRole("button", { name: (label) => label.startsWith(n) })).toBeTruthy();
  await user.click(picker.getByRole("button", { name: /^Other \(IMAP and SMTP\)/ }));
  const form = within(await screen.findByRole("dialog", { name: "IMAP and SMTP" }));
  await user.type(form.getByLabelText("IMAP server"), "mail.example.org");
  await user.type(form.getByLabelText("SMTP server"), "mail.example.org");
  await user.type(form.getByLabelText(/^Email address/), "me@example.org");
  await user.type(form.getByLabelText("App password"), "abcd");
  await user.click(form.getByRole("button", { name: "Connect account" }));
  await waitFor(() => expect(calls(f, "POST /accounts/password")).toHaveLength(1));
  expect(JSON.parse(String(calls(f, "POST /accounts/password")[0][1]!.body))).toMatchObject({ provider: "imap", username: "me@example.org", imap: { host: "mail.example.org" } });
});

it("Back on a provider form returns to the provider list", async () => {
  fakeHub(list([]));
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Add an account" }));
  await user.click(within(await screen.findByRole("dialog", { name: "Connect an account" })).getByRole("button", { name: /^Yahoo/ }));
  await user.click(within(await screen.findByRole("dialog", { name: "Yahoo" })).getByRole("button", { name: "Back" }));
  expect(await screen.findByRole("dialog", { name: "Connect an account" })).toBeTruthy();
});

it("a Microsoft host turns the submit off", async () => {
  fakeHub(list([]));
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await screen.findByText(/No accounts yet/);
  await user.click(screen.getByRole("button", { name: "Add an account" }));
  await user.click(await screen.findByRole("button", { name: /^Other \(IMAP and SMTP\)/ }));
  const form = within(await screen.findByRole("dialog", { name: "IMAP and SMTP" }));
  await user.clear(form.getByLabelText("IMAP server"));
  await user.type(form.getByLabelText("IMAP server"), "outlook.office365.com");
  expect(form.getByText("Microsoft accounts sign in with Microsoft.")).toBeTruthy();
  expect(form.getByRole("button", { name: "Connect account" }).hasAttribute("disabled")).toBe(true);
});

it("reconnecting a password account opens the form prefilled with an empty password", async () => {
  const imap = account({ provider: "imap", state: "sign_in_expired", needs: ["mail.read"], server: { username: "it", imap: { host: "mail.example.org", port: 993, security: "tls" }, smtp: { host: "mail.example.org", port: 587, security: "starttls" } } });
  fakeHub({ ...list([imap]), "POST /accounts/acc_1/reconnect": refusal(409, "use_password_form", "Enter the password again.") });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Sign in again" }));
  const form = within(await screen.findByRole("dialog", { name: /^Edit connection/ }));
  expect((form.getByLabelText("IMAP server") as HTMLInputElement).value).toBe("mail.example.org");
  expect((form.getByLabelText("App password") as HTMLInputElement).value).toBe("");
});

it("a drawer takes focus on open, Escape closes it and focus returns to the button", async () => {
  fakeHub(list([], []));
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  const add = await screen.findByRole("button", { name: "Add an account" });
  await user.click(add);
  const dialog = screen.getByRole("dialog", { name: "Connect an account" });
  expect(dialog.contains(document.activeElement) && document.activeElement?.tagName).toBe("INPUT");
  await user.keyboard("{Escape}");
  expect(screen.queryByRole("dialog")).toBeNull();
  expect(document.activeElement).toBe(add);
});

it("the Google guide asks who will sign in and no choice leaves the app in Testing", async () => {
  fakeHub(list([]));
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await screen.findByText(/No accounts yet/);
  await user.click(screen.getByRole("button", { name: "Add an account" }));
  await user.click(await screen.findByRole("button", { name: /Sign in with Google/ }));
  const guide = within(await screen.findByRole("dialog", { name: /Google/ }));
  expect(guide.getByText("Who will sign in?")).toBeTruthy();
  const steps = () => guide.getByRole("list", { name: /setup steps/ }).textContent ?? "";
  expect(steps()).toContain("Choose Personal");
  await user.click(guide.getByRole("radio", { name: /Workspace/ }));
  expect(steps()).toContain("Choose Internal");
  await user.click(guide.getByRole("radio", { name: /Several/ }));
  expect(steps()).toContain("Publish app");
  for (const who of [/Only me/, /Workspace/, /Several/]) {
    await user.click(guide.getByRole("radio", { name: who }));
    expect(steps()).not.toMatch(/test user/i);
  }
});

it("a gmail address goes to Sign in with Google, never to a password form", async () => {
  const f = fakeHub({ ...list([]), "POST /accounts/oauth/start": { authorize_url: "https://accounts.google.example/auth" } });
  const to = vi.spyOn(leave, "to").mockImplementation(() => {});
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await screen.findByText(/No accounts yet/);
  await user.click(screen.getByRole("button", { name: "Add an account" }));
  const start = within(await screen.findByRole("form", { name: "Start with your address" }));
  await user.type(start.getByLabelText(/Email address/), "someone@gmail.com");
  await user.click(start.getByRole("button", { name: "Continue" }));
  expect(screen.queryByRole("dialog", { name: "IMAP and SMTP" })).toBeNull();
  // No Google client is set up here, so Sign in with Google opens its setup guide.
  expect(await screen.findByRole("dialog", { name: /Google/ })).toBeTruthy();
  expect(calls(f, "POST /accounts/password")).toHaveLength(0);
  expect(to).not.toHaveBeenCalled();
});

it("a provider form says why it needs an app password and links where to revoke it; fields have help", async () => {
  fakeHub(list([]));
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await screen.findByText(/No accounts yet/);
  await user.click(screen.getByRole("button", { name: "Add an account" }));
  await user.click(await screen.findByRole("button", { name: /^Yahoo/ }));
  const form = within(await screen.findByRole("dialog", { name: "Yahoo" }));
  expect(form.getByText(/does not let self-hosted apps sign in with a token/i)).toBeTruthy();
  expect(form.getByRole("link", { name: "Create app password" }).getAttribute("href")).toMatch(/^https:\/\//);
  await user.click(form.getByRole("button", { name: "Help: app password" }));
  expect(form.getByRole("note").textContent).toMatch(/not your normal password/i);
});

it("a mailbox and its calendar saved with one app password are one card: rename, edit and remove reach both", async () => {
  const server = { username: "ana@yahoo.com", imap: { host: "imap.mail.yahoo.com", port: 993, security: "tls" as const }, smtp: { host: "smtp.mail.yahoo.com", port: 465, security: "tls" as const } };
  const mail = account({ id: "acc_m", provider: "imap", address: "ana@yahoo.com", name: "ana@yahoo.com", signin: "password", server });
  const cal = account({ id: "acc_c", provider: "caldav", address: "Ana@yahoo.com", name: "ana@yahoo.com", signin: "password", needs: ["calendar"], used_by: [{ id: "calendar", title: "Calendar" }],
    server: { username: "ana@yahoo.com", caldav: { url: "https://caldav.calendar.yahoo.com" } } });
  const other = account({ id: "acc_o", provider: "caldav", address: "team@example.org", name: "team@example.org", signin: "password", needs: ["calendar"] });
  const f = fakeHub({
    ...list([cal, mail, other]),
    "PATCH /accounts/acc_m": mail, "PATCH /accounts/acc_c": cal,
    "POST /accounts/password": (b: object) => ({ ...mail, ...b }),
    "DELETE /accounts/acc_m": { forgotten_by: [{ id: "email", title: "Email" }], unanswered: [] },
    "DELETE /accounts/acc_c": { forgotten_by: [{ id: "calendar", title: "Calendar" }], unanswered: [] },
  });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  const cards = await screen.findAllByRole("listitem");
  expect(cards).toHaveLength(2);
  const card = within(cards[0]);
  expect(card.getByText(/Email: in use/)).toBeTruthy();
  expect(card.getByText(/Calendar: in use/)).toBeTruthy();
  expect(card.getByText(/Used by Email and Calendar/)).toBeTruthy();

  await menuPick(user, card, "Rename");
  await user.clear(card.getByLabelText("Account name"));
  await user.type(card.getByLabelText("Account name"), "Yahoo");
  await user.click(card.getByRole("button", { name: "Save name" }));
  await waitFor(() => expect(calls(f, "PATCH /accounts/acc_c")).toHaveLength(1));
  expect(calls(f, "PATCH /accounts/acc_m")).toHaveLength(1);

  await menuPick(user, card, "Edit connection");
  const form = within(await screen.findByRole("dialog"));
  await user.type(form.getByLabelText("App password"), "new-one");
  await user.click(form.getByRole("button", { name: "Save" }));
  await waitFor(() => expect(calls(f, "POST /accounts/password")).toHaveLength(2));
  expect(JSON.parse(String(calls(f, "POST /accounts/password")[1][1]!.body))).toMatchObject({ provider: "caldav", password: "new-one", caldav: { url: "https://caldav.calendar.yahoo.com" } });

  await menuPick(user, card, "Remove");
  await user.click(within(await screen.findByRole("alertdialog")).getByRole("button", { name: "Remove account" }));
  expect((await screen.findByText(/Email and Calendar dropped its data/)).textContent).toBeTruthy();
  expect(calls(f, "DELETE /accounts/acc_m")).toHaveLength(1);
  expect(calls(f, "DELETE /accounts/acc_c")).toHaveLength(1);
});

it("only a mailbox and calendar from one named provider connect are paired, never a calendar added by hand", () => {
  const imap = { host: "imap.mail.yahoo.com", port: 993, security: "tls" as const };
  const mail = account({ id: "m", provider: "imap", address: "ana@yahoo.com", signin: "password", server: { username: "ana@yahoo.com", imap } });
  const own = account({ id: "c", provider: "caldav", address: "ana@yahoo.com", signin: "password", server: { username: "ana@yahoo.com", caldav: { url: "https://caldav.calendar.yahoo.com/dav/ana" } } });
  const hand = account({ id: "h", provider: "caldav", address: "ana@yahoo.com", signin: "password", server: { username: "ana", caldav: { url: "https://dav.example.org" } } });
  expect(grouped([mail, hand]).map(g => g.map(a => a?.id))).toEqual([["m"], ["h"]]);
  expect(grouped([hand, mail, own]).map(g => g.map(a => a?.id))).toEqual([["h"], ["m", "c"]]);
  const elsewhere = { ...mail, server: { username: "ana", imap: { ...imap, host: "mail.example.org" } } };
  expect(grouped([elsewhere, own])).toHaveLength(2);
});

it("a 422 from a hub account route is put in words, like the other API calls", async () => {
  vi.stubGlobal("fetch", vi.fn(() => Promise.resolve(new Response(JSON.stringify({ detail: [{ loc: ["body", "host"], msg: "Field required" }] }), { status: 422 }))));
  const { getAccounts } = await import("./api/hubAccounts");
  await expect(getAccounts()).rejects.toThrow("The console's server refused the request: host: Field required.");
});

it("Edit connection on a CalDAV account is an edit: URL and user filled in, a Save button, no password", async () => {
  const cal = account({ id: "acc_k", provider: "caldav", address: "ana@example.org", signin: "password", needs: ["calendar"], server: { username: "ana", caldav: { url: "https://dav.example.org/cal/" } } });
  fakeHub(list([cal]));
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await menuPick(user, screen, "Edit connection");
  const form = within(await screen.findByRole("dialog", { name: /^Edit connection/ }));
  expect((form.getByLabelText(/^CalDAV URL/) as HTMLInputElement).value).toBe("https://dav.example.org/cal/");
  expect((form.getByLabelText(/^User name/) as HTMLInputElement).value).toBe("ana");
  expect((form.getByLabelText("App password") as HTMLInputElement).value).toBe("");
  expect(form.getByRole("button", { name: "Save" })).toBeTruthy();
});

it("an account shared with you says by whom and offers none of the owner's buttons", async () => {
  fakeHub(list([account({ mine: false, owner: "Bo", shared_with: null, state: "sign_in_expired" })]));
  wrap(<MailAccountsSection />);
  const card = await screen.findByRole("listitem", { name: /anna@contoso.example/ });
  expect(within(card).getByText("Shared with you by Bo.")).toBeTruthy();
  expect(within(card).queryByRole("button")).toBeNull();
});

it("the owner shares with a person and a group, then hands the account over", async () => {
  const f = fakeHub({
    ...list([account()]),
    "GET /accounts/people": { users: [{ id: "u-anna", name: "Anna" }, { id: "u-bo", name: "Bo" }], groups: ["ops"], me: "u-anna" },
    "PUT /accounts/acc_1/shares": (b: unknown) => b,
    "PUT /accounts/acc_1/owner": (b: unknown) => b,
  });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  const card = await screen.findByRole("listitem", { name: /anna@contoso.example/ });
  expect(within(card).getByText("Yours. Only you can use it.")).toBeTruthy();
  await menuPick(user, within(card), "Share");
  const drawer = await screen.findByRole("dialog", { name: /Share anna@contoso.example/ });
  const pick = within(drawer).getByLabelText("Add a person or group");
  await waitFor(() => expect(within(pick).getAllByRole("option").length).toBe(3)); // Anna owns it: not offered
  await user.selectOptions(pick, "user:u-bo");
  expect(within(drawer).queryByRole("list", { name: "Shared with" })).toBeNull(); // picking alone adds nobody
  await user.click(within(drawer).getByRole("button", { name: "Add" }));
  await user.selectOptions(pick, "group:ops");
  await user.click(within(drawer).getByRole("button", { name: "Add" }));
  await user.click(within(drawer).getByRole("button", { name: "Save sharing" }));
  await waitFor(() => expect(calls(f, "PUT /accounts/acc_1/shares")).toHaveLength(1));
  expect(JSON.parse(String(calls(f, "PUT /accounts/acc_1/shares")[0][1]!.body))).toEqual({ shared_with: [{ kind: "user", id: "u-bo" }, { kind: "group", id: "ops" }] });

  await menuPick(user, within(card), "Share");
  const again = await screen.findByRole("dialog", { name: /Share anna@contoso.example/ });
  await waitFor(() => expect(within(within(again).getByLabelText(/Hand over to/)).getAllByRole("option").length).toBe(2));
  await user.selectOptions(within(again).getByLabelText(/Hand over to/), "u-bo");
  await user.click(within(again).getByRole("button", { name: "Hand over" }));
  expect(document.activeElement).toBe(within(again).getByRole("button", { name: "Hand over to Bo" }));
  await user.click(within(again).getByRole("button", { name: "Hand over to Bo" }));
  await waitFor(() => expect(calls(f, "PUT /accounts/acc_1/owner")).toHaveLength(1));
  expect(JSON.parse(String(calls(f, "PUT /accounts/acc_1/owner")[0][1]!.body))).toEqual({ user_id: "u-bo" });
});

it("a person can be shared as busy only, and a mailbox without a calendar cannot", async () => {
  const people = { users: [{ id: "u-anna", name: "Anna" }, { id: "u-bo", name: "Bo" }], groups: [], me: "u-anna" };
  const f = fakeHub({ ...list([account({ busy_with: [{ kind: "user", id: "u-bo" }] })]), "GET /accounts/people": people, "PUT /accounts/acc_1/shares": (b: unknown) => b });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  const card = await screen.findByRole("listitem", { name: /anna@contoso.example/ });
  await menuPick(user, within(card), "Share");
  const drawer = await screen.findByRole("dialog", { name: /Share anna@contoso.example/ });
  const level = await within(drawer).findByLabelText("What Bo sees");
  expect((level as HTMLSelectElement).value).toBe("busy");
  expect(within(drawer).getByText("They see that you are busy, not why.")).toBeTruthy();
  await user.selectOptions(level, "full");
  expect(within(drawer).queryByText("They see that you are busy, not why.")).toBeNull();
  await user.selectOptions(level, "busy");
  await user.click(within(drawer).getByRole("button", { name: "Save sharing" }));
  await waitFor(() => expect(calls(f, "PUT /accounts/acc_1/shares")).toHaveLength(1));
  expect(JSON.parse(String(calls(f, "PUT /accounts/acc_1/shares")[0][1]!.body))).toEqual({ shared_with: [{ kind: "user", id: "u-bo", level: "busy" }] });
});

it("a mailbox without a calendar offers no busy choice", async () => {
  fakeHub({ ...list([account({ provider: "imap", signin: "password", shared_with: [{ kind: "user", id: "u-bo" }] })]), "GET /accounts/people": { users: [{ id: "u-bo", name: "Bo" }], groups: [], me: "u-anna" } });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await menuPick(user, within(await screen.findByRole("listitem", { name: /anna@contoso.example/ })), "Share");
  const drawer = await screen.findByRole("dialog", { name: /Share anna@contoso.example/ });
  await within(drawer).findByRole("list", { name: "Shared with" });
  expect(within(drawer).queryByLabelText("What Bo sees")).toBeNull();
});

it("a refused share keeps the typed list, and Save mine sends the stamp of a fresh read", async () => {
  let live = account({ version: "s1" });
  let refuse = true;
  const f = fakeHub({
    "GET /accounts": () => ({ accounts: [live] }), "GET /oauth-clients": [client("microsoft"), client("google")],
    "GET /accounts/people": { users: [{ id: "u-anna", name: "Anna" }, { id: "u-bo", name: "Bo" }], groups: ["ops"], me: "u-anna" },
    "PUT /accounts/acc_1/shares": (b: unknown) => (refuse ? refusal(409, "changed", "changed") : b),
  });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  const card = await screen.findByRole("listitem", { name: /anna@contoso.example/ });
  await menuPick(user, within(card), "Share");
  const drawer = await screen.findByRole("dialog", { name: /Share anna@contoso.example/ });
  const pick = within(drawer).getByLabelText("Add a person or group");
  await waitFor(() => expect(within(pick).getAllByRole("option").length).toBe(3));
  await user.selectOptions(pick, "user:u-bo");
  await user.click(within(drawer).getByRole("button", { name: "Add" }));
  live = account({ version: "s2", shared_with: [{ kind: "group", id: "ops" }] }); // a colleague shared with ops meanwhile
  await user.click(within(drawer).getByRole("button", { name: "Save sharing" }));
  expect(await within(drawer).findByText(/changed by someone else/)).toBeTruthy();
  expect(JSON.parse(String(calls(f, "PUT /accounts/acc_1/shares")[0][1]!.body))).toEqual({ shared_with: [{ kind: "user", id: "u-bo" }], version: "s1" });
  expect(within(drawer).getByRole("list", { name: "Shared with" })).toBeTruthy(); // my list is still here
  refuse = false;
  await user.click(within(drawer).getByRole("button", { name: "Save mine over it" }));
  await user.click(await screen.findByRole("button", { name: "Save mine" }));
  await waitFor(() => expect(calls(f, "PUT /accounts/acc_1/shares")).toHaveLength(2));
  expect(JSON.parse(String(calls(f, "PUT /accounts/acc_1/shares")[1][1]!.body)).version).toBe("s2");
});
