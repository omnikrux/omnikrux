import { useState } from "react";
import { addPasswordAccount, words, type Account, type Endpoint, type Security } from "./api/hubAccounts";
import s from "./HubSettings.module.css";

const tls = (host: string, port: number, security: Security = "tls"): Endpoint => ({ host, port, security });
export const PRESETS: Record<string, { imap: Endpoint; smtp: Endpoint } | undefined> = {
  Gmail: { imap: tls("imap.gmail.com", 993), smtp: tls("smtp.gmail.com", 465) },
  iCloud: { imap: tls("imap.mail.me.com", 993), smtp: tls("smtp.mail.me.com", 587, "starttls") },
  Fastmail: { imap: tls("imap.fastmail.com", 993), smtp: tls("smtp.fastmail.com", 465) },
  Yahoo: { imap: tls("imap.mail.yahoo.com", 993), smtp: tls("smtp.mail.yahoo.com", 465) },
  Other: undefined,
};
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

/** IMAP and SMTP (mail) or CalDAV (calendar) with an app password. `prefill` is an account being fixed: the password stays empty. */
export function PasswordAccountForm({ mode, prefill, onDone }: { mode: "imap" | "caldav"; prefill?: Account; onDone: (a: Account) => void }) {
  const srv = prefill?.server;
  const [address, setAddress] = useState(prefill?.address ?? "");
  const [name, setName] = useState(prefill?.name ?? "");
  const [username, setUsername] = useState(srv?.username ?? "");
  const [password, setPassword] = useState("");
  const [preset, setPreset] = useState("Other");
  const [imap, setImap] = useState<Endpoint>(srv?.imap ?? blank());
  const [smtp, setSmtp] = useState<Endpoint>(srv?.smtp ?? { host: "", port: 465, security: "tls" });
  const [url, setUrl] = useState(srv?.caldav?.url ?? "");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const microsoft = mode === "imap" && (isMicrosoft(imap.host) || isMicrosoft(smtp.host));

  function pick(key: string) {
    setPreset(key);
    const p = PRESETS[key];
    if (p) { setImap(p.imap); setSmtp(p.smtp); }
  }
  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setError(null); setBusy(true);
    const base = { address: address.trim(), ...(name.trim() ? { name: name.trim() } : {}), username: (username || address).trim(), password };
    try {
      onDone(await addPasswordAccount(mode === "imap" ? { provider: "imap", ...base, imap, smtp } : { provider: "caldav", ...base, caldav: { url: url.trim() } }));
    } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }

  return <form className={s.form} onSubmit={submit} onChange={() => setError(null)}>
    {error && <p className={s.err} role="alert">{error}</p>}
    <label className={s.field}>Email address<input type="email" required value={address} onChange={e => setAddress(e.target.value)} autoComplete="off" /></label>
    <label className={s.field}>Account name (optional)<input value={name} maxLength={60} onChange={e => setName(e.target.value)} /></label>
    {mode === "imap" && <>
      <label className={s.field}>Provider
        <select value={preset} onChange={e => pick(e.target.value)}>{Object.keys(PRESETS).map(k => <option key={k}>{k}</option>)}</select>
      </label>
      <Server label="IMAP" value={imap} onChange={v => { setImap(v); setPreset("Other"); }} />
      <Server label="SMTP" value={smtp} onChange={v => { setSmtp(v); setPreset("Other"); }} />
    </>}
    {mode === "caldav" && <label className={s.field}>CalDAV URL<input className={s.mono} type="url" required value={url} placeholder="https://cloud.example.org/remote.php/dav" onChange={e => setUrl(e.target.value)} /></label>}
    <label className={s.field}>User name<input value={username} placeholder={address} onChange={e => setUsername(e.target.value)} autoComplete="off" /><small>Leave empty to use the email address.</small></label>
    <label className={s.field}>App password<input type="password" required value={password} onChange={e => setPassword(e.target.value)} autoComplete="new-password" placeholder={prefill ? "Enter the password again" : undefined} /></label>
    {microsoft && <p className={s.note} role="alert">{MICROSOFT_WORDS}</p>}
    <button type="submit" className={s.primary} disabled={busy || microsoft}>{busy ? "Connecting…" : "Connect account"}</button>
  </form>;
}
