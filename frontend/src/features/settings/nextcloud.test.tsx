import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MailAccountsSection } from "./MailAccountsSection";
import { POLL_MS, tab } from "./NextcloudSignIn";
import type { Account, OauthClient } from "./api/hubAccounts";
import { calls, fakeHub, refusal } from "../../test/fakeHub";

afterEach(() => { cleanup(); vi.useRealTimers(); vi.unstubAllGlobals(); vi.restoreAllMocks(); });
const wrap = (ui: React.ReactElement) => render(<QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>{ui}</QueryClientProvider>);
const client = (provider: "microsoft" | "google"): OauthClient => ({ provider, client_id: null, secret_set: false, redirect_url: `https://omnikrux.example.org/api/hub/accounts/oauth/${provider}/callback` });
const account = (over: Partial<Account> = {}): Account => ({
  id: "acc_1", provider: "caldav", address: "anna@cloud.example.org", name: "Nextcloud", state: "connected", needs: ["calendar"], missing: [],
  used_by: [], last_used_at: null, last_error: null, server: null, signin: "nextcloud", mine: true, owner: "Anna", shared_with: [], ...over,
});
const base = (accounts: Account[]) => ({ "GET /accounts": { accounts }, "GET /oauth-clients": [client("microsoft"), client("google")] });

async function openNextcloud(user: ReturnType<typeof userEvent.setup>) {
  await user.click(screen.getByRole("button", { name: "Add an account" }));
  await user.click(await screen.findByRole("button", { name: /^Nextcloud/ }));
  return within(await screen.findByRole("dialog", { name: "Nextcloud" }));
}

it("starts the sign-in, opens the tab, waits, then lists the connected account", async () => {
  const open = vi.spyOn(tab, "open").mockImplementation(() => {});
  let answer: object = { status: "waiting", message: null };
  let accounts: Account[] = [];
  const f = fakeHub({
    ...base([]), "GET /accounts": () => ({ accounts }),
    "POST /accounts/nextcloud/start": { sign_in_id: "s1", login_url: "https://cloud.example.org/login/v2/flow/abc" },
    "GET /accounts/nextcloud/s1": () => answer,
  });
  vi.useFakeTimers({ shouldAdvanceTime: true });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup({ advanceTimers: ms => void vi.advanceTimersByTime(ms) });
  await screen.findByText(/No accounts yet/);
  const form = await openNextcloud(user);
  await user.type(form.getByLabelText(/Nextcloud server address/), "https://cloud.example.org");
  await user.click(form.getByRole("button", { name: "Sign in with Nextcloud" }));
  expect(await screen.findByText(/Waiting for you to grant access in Nextcloud/)).toBeTruthy();
  expect(open).toHaveBeenCalledWith("https://cloud.example.org/login/v2/flow/abc");
  expect(JSON.parse(String(calls(f, "POST /accounts/nextcloud/start")[0][1]!.body))).toEqual({ server: "https://cloud.example.org" });
  expect(screen.getByRole("link", { name: "Open the sign-in page again" }).getAttribute("href")).toBe("https://cloud.example.org/login/v2/flow/abc");

  await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
  expect(calls(f, "GET /accounts/nextcloud/s1")).toHaveLength(1);
  expect(screen.getByText(/Waiting for you to grant access/)).toBeTruthy();

  accounts = [account()];
  answer = { status: "connected", message: null, account: account() };
  await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
  vi.useRealTimers();
  const card = await screen.findByRole("listitem", { name: /anna@cloud.example.org/ });
  expect(within(card).getByText(/Signed in with Nextcloud/)).toBeTruthy();
});

it("says why it stopped when the sign-in expires, and cancel tells the hub", async () => {
  vi.spyOn(tab, "open").mockImplementation(() => {});
  const f = fakeHub({
    ...base([]),
    "POST /accounts/nextcloud/start": { sign_in_id: "s2", login_url: "https://cloud.example.org/l" },
    "GET /accounts/nextcloud/s2": { status: "expired", message: "The Nextcloud sign-in timed out. Start again." },
    "DELETE /accounts/nextcloud/s2": { status: 204 },
  });
  vi.useFakeTimers({ shouldAdvanceTime: true });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup({ advanceTimers: ms => void vi.advanceTimersByTime(ms) });
  await screen.findByText(/No accounts yet/);
  const form = await openNextcloud(user);
  await user.type(form.getByLabelText(/Nextcloud server address/), "https://cloud.example.org");
  await user.click(form.getByRole("button", { name: "Sign in with Nextcloud" }));
  await screen.findByText(/Waiting for you/);
  await act(async () => { await vi.advanceTimersByTimeAsync(POLL_MS); });
  expect((await screen.findByRole("alert")).textContent).toBe("The Nextcloud sign-in timed out. Start again.");

  await user.type(screen.getByLabelText(/Nextcloud server address/), "x");
  await user.click(screen.getByRole("button", { name: "Sign in with Nextcloud" }));
  await screen.findByText(/Waiting for you/);
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(calls(f, "DELETE /accounts/nextcloud/s2")).toHaveLength(1));
  expect(screen.queryByText(/Waiting for you/)).toBeNull();
});

it("a refused server address shows the hub's plain message", async () => {
  fakeHub({ ...base([]), "POST /accounts/nextcloud/start": refusal(422, "needs_https", "Use https:// for any server other than localhost.") });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  await screen.findByText(/No accounts yet/);
  const form = await openNextcloud(user);
  await user.type(form.getByLabelText(/Nextcloud server address/), "http://cloud.example.org");
  await user.click(form.getByRole("button", { name: "Sign in with Nextcloud" }));
  expect((await form.findByRole("alert")).textContent).toContain("Use https://");
});

it("Sign in again on a Nextcloud account opens its sign-in page and waits", async () => {
  const open = vi.spyOn(tab, "open").mockImplementation(() => {});
  fakeHub({ ...base([account()]), "POST /accounts/acc_1/reconnect": { sign_in_id: "s3", login_url: "https://cloud.example.org/again" }, "GET /accounts/nextcloud/s3": { status: "waiting", message: null } });
  wrap(<MailAccountsSection />);
  const user = userEvent.setup();
  const card = await screen.findByRole("listitem", { name: /anna@cloud.example.org/ });
  await user.click(within(card).getByRole("button", { name: "Sign in again" }));
  expect(await screen.findByText(/Waiting for you to grant access/)).toBeTruthy();
  expect(open).toHaveBeenCalledWith("https://cloud.example.org/again");
});

it("account rows say how they sign in", async () => {
  fakeHub(base([
    account({ id: "a", address: "a@x.example", signin: "microsoft", provider: "microsoft" }),
    account({ id: "b", address: "b@x.example", signin: "google", provider: "google" }),
    account({ id: "c", address: "c@x.example", signin: "password", provider: "imap" }),
  ]));
  wrap(<MailAccountsSection />);
  const text = (n: RegExp) => within(screen.getByRole("listitem", { name: n })).getByText(/Signed in with|App password/).textContent;
  await screen.findByRole("listitem", { name: /a@x.example/ });
  expect(text(/a@x.example/)).toContain("Signed in with Microsoft");
  expect(text(/b@x.example/)).toContain("Signed in with Google");
  expect(text(/c@x.example/)).toContain("Signed in with an app password");
});
