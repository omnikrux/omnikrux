import { failure, HttpError, validationWords } from "../../../api/http";

/** What the hub's browser routes under /api/hub answer; the shapes are the backend's (X8 browser API). */
export type Provider = "microsoft" | "google";
export type AccountProvider = Provider | "imap" | "caldav";
export type Need = "mail.read" | "mail.send" | "calendar";
export type Security = "tls" | "starttls" | "none";
export interface Endpoint { host: string; port: number; security: Security }
export interface AppRef { id: string; title: string }
export interface Account {
  id: string; provider: AccountProvider; address: string; name: string;
  state: "connected" | "sign_in_expired" | "unreachable";
  needs: Need[]; missing: { id: string; title: string; needs: Need[] }[]; used_by: AppRef[];
  last_used_at: string | null; last_error: string | null;
  server: null | { username: string; imap?: Endpoint; smtp?: Endpoint; caldav?: { url: string }; pinned?: boolean };
  /** How the account signs in: shown on its card. */
  signin: "microsoft" | "google" | "nextcloud" | "password";
  /** Whether the caller owns it: only the owner changes, shares or removes it. */
  mine: boolean;
  owner: string;
  /** Who else may use it; only the owner is told (null for the others). */
  shared_with: Share[] | null;
  /** Who sees only when the owner is busy (calendar accounts); null for the others. */
  busy_with?: Share[] | null;
  /** What the sharing form started from; sent back with the save (null for the others). */
  version?: string | null;
}
export interface Share { kind: "user" | "group"; id: string; level?: "full" | "busy" }
export interface AccountPeople { users: { id: string; name: string }[]; groups: string[]; me: string }
export interface NextcloudStart { sign_in_id: string; login_url: string }
export type NextcloudStatus =
  | { status: "waiting" | "expired" | "cancelled"; message: string | null }
  | { status: "failed"; message: string }
  | { status: "connected"; message: null; account: Account };
export interface Address { address: string | null; effective: string; needs_https: boolean }
export interface OauthClient { provider: Provider; client_id: string | null; secret_set: boolean; redirect_url: string }
export type ChannelKind = "omnikrux" | "email" | "slack" | "teams" | "ntfy" | "webhook" | "discord" | "mattermost" | "telegram" | "matrix";
export interface Channel {
  id: string; kind: ChannelKind; name: string; builtin: boolean; is_default: boolean;
  settings: Record<string, string>; secret_set: Record<string, boolean>;
  last_ok: boolean | null; last_message: string | null; last_sent_at: string | null;
}
export interface ChannelBody { kind: ChannelKind; name: string; settings: Record<string, string>; secrets: Record<string, string> }
export interface ChannelResult { ok: boolean; message: string | null; sent_at?: string }
export interface Notice {
  id: number; app: string; title: string; when: string | null; link: string | null;
  level: "info" | "warning" | "critical"; created_at: string; read: boolean;
}
export type PasswordBody =
  | { provider: "imap"; address: string; name?: string; username: string; password: string; imap: Endpoint; smtp: Endpoint; cert_sha256?: string }
  | { provider: "caldav"; address: string; name?: string; username: string; password: string; caldav: { url: string } };

/** A refusal with the hub's `{code, message}` detail: `message` is fit to show as it is. */
export class HubError extends HttpError {
  constructor(status: number, message: string, code?: string) { super(status, message, code); this.name = "HubError"; }
}

async function call<T>(method: string, path: string, body?: unknown, signal?: AbortSignal): Promise<T> {
  const res = await fetch(`/api/hub${path}`, { method, signal, ...(body === undefined ? {} : { headers: { "content-type": "application/json" }, body: JSON.stringify(body) }) });
  if (!res.ok) {
    let message = `${res.status} ${res.statusText}`.trim(), code: string | undefined;
    try {
      const d = (await res.json())?.detail;
      if (typeof d === "string") message = d;
      else if (d && typeof d.message === "string") { message = d.message; code = typeof d.code === "string" ? d.code : undefined; }
      else message = validationWords(d) ?? message;
    } catch { /* not JSON */ }
    throw new HubError(res.status, message, code);
  }
  return res.status === 204 ? (undefined as T) : (await res.json()) as T;
}

/** Words for any failure: the hub's message, or what to check when nothing answered. */
export const words = (err: unknown): string => failure(err);

export const getAddress = () => call<Address>("GET", "/address");
export interface Alive { set: boolean; host: string | null; last_ok_at: string | null; last_message: string | null }
export const getAlive = () => call<Alive>("GET", "/alive");
export const putAlive = (url: string | null) => call<Alive>("PUT", "/alive", { url });
/** "Links without sign-in": the Calendar feed and shared board addresses, and where they point. */
export interface OpenLinks { on: boolean; address: string }
export const getOpenLinks = () => call<OpenLinks>("GET", "/open-links");
export const putOpenLinks = (on: boolean) => call<OpenLinks>("PUT", "/open-links", { on });
export interface BackupPlan { every: "off" | "day" | "week"; hour: number; keep: number }
export interface BackupApp { app: string; last_backup: string | null; last_restore_test: string | null; failed_at: string | null; message: string | null }
export interface Backups { plan: BackupPlan; version: string; apps: BackupApp[] }
export const getBackups = () => call<Backups>("GET", "/backups");
export const putBackups = (plan: BackupPlan, version: string) => call<Backups>("PUT", "/backups", { ...plan, version });
export const putAddress = (address: string | null) => call<Address>("PUT", "/address", { address });
export const getOauthClients = () => call<OauthClient[]>("GET", "/oauth-clients").then(r => { if (!Array.isArray(r)) throw new Error("The hub's sign-in setup came back in a form this page does not know."); return r; });
export const putOauthClient = (provider: Provider, body: { client_id: string; client_secret?: string }) => call<OauthClient>("PUT", `/oauth-clients/${provider}`, body);
export const oauthStart = (provider: Provider, account_id?: string) => call<{ authorize_url: string }>("POST", "/accounts/oauth/start", { provider, account_id });
export const getAccounts = () => call<{ accounts: Account[] }>("GET", "/accounts").then(r => { if (!Array.isArray(r?.accounts)) throw new Error("The hub's accounts came back in a form this page does not know."); return r.accounts; });
export const addPasswordAccount = (body: PasswordBody) => call<Account>("POST", "/accounts/password", body);
export interface HalfResult { ok: boolean; message: string | null }
export interface TestResult { receiving?: HalfResult; sending?: HalfResult; calendar?: HalfResult }
export const testPasswordAccount = (body: PasswordBody) => call<TestResult>("POST", "/accounts/password/test", body);
export const getMxHosts = (domain: string) => call<{ hosts: string[] }>("GET", `/accounts/mx?domain=${encodeURIComponent(domain)}`).then(r => r.hosts);
export const getCertFingerprint = (protocol: "imap" | "smtp", server: Endpoint) => call<{ sha256: string }>("POST", "/accounts/cert-fingerprint", { protocol, server }).then(r => r.sha256);
export const renameAccount = (id: string, name: string) => call<Account>("PATCH", `/accounts/${encodeURIComponent(id)}`, { name });
export const reconnectAccount = (id: string) => call<{ authorize_url?: string } & Partial<NextcloudStart>>("POST", `/accounts/${encodeURIComponent(id)}/reconnect`);
export const nextcloudStart = (server: string) => call<NextcloudStart>("POST", "/accounts/nextcloud/start", { server });
export const nextcloudStatus = (id: string) => call<NextcloudStatus>("GET", `/accounts/nextcloud/${encodeURIComponent(id)}`);
export const nextcloudCancel = (id: string) => call<unknown>("DELETE", `/accounts/nextcloud/${encodeURIComponent(id)}`);
export const removeAccount = (id: string) => call<{ forgotten_by: AppRef[]; unanswered: AppRef[] }>("DELETE", `/accounts/${encodeURIComponent(id)}`);
export const getAccountPeople = () => call<AccountPeople>("GET", "/accounts/people");
/** A share at full level is sent as it always was; only "busy" names its level. */
export const putShares = (id: string, shared_with: Share[], version?: string | null) => call<Account>("PUT", `/accounts/${encodeURIComponent(id)}/shares`, { shared_with: shared_with.map(({ kind, id, level }) => level === "busy" ? { kind, id, level } : { kind, id }), ...(version ? { version } : {}) });
export const handOverAccount = (id: string, user_id: string) => call<Account>("PUT", `/accounts/${encodeURIComponent(id)}/owner`, { user_id });
export const getChannels = () => call<{ channels: Channel[]; default_id: string }>("GET", "/channels").then(r => { if (!Array.isArray(r?.channels)) throw new Error("The hub's channels came back in a form this page does not know."); return r; });
export const addChannel = (body: ChannelBody) => call<Channel>("POST", "/channels", body);
export const patchChannel = (id: string, body: Partial<Pick<ChannelBody, "name" | "settings" | "secrets">>) => call<Channel>("PATCH", `/channels/${encodeURIComponent(id)}`, body);
export const removeChannel = (id: string) => call<void>("DELETE", `/channels/${encodeURIComponent(id)}`);
export const setDefaultChannel = (id: string) => call<{ default_id: string }>("POST", `/channels/${encodeURIComponent(id)}/default`);
export const testChannel = (id: string) => call<ChannelResult>("POST", `/channels/${encodeURIComponent(id)}/test`);
export const testDraftChannel = (body: ChannelBody) => call<ChannelResult>("POST", "/channels/test", body);
export const getNotices = (after?: number, signal?: AbortSignal) => call<{ notices: Notice[] }>("GET", `/notices${after === undefined ? "" : `?after=${after}`}`, undefined, signal).then(r => { if (!Array.isArray(r?.notices)) throw new Error("The hub's notices came back in a form this page does not know."); return r.notices; });
export const readNotice = (id: number) => call<void>("POST", `/notices/${id}/read`);
export const readAllNotices = () => call<void>("POST", "/notices/read-all");
export const dismissNotice = (id: number) => call<void>("DELETE", `/notices/${id}`);
export const clearReadNotices = () => call<void>("POST", "/notices/clear-read");
