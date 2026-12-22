import { useRef, useState } from "react";
import {
  addPasswordAccount, getCertFingerprint, testPasswordAccount, words,
  type Account, type Endpoint, type PasswordBody, type Security, type TestResult,
} from "./api/hubAccounts";
import { domainOf, type MailProvider } from "./mailProviders";
import s from "./HubSettings.module.css";

export const MICROSOFT_WORDS = "Microsoft accounts sign in with Microsoft.";
const isMicrosoft = (host: string) => /(^|\.)(office365\.com|outlook\.com)$/i.test(host.trim());

const blank = (): Endpoint => ({ host: "", port: 993, security: "tls" });
function Server({ label, value, onChange }: { label: string; value: Endpoint; onChange: (e: Endpoint) => void }) {
  return <div className={s.two}>
    <label className={s.field}>{label} server<input className={s.mono} value={value.host} onChange={e => onChange({ ...value, host: e.target.value })} spellCheck={false} /></label>
    <label className={s.field}>{label} port<input type="number" min={1} max={65535} value={value.port} onChange={e => onChange({ ...value, port: Number(e.target.value) })} /></label>
    <label className={s.field}>{label} security
      <select value={value.security} onChange={e => onChange({ ...value, security: e.target.value as Security })}>
        <option value="tls">TLS</option><option value="starttls">STARTTLS</option><option value="none">None</option>
      </select></label>
  </div>;
}

/** A small "?" beside a field: a plain-words explanation, closed until asked for. */
function Help({ topic, children }: { topic: string; children: React.ReactNode }) {
  const [open, setOpen] = useState(false);
  return <div className={s.helped}>
    {children}
    <button type="button" className={s.help} aria-label={`Help: ${topic}`} aria-expanded={open} onClick={() => setOpen(o => !o)}>?</button>
    {open && <p className={s.helptext} role="note">{HELP[topic]}</p>}
  </div>;
}
const HELP: Record<string, string> = {
  "email address": "Your full email address, like you@icloud.com. OmniKrux uses it to pick the provider and to name the account.",
  "user name": "The name you sign in to the mail server with. Most providers use your email address, so you can leave this empty.",
  "app password": "A code the provider makes only for OmniKrux. It is not your normal password. Create it with the button above and paste it here.",
  "bridge password": "The password Proton Mail Bridge made for mail programs. It is not your Proton password. Find it in Bridge under Mailbox details.",
  "receiving server": "The server OmniKrux reads your mail from (IMAP). Your provider's help page lists its name and port.",
  "sending server": "The server OmniKrux sends your mail through (SMTP). Your provider's help page lists its name and port.",
  "calendar address": "The CalDAV address of your calendar. Your provider's help page lists it.",
};

/** The note at the top of a provider's form: what to do first and one button to the provider's own page. On a phone the steps start folded so the form stays in view. */
function Guide({ provider }: { provider: MailProvider }) {
  const phone = typeof window.matchMedia === "function" && window.matchMedia("(max-width: 600px)").matches;
  const g = provider.guide;
  return <aside className={s.status} aria-label={`${provider.name} guide`}>
    <p><b>{g.title}</b></p>
    <p className={s.sm}>{g.why}</p>
    <details open={!phone}>
      <summary>Steps</summary>
      <ol>{g.steps.map(t => <li key={t}>{t}</li>)}</ol>
      <p className={s.sm}>{g.revoke.text}{g.revoke.link !== g.link && <> <a href={g.revoke.link} target="_blank" rel="noreferrer">Open the page</a></>}</p>
      <ul>{g.limits.map(t => <li key={t} className={s.sm}>{t}</li>)}</ul>
    </details>
    <div className={s.foot}>
      <a className={s.btn} href={g.link} target="_blank" rel="noreferrer">{provider.bridge ? "Get Proton Mail Bridge" : ["gmx", "maildotcom"].includes(provider.id) ? "Open the setup page" : "Create app password"}</a>
    </div>
  </aside>;
}

/** The result of Test, one line per half, so a half that failed is named. */
function lines(r: TestResult): { text: string; ok: boolean }[] {
  const half = (name: string, h?: { ok: boolean; message: string | null }) => h && { ok: h.ok, text: h.ok ? `${name} works.${h.message ? ` ${h.message}` : ""}` : `${name}: ${h.message ?? "failed."}` };
  return [half("Receiving", r.receiving), half("Sending", r.sending), half("Calendar", r.calendar)].filter((x): x is { text: string; ok: boolean } => !!x);
}

/**
 * IMAP and SMTP (mail) or CalDAV (calendar) with an app password. `provider` is a named provider: its servers are
 * filled in and hidden, and mail plus calendar connect with one save. `prefill` is an account being fixed: the password stays empty.
 * `calendarUrl` is the calendar saved with that mailbox: a fix saves it again with the new password.
 */
/** The address typed so far, kept when Back goes to the provider list and a provider is picked again (never the password). */
let typedAddress = "";
export const forgetTypedAddress = () => { typedAddress = ""; };

export function PasswordAccountForm({ mode, prefill, provider, address: first, calendarUrl, onSaved, onDone }: {
  mode: "imap" | "caldav"; prefill?: Account; provider?: MailProvider; address?: string; calendarUrl?: string; onSaved?: () => void; onDone: (a: Account) => void;
}) {
  const srv = prefill?.server;
  const [address, setAddress] = useState(prefill?.address ?? first ?? typedAddress);
  const [name, setName] = useState(prefill?.name ?? "");
  const [username, setUsername] = useState(srv?.username ?? "");
  const [password, setPassword] = useState("");
  const [imap, setImap] = useState<Endpoint>(srv?.imap ?? provider?.imap ?? blank());
  const [smtp, setSmtp] = useState<Endpoint>(srv?.smtp ?? provider?.smtp ?? { host: "", port: 465, security: "tls" });
  const [url, setUrl] = useState(srv?.caldav?.url ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [tested, setTested] = useState<TestResult | null>(null);
  const [print, setPrint] = useState<string | null>(null); // Bridge: the certificate shown, then confirmed
  const [confirmed, setConfirmed] = useState(false);
  const [mailSaved, setMailSaved] = useState<Account | null>(null);
  const run = useRef(0); // a Test answer that arrives after a field changed is for old values: dropped
  const bridge = !!provider?.bridge;
  const microsoft = mode === "imap" && (isMicrosoft(imap.host) || isMicrosoft(smtp.host));
  const cal = provider?.caldav ?? calendarUrl;
  const signIn = provider?.username === "local" && provider.domains.includes(domainOf(address) ?? "") ? address.split("@")[0] : (username || address);

  const base = () => ({ address: address.trim(), ...(name.trim() ? { name: name.trim() } : {}), username: signIn.trim(), password });
  const mailBody = (): PasswordBody => ({ provider: "imap", ...base(), imap, smtp, ...(bridge && print ? { cert_sha256: print } : {}) });
  const calBody = (u: string): PasswordBody => ({ provider: "caldav", ...base(), caldav: { url: u.trim() } });
  const changed = (e: React.FormEvent) => {
    run.current++; setError(null); setTested(null);
    if ((e.target as HTMLElement).dataset.keepsaved === undefined) setMailSaved(null); // renaming does not change what was saved
  };
  const moved = (set: (e: Endpoint) => void) => (e: Endpoint) => { set(e); setPrint(null); setConfirmed(false); };

  async function show() {
    setError(null); setBusy(true);
    try { setPrint(await getCertFingerprint("imap", imap)); setConfirmed(false); } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }
  async function test() {
    setError(null); setBusy(true);
    const mine = ++run.current;
    try {
      const mail = mode === "imap" ? await testPasswordAccount(mailBody()) : {};
      const calendar = mode === "caldav" ? await testPasswordAccount(calBody(url)) : cal ? await testPasswordAccount(calBody(cal)) : {};
      if (mine === run.current) setTested({ ...mail, ...calendar });
    } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null); setTested(null); setBusy(true); // a Test line and the Connect error would say the same thing twice
    try {
      if (mode === "caldav") { const a = await addPasswordAccount(calBody(url)); typedAddress = ""; return onDone(a); }
      const mail = mailSaved ?? await addPasswordAccount(mailBody());
      setMailSaved(mail);
      onSaved?.();
      if (cal) {
        try { await addPasswordAccount(calBody(cal)); } catch (err) { setError(`Mail is connected. The calendar did not connect: ${words(err)}`); return; }
      }
      typedAddress = "";
      onDone(mail);
    } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }

  const named = !!provider && !prefill;
  const results = tested ? lines(tested) : [];
  return <form className={s.form} onSubmit={submit} onChange={changed}>
    {named && <Guide provider={provider} />}
    {error && <p className={s.err} role="alert">{error}</p>}
    <Help topic="email address"><label className={s.field}>Email address<input type="email" required value={address} placeholder={provider?.example} onChange={e => { typedAddress = e.target.value; setAddress(e.target.value); }} autoComplete="off" /></label></Help>
    <label className={s.field}>Account name (optional)<input data-keepsaved value={name} maxLength={60} onChange={e => setName(e.target.value)} /></label>
    {mode === "imap" && (!named || bridge) && <>
      <Help topic="receiving server"><Server label="IMAP" value={imap} onChange={moved(setImap)} /></Help>
      <Help topic="sending server"><Server label="SMTP" value={smtp} onChange={moved(setSmtp)} /></Help>
    </>}
    {mode === "caldav" && <Help topic="calendar address"><label className={s.field}>CalDAV URL<input className={s.mono} type="url" required value={url} placeholder="https://caldav.example.org/dav/" onChange={e => setUrl(e.target.value)} /><small>http:// works only for this machine (localhost or host.docker.internal). Any other server needs https://.</small></label></Help>}
    {!named && <Help topic="user name"><label className={s.field}>User name<input value={username} placeholder={address} onChange={e => setUsername(e.target.value)} autoComplete="off" /><small>Leave empty to use the email address.</small></label></Help>}
    <Help topic={bridge ? "bridge password" : "app password"}><label className={s.field}>{bridge ? "Bridge password" : "App password"}<input type="password" required value={password} onChange={e => setPassword(e.target.value)} autoComplete="new-password" placeholder={prefill ? "Enter the password again" : undefined} /></label></Help>
    {bridge && <div className={s.status}>
      <p><b>Bridge's certificate</b></p>
      {print ? <>
        <p className={s.sm}>SHA-256 fingerprint:</p><code className={s.mono}>{print.toUpperCase().match(/.{2}/g)?.join(":")}</code>
        <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} /> I trust this certificate. OmniKrux will accept only this one for this account.</label>
      </> : <p className={s.sm}>Connect once to read the certificate Bridge uses, then confirm it.</p>}
      <button type="button" className={s.btn} disabled={busy || !imap.host} onClick={() => void show()}>{print ? "Check again" : "Show certificate"}</button>
    </div>}
    {microsoft && <p className={s.note} role="alert">{MICROSOFT_WORDS}</p>}
    <div style={{ minHeight: "3.5em" }}>{results.length > 0 && <ul aria-label="Test result" role="status">{results.map(r => <li key={r.text} className={r.ok ? s.sm : s.err}>{r.ok ? "✓ " : ""}{r.text}</li>)}</ul>}</div>
    <div className={s.foot}>
      <button type="button" className={s.btn} disabled={busy || microsoft || !password || !address.trim() || (mode === "caldav" && !url.trim()) || (bridge && !(print && confirmed))} onClick={() => void test()}>Test</button>
      {!busy && !password && <small className={s.sm}>Enter the password to test.</small>}
      <button type="submit" className={s.primary} disabled={busy || microsoft || (bridge && !(print && confirmed))}>{busy ? (prefill ? "Saving…" : "Connecting…") : mailSaved ? "Try the calendar again" : prefill ? "Save" : "Connect account"}</button>
    </div>
  </form>;
}
