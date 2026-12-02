import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNow } from "../../hooks/useNow";
import { DialogShell } from "../dock/ConfirmDialog";
import c from "../dock/ConfirmDialog.module.css";
import { formatAgo } from "../territories/model";
import {
  getAccounts, getOauthClients, HubError, oauthStart, reconnectAccount, removeAccount, renameAccount, words,
  type Account, type AccountProvider, type AppRef, type OauthClient, type Provider,
} from "./api/hubAccounts";
import { Drawer } from "./Drawer";
import { PasswordAccountForm } from "./PasswordAccountForm";
import { isSet, ProviderGuide } from "./ProviderGuide";
import settings from "./SettingsView.module.css";
import s from "./HubSettings.module.css";

/** Where the browser leaves for the provider's sign-in page (a seam for tests: jsdom cannot navigate). */
export const leave = { to: (url: string) => window.location.assign(url) };

const KIND: Record<AccountProvider, { name: string; letter: string }> = {
  microsoft: { name: "Microsoft 365", letter: "M" }, google: { name: "Google", letter: "G" },
  imap: { name: "IMAP and SMTP", letter: "@" }, caldav: { name: "CalDAV", letter: "C" },
};
const STATE = { connected: ["Connected", s.ok], sign_in_expired: ["Sign-in expired", s.warn], unreachable: ["Could not reach server", s.bad] } as const;
const ERRORS: Record<string, string> = {
  access_denied: "Sign-in was cancelled. Nothing was connected.",
  sign_in_expired_try_again: "The sign-in took too long. Nothing was connected. Try again.",
  sign_in_failed: "Sign-in did not finish. Nothing was connected.",
  provider_unreachable: "The provider did not answer. Nothing was connected. Try again in a minute.",
  no_address: "The provider did not share an email address. Nothing was connected.",
  wrong_account: "You signed in as a different mailbox. Sign in again with the account on the card.",
  audit_unavailable: "The audit log is not available, so nothing was connected. Try again.",
};
export const returnError = (code: string) => ERRORS[code] ?? "Sign-in did not finish. Nothing was connected.";
const apps = (list: AppRef[]) => list.map(a => a.title).join(" and ");

type Panel = { kind: "picker" } | { kind: "guide"; provider: Provider; notice?: string } | { kind: "password"; mode: "imap" | "caldav"; prefill?: Account };

function RemoveDialog({ account, onClose, onRemoved }: { account: Account; onClose: () => void; onRemoved: (r: { forgotten_by: AppRef[]; unanswered: AppRef[] }) => void }) {
  const id = useId();
  const cancel = useRef<HTMLButtonElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function confirm() {
    setBusy(true); setError(null);
    try { onRemoved(await removeAccount(account.id)); onClose(); } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }
  return createPortal(<DialogShell provider="hub" busy={busy} onCancel={onClose} first={cancel} labelledBy={`${id}-t`} describedBy={`${id}-b`}>
    <h2 className={c.title} id={`${id}-t`}>Remove {account.address}?</h2>
    <div id={`${id}-b`}><p>{account.used_by.length ? `${apps(account.used_by)} will forget this account and its synced data.` : "No app uses this account yet."} The mailbox itself is not touched.</p></div>
    {error && <p className={c.error} role="alert">{error}</p>}
    <div className={c.actions}>
      <button type="button" className={c.btn} ref={cancel} disabled={busy} onClick={onClose}>Cancel</button>
      <button type="button" className={`${c.btn} ${c.go}`} disabled={busy} onClick={() => void confirm()}>{busy ? "Removing…" : "Remove account"}</button>
    </div>
  </DialogShell>, document.body);
}

function Card({ account, now, onSignIn, onEdit, onRemove, onRenamed, focus }: {
  account: Account; now: Date; onSignIn: () => void; onEdit: () => void; onRemove: () => void; onRenamed: () => void; focus: boolean;
}) {
  const ref = useRef<HTMLLIElement>(null);
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(account.name);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { if (focus) ref.current?.focus(); }, [focus]);
  const kind = KIND[account.provider];
  const [stateText, tone] = STATE[account.state];
  const email = account.needs.some(n => n.startsWith("mail")), calendar = account.needs.includes("calendar");
  const password = account.provider === "imap" || account.provider === "caldav";

  async function rename(e: React.FormEvent) {
    e.preventDefault();
    try { await renameAccount(account.id, name.trim()); setRenaming(false); setError(null); onRenamed(); } catch (err) { setError(words(err)); }
  }
  return <li className={s.card} ref={ref} tabIndex={-1} data-state={account.state} data-account={account.id} aria-label={`${account.name}, ${account.address}`}>
    <div className={s.top}>
      <span className={s.avatar} aria-hidden="true">{kind.letter}</span>
      <div className={s.who}><strong>{account.name}</strong><span>{account.address}</span></div>
    </div>
    <div className={s.chips}>
      {email && <span className={s.chip}>Email</span>}{calendar && <span className={s.chip}>Calendar</span>}
      <span className={`${s.chip} ${tone}`}>{stateText}</span>
    </div>
    <span className={s.sm}>{kind.name}. {account.used_by.length ? `Used by ${apps(account.used_by)}.` : "No app uses it yet."} {account.last_used_at ? `Last used ${formatAgo(account.last_used_at, now)}.` : ""}</span>
    {account.last_error && account.state !== "connected" && <p className={s.err}>{account.last_error}</p>}
    {account.missing.map(m => <p key={m.id} className={s.note}>{m.title} cannot use this account yet. Sign in again to allow it.</p>)}
    {renaming && <form className={s.inline} onSubmit={rename}>
      <label className={s.field}>Account name<input value={name} maxLength={60} required onChange={e => setName(e.target.value)} autoFocus /></label>
      <button type="submit" className={s.primary}>Save name</button>
      <button type="button" className={s.btn} onClick={() => { setRenaming(false); setName(account.name); }}>Cancel</button>
    </form>}
    {error && <p className={s.err} role="alert">{error}</p>}
    <div className={s.foot}>
      {(account.state === "sign_in_expired" || account.missing.length > 0) && <button type="button" className={s.primary} onClick={onSignIn}>Sign in again</button>}
      {password && <button type="button" className={s.btn} onClick={onEdit}>Edit connection</button>}
      <button type="button" className={s.btn} onClick={() => setRenaming(true)}>Rename</button>
      <button type="button" className={s.btn} aria-label={`Remove ${account.address}`} onClick={onRemove}>Remove</button>
    </div>
  </li>;
}

/** Settings, Mail and calendar accounts: connect once, the apps listed on a card share it. */
export function MailAccountsSection({ ret }: { ret?: { connected?: string; error?: string } }) {
  const hid = useId();
  const client = useQueryClient();
  const now = useNow(30000);
  const accounts = useQuery({ queryKey: ["hub", "accounts"], queryFn: getAccounts, retry: false });
  const oauth = useQuery({ queryKey: ["hub", "oauth-clients"], queryFn: getOauthClients, retry: false });
  const [panel, setPanel] = useState<Panel | null>(null);
  const [removing, setRemoving] = useState<Account | null>(null);
  const [outcome, setOutcome] = useState<{ forgotten_by: AppRef[]; unanswered: AppRef[] } | null>(null);
  const [problem, setProblem] = useState<string | null>(ret?.error ? returnError(ret.error) : null);
  const refresh = () => client.invalidateQueries({ queryKey: ["hub", "accounts"] });
  const show = (p: Panel) => { setProblem(null); setPanel(p); };
  const clientFor = (p: Provider): OauthClient | undefined => oauth.data?.find(o => o.provider === p);

  async function signIn(provider: Provider, accountId?: string) {
    setProblem(null);
    const cfg = clientFor(provider);
    if (!accountId && !(cfg && isSet(cfg))) {
      setPanel({ kind: "guide", provider, notice: `Add the ${provider === "google" ? "Google" : "Microsoft"} client ID and secret first. The setup guide shows where to find them.` });
      return;
    }
    try { leave.to((await oauthStart(provider, accountId)).authorize_url); } catch (err) {
      if (err instanceof HubError && err.code === "client_not_set") setPanel({ kind: "guide", provider, notice: err.message });
      else setProblem(words(err));
    }
  }
  async function reconnect(a: Account) {
    setProblem(null);
    try { leave.to((await reconnectAccount(a.id)).authorize_url); } catch (err) {
      if (err instanceof HubError && err.code === "use_password_form") setPanel({ kind: "password", mode: a.provider === "caldav" ? "caldav" : "imap", prefill: a });
      else setProblem(words(err));
    }
  }

  const list = accounts.data;
  const guideClient = panel?.kind === "guide" ? clientFor(panel.provider) : undefined;
  return <section className={settings.section} id="mail-accounts" aria-labelledby={`${hid}-h`}>
    <div className={s.head}>
      <div><h2 id={`${hid}-h`}>Mail and calendar accounts</h2>
        <p className={settings.lede}>Each account is connected once. The apps listed on it share it.</p></div>
      <button type="button" className={s.primary} onClick={() => show({ kind: "picker" })}>Add an account</button>
    </div>
    {problem && <p className={s.err} role="alert">{problem}</p>}
    {ret?.connected && !problem && <p className={s.sm} role="status">Account connected.</p>}
    {outcome && <div className={s.status} role="status">
      <p>Account removed.{outcome.forgotten_by.length > 0 && ` ${apps(outcome.forgotten_by)} dropped its data.`}</p>
      {outcome.unanswered.map(a => <p key={a.id}>{a.title} did not answer; it will drop this account's data when it next starts.</p>)}
      <button type="button" className={s.btn} onClick={() => setOutcome(null)}>Dismiss</button>
    </div>}
    {accounts.isPending && <p className={s.sm}>Loading accounts…</p>}
    {accounts.isError && <p className={s.err} role="alert">{words(accounts.error)} <button type="button" className={s.btn} onClick={() => void accounts.refetch()}>Retry accounts</button></p>}
    {list && list.length === 0 && <p className={s.empty}>No accounts yet. Connect a mailbox or calendar once, and Email and Calendar can both use it.</p>}
    {list && list.length > 0 && <ul className={s.cards} aria-label="Mail and calendar accounts">
      {list.map(a => <Card key={a.id} account={a} now={now} focus={ret?.connected === a.id}
        onSignIn={() => a.provider === "microsoft" || a.provider === "google" ? void signIn(a.provider, a.id) : void reconnect(a)}
        onEdit={() => show({ kind: "password", mode: a.provider === "caldav" ? "caldav" : "imap", prefill: a })}
        onRemove={() => setRemoving(a)} onRenamed={() => void refresh()} />)}
    </ul>}

    {panel?.kind === "picker" && <Drawer title="Connect an account" hint="Where does the mailbox or calendar live?" onClose={() => setPanel(null)}>
      <div className={s.tiles}>
        {([["microsoft", "Sign in with Microsoft", "Microsoft 365 or Outlook.com. Email and Calendar."], ["google", "Sign in with Google", "Gmail or Workspace. Email and Calendar."]] as const).map(([p, t, d]) =>
          <button key={p} type="button" className={s.tile} onClick={() => void signIn(p)}>
            <span className={s.avatar} aria-hidden="true">{KIND[p].letter}</span><span><b>{t}</b><small>{d}{clientFor(p) && !isSet(clientFor(p)!) ? " Setup needed." : ""}</small></span></button>)}
        <button type="button" className={s.tile} onClick={() => show({ kind: "password", mode: "imap" })}>
          <span className={s.avatar} aria-hidden="true">@</span><span><b>IMAP and SMTP</b><small>Email only. Uses an app password.</small></span></button>
        <button type="button" className={s.tile} onClick={() => show({ kind: "password", mode: "caldav" })}>
          <span className={s.avatar} aria-hidden="true">C</span><span><b>CalDAV</b><small>Calendar only. Nextcloud, Fastmail and others.</small></span></button>
      </div>
    </Drawer>}
    {panel?.kind === "guide" && <Drawer wide title={`Sign in with ${panel.provider === "google" ? "Google" : "Microsoft"}: setup`} onClose={() => setPanel(null)}>
      {guideClient ? <ProviderGuide key={panel.provider} client={guideClient} notice={panel.notice}
        onSaved={() => void client.invalidateQueries({ queryKey: ["hub", "oauth-clients"] })} onSignIn={() => void signIn(panel.provider)} />
        : <p className={s.err} role="alert">{oauth.isError ? words(oauth.error) : "Loading the setup guide…"}</p>}
    </Drawer>}
    {panel?.kind === "password" && <Drawer title={panel.mode === "imap" ? "IMAP and SMTP" : "CalDAV"} hint="Use an app password from your provider." onClose={() => setPanel(null)}>
      <PasswordAccountForm mode={panel.mode} prefill={panel.prefill} onDone={() => { setPanel(null); void refresh(); }} />
    </Drawer>}
    {removing && <RemoveDialog account={removing} onClose={() => setRemoving(null)} onRemoved={r => { setOutcome(r); void refresh(); }} />}
  </section>;
}
