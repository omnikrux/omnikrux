import { useEffect, useId, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useNow } from "../../hooks/useNow";
import { DialogShell } from "../dock/ConfirmDialog";
import c from "../dock/ConfirmDialog.module.css";
import { formatAgo } from "../territories/model";
import {
  getAccounts, getMxHosts, getOauthClients, HubError, oauthStart, reconnectAccount, removeAccount, renameAccount, words,
  type Account, type AccountProvider, type AppRef, type NextcloudStart, type OauthClient, type Provider,
} from "./api/hubAccounts";
import { HelpTip } from "../chrome/HelpTip";
import { Drawer } from "./Drawer";
import { domainOf, guessByDomain, guessByMx, PROVIDERS, type Guess, type MailProvider } from "./mailProviders";
import { NextcloudSignIn } from "./NextcloudSignIn";
import { PasswordAccountForm, forgetTypedAddress } from "./PasswordAccountForm";
import { ShareDrawer } from "./ShareDrawer";
import { isSet, ProviderGuide } from "./ProviderGuide";
import settings from "./SettingsView.module.css";
import s from "./HubSettings.module.css";

/** Where the browser leaves for the provider's sign-in page (a seam for tests: jsdom cannot navigate). */
export const leave = { to: (url: string) => window.location.assign(url) };

const KIND: Record<AccountProvider, { name: string; letter: string }> = {
  microsoft: { name: "Microsoft 365", letter: "M" }, google: { name: "Google", letter: "G" },
  imap: { name: "IMAP and SMTP", letter: "@" }, caldav: { name: "CalDAV", letter: "C" },
};
const HOW = { microsoft: "Signed in with Microsoft", google: "Signed in with Google", nextcloud: "Signed in with Nextcloud", password: "Signed in with an app password" } as const;
const STATE = { connected: ["Connected", s.ok], sign_in_expired: ["Sign-in expired", s.warn], unreachable: ["Could not reach server", s.bad] } as const;
const ERRORS: Record<string, string> = {
  access_denied: "Sign-in was cancelled. Nothing was connected.",
  sign_in_expired_try_again: "The sign-in took too long. Nothing was connected. Try again.",
  sign_in_failed: "Sign-in did not finish. Nothing was connected.",
  provider_unreachable: "The provider did not answer. Nothing was connected. Try again in a minute.",
  no_address: "The provider did not share an email address. Nothing was connected.",
  wrong_account: "You signed in as a different mailbox. Sign in again with the account on the card.",
  audit_unavailable: "The audit log is not available, so nothing was connected. Try again.",
  account_taken: "Someone else already connected this account. Ask them to share it with you.",
};
export const returnError = (code: string) => ERRORS[code] ?? "Sign-in did not finish. Nothing was connected.";
const apps = (list: AppRef[]) => list.map(a => a.title).join(" and ");

type Panel = { kind: "picker" } | { kind: "nextcloud"; again?: NextcloudStart } | { kind: "guide"; provider: Provider; notice?: string } | { kind: "password"; mode: "imap" | "caldav"; prefill?: Account; provider?: MailProvider; address?: string; calendarUrl?: string };

const domain = (url?: string) => { try { return url ? new URL(url).hostname.split(".").slice(-2).join(".") : ""; } catch { return ""; } };
/** Whether a mailbox and a calendar came from one connect to a named provider (the only way one app password saves both). */
const oneConnect = (mail: Account, cal: Account) => cal.provider === "caldav" && cal.signin === "password" && mail.mine === cal.mine && mail.owner === cal.owner
  && mail.address.toLowerCase() === cal.address.toLowerCase()
  && PROVIDERS.some(p => !!p.caldav && p.imap.host === mail.server?.imap?.host && domain(p.caldav) === domain(cal.server?.caldav?.url));

/** One connect with an app password saves a mailbox and its calendar as two hub accounts with one address: they show as one card. */
export function grouped(list: Account[]): [Account, Account?][] {
  const paired = new Set<string>();
  const cards: [Account, Account?][] = list.map(a => {
    const cal = a.provider === "imap" ? list.find(b => !paired.has(b.id) && oneConnect(a, b)) : undefined;
    if (cal) paired.add(cal.id);
    return cal ? [a, cal] : [a];
  });
  return cards.filter(([a]) => !paired.has(a.id));
}
const uniq = (list: AppRef[]) => list.filter((a, i) => list.findIndex(b => b.id === a.id) === i);

function RemoveDialog({ accounts, onClose, onRemoved, onChanged }: { accounts: Account[]; onClose: () => void; onRemoved: (r: { forgotten_by: AppRef[]; unanswered: AppRef[] }) => void; onChanged: () => void }) {
  const account = accounts[0];
  const usedBy = uniq(accounts.flatMap(a => a.used_by));
  const id = useId();
  const cancel = useRef<HTMLButtonElement>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function confirm() {
    setBusy(true); setError(null);
    try {
      const done = [];
      for (const a of accounts) {
        try { done.push(await removeAccount(a.id)); }
        catch (err) { if (!(err instanceof HubError && err.status === 404)) throw err; } // removed by an earlier try
      }
      onRemoved({ forgotten_by: uniq(done.flatMap(r => r.forgotten_by)), unanswered: uniq(done.flatMap(r => r.unanswered)) });
      onClose();
    } catch (err) { setError(words(err)); onChanged(); } finally { setBusy(false); }
  }
  return createPortal(<DialogShell provider="hub" busy={busy} onCancel={onClose} first={cancel} labelledBy={`${id}-t`} describedBy={`${id}-b`}>
    <h2 className={c.title} id={`${id}-t`}>Remove {account.address}?</h2>
    <div id={`${id}-b`}><p>{usedBy.length ? `${apps(usedBy)} will forget this account and its synced data.` : "Email and Calendar, where they use it, will forget its synced data."} The mailbox itself is not touched.</p></div>
    {error && <p className={c.error} role="alert">{error}</p>}
    <div className={c.actions}>
      <button type="button" className={c.btn} ref={cancel} disabled={busy} onClick={onClose}>Cancel</button>
      <button type="button" className={`${c.btn} ${c.danger}`} disabled={busy} onClick={() => void confirm()}>{busy ? "Removing…" : "Remove account"}</button>
    </div>
  </DialogShell>, document.body);
}

function Card({ account, also, now, onSignIn, onEdit, onRemove, onRenamed, onShare, focus }: {
  account: Account; also?: Account; now: Date; onSignIn: () => void; onEdit: () => void; onRemove: () => void; onRenamed: () => void; onShare: () => void; focus: boolean;
}) {
  const ref = useRef<HTMLLIElement>(null);
  const [renaming, setRenaming] = useState(false);
  const [name, setName] = useState(account.name);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => { if (focus) ref.current?.focus(); }, [focus]);
  const both = also ? [account, also] : [account];
  const shown = both.find(a => a.state !== "connected") ?? account; // the half that needs attention speaks for the card
  const kind = also ? { name: "IMAP, SMTP and CalDAV", letter: KIND.imap.letter } : KIND[account.provider];
  const [stateText, tone] = STATE[shown.state];
  const needs = both.flatMap(a => a.needs), usedBy = uniq(both.flatMap(a => a.used_by)), missing = both.flatMap(a => a.missing);
  const email = needs.some(n => n.startsWith("mail")), calendar = needs.includes("calendar");
  const password = (account.provider === "imap" || account.provider === "caldav") && account.signin !== "nextcloud";
  const shared = account.shared_with?.length ?? 0;
  const lastUsed = both.map(a => a.last_used_at).filter((x): x is string => !!x).sort().pop();

  async function rename(e: React.FormEvent) {
    e.preventDefault();
    try { for (const a of both) await renameAccount(a.id, name.trim()); setRenaming(false); setError(null); onRenamed(); } catch (err) { setError(words(err)); onRenamed(); }
  }
  return <li className={s.card} ref={ref} tabIndex={-1} data-state={account.state} data-account={account.id} aria-label={`${account.name}, ${account.address}`}>
    <div className={s.top}>
      <span className={s.avatar} aria-hidden="true">{kind.letter}</span>
      <div className={s.who}><strong>{account.name}</strong>{account.name !== account.address && <span>{account.address}</span>}</div>
    </div>
    <div className={s.toggles}>
      <span className={s.tg}><span>Email</span>{both.some(a => a.provider !== "caldav") ? <span className={s.sm}>{email ? "In use" : "Available"}</span> : <span className={s.sm}>Not offered</span>}</span>
      <span className={s.tg}><span>Calendar</span>{both.some(a => a.provider !== "imap") ? <span className={s.sm}>{calendar ? "In use" : "Available"}</span> : <span className={s.sm}>Not offered</span>}</span>
    </div>
    <span className={s.sm}>{kind.name}. {HOW[account.signin] ?? HOW.password}. {usedBy.length ? `Used by ${apps(usedBy)}. ` : ""}{lastUsed ? `Last used ${formatAgo(lastUsed, now)}.` : ""}</span>
    <span className={s.sm}>{account.mine ? (shared ? `Yours. Shared with ${shared === 1 ? "one person or group" : `${shared} people or groups`}.` : "Yours. Only you can use it.") : `Shared with you by ${account.owner || "its owner"}.`}</span>
    {shown.last_error && shown.state !== "connected" && <p className={s.err}>{shown.last_error}</p>}
    {missing.map(m => <p key={m.id} className={s.note}>{m.title} cannot use this account yet. Sign in again to allow it.</p>)}
    {renaming && <form className={s.inline} onSubmit={rename}>
      <label className={s.field}>Account name<input value={name} maxLength={60} required onChange={e => setName(e.target.value)} autoFocus /></label>
      <button type="submit" className={s.primary}>Save name</button>
      <button type="button" className={s.btn} onClick={() => { setRenaming(false); setName(account.name); }}>Cancel</button>
    </form>}
    {error && <p className={s.err} role="alert">{error}</p>}
    <div className={s.foot}>
      <span className={`${s.chip} ${tone}`}>{stateText}</span>
      {account.mine && <>
        {(shown.state === "sign_in_expired" || missing.length > 0 || account.signin === "nextcloud") && <button type="button" className={s.primary} onClick={onSignIn}>Sign in again</button>}
        {password && <button type="button" className={s.btn} onClick={onEdit}>Edit connection</button>}
        <button type="button" className={s.btn} onClick={() => setRenaming(true)}>Rename</button>
        <button type="button" className={s.btn} aria-label={`Share ${account.address}`} onClick={onShare}>Share</button>
        <button type="button" className={s.btn} aria-label={`Remove ${account.address}`} onClick={onRemove}>Remove</button>
      </>}
    </div>
  </li>;
}

/** Add an account starts with the address: a known domain, or the host of a custom domain's mail, picks the provider. */
function StartWithAddress({ onSignIn, onProvider }: { onSignIn: (p: "microsoft" | "google") => void; onProvider: (p: MailProvider, address: string) => void }) {
  const [address, setAddress] = useState("");
  const [busy, setBusy] = useState(false);
  const [hint, setHint] = useState<{ text: string; guess?: Guess } | null>(null);
  const act = (g: NonNullable<Guess>) => g.kind === "sign-in" ? onSignIn(g.provider) : onProvider(g.provider, address.trim());
  async function go(e: React.FormEvent) {
    e.preventDefault();
    setHint(null);
    const domain = domainOf(address);
    if (!domain) return setHint({ text: "Enter a full email address, or pick a provider below." });
    const known = guessByDomain(address);
    if (known) return act(known);
    setBusy(true);
    try {
      const guess = guessByMx(await getMxHosts(domain));
      setHint(guess ? { text: `Mail for ${domain} is hosted by ${guess.kind === "sign-in" ? (guess.provider === "google" ? "Google" : "Microsoft") : guess.provider.name}.`, guess }
        : { text: "No provider recognised. Pick one below, or Other." });
    } catch { setHint({ text: "Could not look the domain up. Pick a provider below." }); } finally { setBusy(false); }
  }
  return <form className={s.form} noValidate onSubmit={e => void go(e)} aria-label="Start with your address">
    <label className={s.field}>Email address<input type="email" value={address} placeholder="you@example.com" onChange={e => { setAddress(e.target.value); setHint(null); }} autoComplete="off" /><small>OmniKrux picks the provider from your address. You can change it.</small></label>
    <button type="submit" className={s.primary} disabled={busy || !address.trim()}>{busy ? "Looking…" : "Continue"}</button>
    {hint && <p className={s.sm} role="status">{hint.text} {hint.guess && <button type="button" className={s.btn} onClick={() => act(hint.guess!)}>Use {hint.guess.kind === "sign-in" ? `Sign in with ${hint.guess.provider === "google" ? "Google" : "Microsoft"}` : hint.guess.provider.name}</button>}</p>}
  </form>;
}

/** Settings, Mail and calendar accounts: connect once, the apps listed on a card share it. */
export function MailAccountsSection({ ret }: { ret?: { connected?: string; error?: string } }) {
  const hid = useId();
  const client = useQueryClient();
  const now = useNow(30000);
  useEffect(() => forgetTypedAddress, []); // a typed address is kept only while this section is open
  const accounts = useQuery({ queryKey: ["hub", "accounts"], queryFn: getAccounts, retry: false });
  const oauth = useQuery({ queryKey: ["hub", "oauth-clients"], queryFn: getOauthClients, retry: false });
  const [panel, setPanel] = useState<Panel | null>(null);
  const [removing, setRemoving] = useState<Account[] | null>(null);
  const [sharing, setSharing] = useState<Account[] | null>(null);
  const [outcome, setOutcome] = useState<{ forgotten_by: AppRef[]; unanswered: AppRef[] } | null>(null);
  const [problem, setProblem] = useState<string | null>(ret?.error ? returnError(ret.error) : null);
  const refresh = () => {
    // Email and Calendar list the hub's accounts too: they must not keep showing a removed one.
    void client.invalidateQueries({ queryKey: ["email"] });
    void client.invalidateQueries({ queryKey: ["calendar"] });
    return client.invalidateQueries({ queryKey: ["hub", "accounts"] });
  };
  const [back, setBack] = useState(false); // the open form came from the provider list
  const go = (p: Panel | null) => { setBack(panel?.kind === "picker" && p !== null); setPanel(p); };
  const show = (p: Panel) => { setProblem(null); go(p); };
  const clientFor = (p: Provider): OauthClient | undefined => oauth.data?.find(o => o.provider === p);

  async function signIn(provider: Provider, accountId?: string) {
    setProblem(null);
    const cfg = clientFor(provider);
    if (!accountId && !(cfg && isSet(cfg))) {
      go({ kind: "guide", provider, notice: `Add the ${provider === "google" ? "Google" : "Microsoft"} client ID and secret first. The setup guide shows where to find them.` });
      return;
    }
    try { leave.to((await oauthStart(provider, accountId)).authorize_url); } catch (err) {
      if (err instanceof HubError && err.code === "client_not_set") go({ kind: "guide", provider, notice: err.message });
      else setProblem(words(err));
    }
  }
  const edit = (a: Account, also?: Account): Panel => ({ kind: "password", mode: a.provider === "caldav" ? "caldav" : "imap", prefill: a, provider: a.server?.pinned ? PROVIDERS.find(p => p.bridge) : undefined, calendarUrl: also?.server?.caldav?.url });
  async function reconnect(a: Account, also?: Account) {
    setProblem(null);
    try {
      const r = await reconnectAccount(a.id);
      if (r.sign_in_id && r.login_url) return setPanel({ kind: "nextcloud", again: { sign_in_id: r.sign_in_id, login_url: r.login_url } });
      leave.to(r.authorize_url!);
    } catch (err) {
      if (err instanceof HubError && err.code === "use_password_form") setPanel(edit(a, also));
      else setProblem(words(err));
    }
  }

  const list = accounts.data;
  const guideClient = panel?.kind === "guide" ? clientFor(panel.provider) : undefined;
  return <section className={settings.section} id="mail-accounts" aria-labelledby={`${hid}-h`}>
    <div className={settings.sh}>
      <h2 id={`${hid}-h`}>Mail and calendar accounts</h2>
      <HelpTip label="About accounts">Each account is connected once. The apps listed on it share it.</HelpTip>
      <button type="button" className={`${s.primary} ${settings.push}`} onClick={() => show({ kind: "picker" })}>Add an account</button>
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
      {grouped(list).map(([a, also]) => <Card key={a.id} account={a} also={also} now={now} focus={ret?.connected === a.id || ret?.connected === also?.id}
        onSignIn={() => a.provider === "microsoft" || a.provider === "google" ? void signIn(a.provider, a.id) : void reconnect(a, also)}
        onEdit={() => show(edit(a, also))}
        onRemove={() => setRemoving(also ? [a, also] : [a])} onRenamed={() => void refresh()} onShare={() => setSharing(also ? [a, also] : [a])} />)}
    </ul>}

    {panel?.kind === "picker" && <Drawer title="Connect an account" hint="Where does the mailbox or calendar live?" onClose={() => setPanel(null)}>
      <StartWithAddress onSignIn={p => void signIn(p)} onProvider={(provider, address) => show({ kind: "password", mode: "imap", provider, address })} />
      <div className={s.pgrp}>Sign in with<HelpTip label="How sign-in works">You sign in on the provider's own page. OmniKrux never sees your password.</HelpTip></div>
      <div className={s.tiles}>
        {([["microsoft", "Sign in with Microsoft", "Microsoft 365 or Outlook.com. Email and Calendar."], ["google", "Sign in with Google", "Gmail or Workspace. Email and Calendar."]] as const).map(([p, t, d]) =>
          <button key={p} type="button" className={s.tile} onClick={() => void signIn(p)}>
            <span className={s.avatar} aria-hidden="true">{KIND[p].letter}</span><span><b>{t}</b><small>{d}{clientFor(p) && !isSet(clientFor(p)!) ? " Setup needed." : ""}</small></span></button>)}
        <button type="button" className={s.tile} onClick={() => show({ kind: "nextcloud" })}>
          <span className={s.avatar} aria-hidden="true">N</span><span><b>Nextcloud</b><small>Calendar only. Signs in on your Nextcloud's own page, no password to copy.</small></span></button>
      </div>
      <div className={s.pgrp}>With an app password<HelpTip label="What an app password is">A separate password your provider creates for one app, so your main password stays private. Make one in your provider's security settings.</HelpTip></div>
      <div className={s.tiles}>
        {PROVIDERS.map(p => <button key={p.id} type="button" className={s.tile} onClick={() => show({ kind: "password", mode: "imap", provider: p })}>
          <span className={s.avatar} aria-hidden="true">{p.letter}</span><span><b>{p.name}</b><small>{p.caldav ? "Email and Calendar." : "Email only."} {p.bridge ? "Through Proton Mail Bridge." : "Uses an app password."}</small></span></button>)}
      </div>
      <div className={s.others}>
        <button type="button" className={s.tile} onClick={() => show({ kind: "password", mode: "imap" })}>
          <span className={s.avatar} aria-hidden="true">@</span><span><b>Other (IMAP and SMTP)</b><small>Email only. Any server, with an app password.</small></span></button>
        <button type="button" className={s.tile} onClick={() => show({ kind: "password", mode: "caldav" })}>
          <span className={s.avatar} aria-hidden="true">C</span><span><b>Other calendar (CalDAV)</b><small>Calendar only. Any CalDAV server, with an app password.</small></span></button>
      </div>
    </Drawer>}
    {panel?.kind === "guide" && <Drawer wide onBack={back ? () => setPanel({ kind: "picker" }) : undefined} title={`Sign in with ${panel.provider === "google" ? "Google" : "Microsoft"}: setup`} onClose={() => setPanel(null)}>
      {guideClient ? <ProviderGuide key={panel.provider} client={guideClient} notice={panel.notice}
        onSaved={() => void client.invalidateQueries({ queryKey: ["hub", "oauth-clients"] })} onSignIn={() => void signIn(panel.provider)} />
        : <p className={s.err} role="alert">{oauth.isError ? words(oauth.error) : "Loading the setup guide…"}</p>}
    </Drawer>}
    {panel?.kind === "nextcloud" && <Drawer title="Nextcloud" hint="Calendar. Signs in on your Nextcloud's own page." onClose={() => setPanel(null)}>
      <NextcloudSignIn key={panel.again?.sign_in_id ?? "new"} again={panel.again} onCancel={() => setPanel(back ? { kind: "picker" } : null)} onDone={() => { setPanel(null); void refresh(); }} />
    </Drawer>}
    {panel?.kind === "password" && <Drawer onBack={back ? () => setPanel({ kind: "picker" }) : undefined} title={panel.prefill ? `Edit connection: ${panel.prefill.address}` : panel.provider?.name ?? (panel.mode === "imap" ? "IMAP and SMTP" : "CalDAV")} hint={panel.provider?.bridge ? "Connects through Proton Mail Bridge." : "Use an app password from your provider."} onClose={() => setPanel(null)}>
      <PasswordAccountForm key={panel.provider?.id ?? panel.mode} mode={panel.mode} prefill={panel.prefill} provider={panel.provider} address={panel.address} calendarUrl={panel.calendarUrl} onSaved={() => void refresh()} onDone={() => { setPanel(null); void refresh(); }} />
    </Drawer>}
    {sharing && <ShareDrawer accounts={sharing} onClose={() => setSharing(null)} onChanged={() => void refresh()} />}
    {removing && <RemoveDialog accounts={removing} onClose={() => setRemoving(null)} onChanged={() => void refresh()} onRemoved={r => { setOutcome(r); void refresh(); }} />}
  </section>;
}
