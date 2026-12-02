import { useState } from "react";
import { putOauthClient, words, type OauthClient, type Provider } from "./api/hubAccounts";
import s from "./HubSettings.module.css";

const NAME = { microsoft: "Microsoft", google: "Google" } as const;
const STEPS: Record<Provider, { title: string; text: string; link?: [string, string] }[]> = {
  microsoft: [
    { title: "Create the app registration", text: "In the Entra admin center open App registrations, then New registration. Name it OmniKrux and allow work, school and personal accounts.", link: ["Open Entra admin center", "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"] },
    { title: "Add the redirect URL", text: "Choose platform Web and paste this exact address." },
    { title: "Allow mail and calendar", text: "Under API permissions add Microsoft Graph delegated permissions: Mail.ReadWrite, Mail.Send, Calendars.ReadWrite, offline_access." },
    { title: "Create a client secret", text: "Under Certificates and secrets choose New client secret. Copy the value right away, Microsoft shows it once." },
    { title: "Paste the two values", text: "The client ID is on the Overview page. Paste both in Your values." },
  ],
  google: [
    { title: "Create a project", text: "In Google Cloud Console create a project, then open APIs and services and set up the OAuth consent screen.", link: ["Open Google Cloud Console", "https://console.cloud.google.com/apis/credentials"] },
    { title: "Turn on the APIs", text: "Under Library enable the Gmail API and the Google Calendar API." },
    { title: "Create the OAuth client", text: "Under Credentials choose Create credentials, OAuth client ID, type Web application. Add this redirect URL." },
    { title: "Allow mail and calendar", text: "On the consent screen add the Gmail and Google Calendar scopes, and add your own address as a test user while the app is in testing." },
    { title: "Paste the two values", text: "Copy the client ID and client secret Google shows, and paste them in Your values." },
  ],
};

export const isSet = (c: OauthClient) => !!c.client_id && c.secret_set;

/** The numbered setup steps, the redirect URL with a copy button, and the sticky "Your values" panel. */
export function ProviderGuide({ client, notice, onSaved, onSignIn }: { client: OauthClient; notice?: string; onSaved: (c: OauthClient) => void; onSignIn: () => void }) {
  const name = NAME[client.provider];
  const [id, setId] = useState(client.client_id ?? "");
  const [secret, setSecret] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const steps = STEPS[client.provider];

  async function copy() {
    try { await navigator.clipboard.writeText(client.redirect_url); setCopied(true); } catch { setError("Copy did not work. Select the address and copy it by hand."); }
  }
  async function save(e: React.FormEvent) {
    e.preventDefault();
    setError(null);
    if (!id.trim()) return setError(`Add the ${name} client ID.`);
    if (!client.secret_set && !secret) return setError(`Add the ${name} client secret.`);
    setBusy(true);
    try {
      const next = await putOauthClient(client.provider, { client_id: id.trim(), ...(secret ? { client_secret: secret } : {}) });
      setSecret("");
      onSaved(next);
    } catch (err) { setError(words(err)); } finally { setBusy(false); }
  }

  return <div>
    {notice && <p className={s.note} role="alert">{notice}</p>}
    <p className={s.sm}>Register OmniKrux once in your own {name} account. It is free and takes about 5 minutes. After that, Sign in with {name} works for every account.</p>
    <div className={s.split}>
      <ol className={s.steps} aria-label={`${name} setup steps`}>
        {steps.map((step, i) => <li key={step.title}>
          <h3>{step.title}</h3>
          <p>{step.text}</p>
          {step.link && <a className={s.btn} href={step.link[1]} target="_blank" rel="noreferrer">{step.link[0]}</a>}
          {(client.provider === "microsoft" ? i === 1 : i === 2) && <div className={s.copy}>
            <input readOnly value={client.redirect_url} aria-label="Redirect URL" onFocus={e => e.currentTarget.select()} />
            <button type="button" className={s.btn} onClick={() => void copy()}>{copied ? "Copied" : "Copy"}</button>
          </div>}
        </li>)}
      </ol>
      <form className={s.side} onSubmit={save} aria-label="Your values">
        <h3>Your values</h3>
        <ul className={s.check} aria-label="Values status">
          <li>Client ID <span className={`${s.chip} ${client.client_id ? s.ok : s.warn}`}>{client.client_id ? "Set" : "Not set"}</span></li>
          <li>Client secret <span className={`${s.chip} ${client.secret_set ? s.ok : s.warn}`}>{client.secret_set ? "Set" : "Not set"}</span></li>
        </ul>
        <label className={s.field}>Client ID
          <input className={s.mono} value={id} onChange={e => setId(e.target.value)} autoComplete="off" spellCheck={false} />
        </label>
        <label className={s.field}>Client secret
          <input type="password" value={secret} onChange={e => setSecret(e.target.value)} autoComplete="new-password" placeholder={client.secret_set ? "Set. Paste a new value to replace it" : "Paste the value"} />
          <small>After saving it shows only as Set.</small>
        </label>
        {error && <p className={s.err} role="alert">{error}</p>}
        <button type="submit" className={s.primary} disabled={busy}>{busy ? "Saving…" : "Save sign-in setup"}</button>
        <button type="button" className={s.btn} disabled={!isSet(client)} onClick={onSignIn}>Sign in with {name}</button>
      </form>
    </div>
  </div>;
}
