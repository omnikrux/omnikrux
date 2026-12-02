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

/** The note at the top of a provider's form: what to do first, a button to the provider's own page, and a link to copy for a phone. */
function Guide({ provider }: { provider: MailProvider }) {
  const [copied, setCopied] = useState(false);
  async function copy() { try { await navigator.clipboard.writeText(provider.guide.link); setCopied(true); } catch { /* the link is also shown as a real link */ } }
  return <aside className={s.status} aria-label={`${provider.name} guide`}>
    <p><b>{provider.guide.title}</b></p>
    <ol>{provider.guide.steps.map(t => <li key={t}>{t}</li>)}</ol>
    <div className={s.foot}>
      <a className={s.btn} href={provider.guide.link} target="_blank" rel="noreferrer">{provider.bridge ? "Get Proton Mail Bridge" : "Create app password"}</a>
      <button type="button" className={s.btn} onClick={() => void copy()}>{copied ? "Copied" : "Copy link"}</button>
    </div>
    <ul>{provider.guide.limits.map(t => <li key={t} className={s.sm}>{t}</li>)}</ul>
  </aside>;
}

/** The result of Test, one line per half, so a half that failed is named. */
function lines(r: TestResult): { text: string; ok: boolean }[] {
  const half = (name: string, h?: { ok: boolean; message: string | null }) => h && { ok: h.ok, text: h.ok ? `${name} works.` : `${name}: ${h.message ?? "failed."}` };
  return [half("Receiving", r.receiving), half("Sending", r.sending), half("Calendar", r.calendar)].filter((x): x is { text: string; ok: boolean } => !!x);
}

/**
 * IMAP and SMTP (mail) or CalDAV (calendar) with an app password. `provider` is a named provider: its servers are
 * filled in and hidden, and mail plus calendar connect with one save. `prefill` is an account being fixed: the password stays empty.
 */
export function PasswordAccountForm({ mode, prefill, provider, address: first, onSaved, onDone }: {
  mode: "imap" | "caldav"; prefill?: Account; provider?: MailProvider; address?: string; onSaved?: () => void; onDone: (a: Account) => void;
}) {
  const srv = prefill?.server;
  const [address, setAddress] = useState(prefill?.address ?? first ?? "");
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
  const cal = provider?.caldav;
  const signIn = provider?.username === "local" && provider.domains.includes(domainOf(address) ?? "") ? address.split("@")[0] : (username || address);

  const base = () => ({ address: address.trim(), ...(name.trim() ? { name: name.trim() } : {}), username: signIn.trim(), password });
  const mailBody = (): PasswordBody => ({ provider: "imap", ...base(), imap, smtp, ...(bridge && print ? { cert_sha256: print } : {}) });
  const calBody = (u: string): PasswordBody => ({ provider: "caldav", ...base(), caldav: { url: u.trim() } });
  const changed = () => { run.current++; setError(null); setTested(null); setMailSaved(null); };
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
    setError(null); setBusy(true);
    try {
      if (mode === "caldav") return onDone(await addPasswordAccount(calBody(url)));
      const mail = mailSaved ?? await addPasswordAccount(mailBody());
      setMailSaved(mail);
      onSaved?.();
      if (cal) {
        try { await addPasswordAccount(calBody(cal)); } catch (err) { setError(`Mail is connected. The calendar did not connect: ${words(err)}`); return; }
      }
      onDone(mail);
    } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }

  const named = !!provider && !prefill;
  const results = tested ? lines(tested) : [];
  return <form className={s.form} onSubmit={submit} onChange={changed}>
    {named && <Guide provider={provider} />}
    {error && <p className={s.err} role="alert">{error}</p>}
    <label className={s.field}>Email address<input type="email" required value={address} placeholder={provider?.example} onChange={e => setAddress(e.target.value)} autoComplete="off" /><small>Your full email address goes here.</small></label>
    <label className={s.field}>Account name (optional)<input value={name} maxLength={60} onChange={e => setName(e.target.value)} /></label>
    {mode === "imap" && (!named || bridge) && <>
      <Server label="IMAP" value={imap} onChange={moved(setImap)} />
      <Server label="SMTP" value={smtp} onChange={moved(setSmtp)} />
    </>}
    {mode === "caldav" && <label className={s.field}>CalDAV URL<input className={s.mono} type="url" required value={url} placeholder="https://cloud.example.org/remote.php/dav" onChange={e => setUrl(e.target.value)} /></label>}
    {!named && <label className={s.field}>User name<input value={username} placeholder={address} onChange={e => setUsername(e.target.value)} autoComplete="off" /><small>Leave empty to use the email address.</small></label>}
    <label className={s.field}>{bridge ? "Bridge password" : "App password"}<input type="password" required value={password} onChange={e => setPassword(e.target.value)} autoComplete="new-password" placeholder={prefill ? "Enter the password again" : undefined} /></label>
    {bridge && <div className={s.status}>
      <p><b>Bridge's certificate</b></p>
      {print ? <>
        <p className={s.sm}>SHA-256 fingerprint:</p><code className={s.mono}>{print.toUpperCase().match(/.{2}/g)?.join(":")}</code>
        <label><input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} /> I trust this certificate. OmniKrux will accept only this one for this account.</label>
      </> : <p className={s.sm}>Connect once to read the certificate Bridge uses, then confirm it.</p>}
      <button type="button" className={s.btn} disabled={busy || !imap.host} onClick={() => void show()}>{print ? "Check again" : "Show certificate"}</button>
    </div>}
    {microsoft && <p className={s.note} role="alert">{MICROSOFT_WORDS}</p>}
    {results.length > 0 && <ul aria-label="Test result" role="status">{results.map(r => <li key={r.text} className={r.ok ? s.sm : s.err}>{r.text}</li>)}</ul>}
    <div className={s.foot}>
      <button type="button" className={s.btn} disabled={busy || microsoft || !password || (bridge && !(print && confirmed))} onClick={() => void test()}>Test</button>
      <button type="submit" className={s.primary} disabled={busy || microsoft || (bridge && !(print && confirmed))}>{busy ? "Connecting…" : mailSaved ? "Try the calendar again" : "Connect account"}</button>
    </div>
  </form>;
}
