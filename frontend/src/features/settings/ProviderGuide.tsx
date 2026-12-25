import { useState } from "react";
import { putOauthClient, words, type OauthClient } from "./api/hubAccounts";
import s from "./HubSettings.module.css";
import { Swap } from "../../design/Swap";

const NAME = { microsoft: "Microsoft", google: "Google" } as const;
type Step = { title: string; text: string; link?: [string, string]; redirect?: boolean };
const MICROSOFT_STEPS: Step[] = [
  { title: "Create the app registration", text: "In the Entra admin center open App registrations, then New registration. Name it OmniKrux and allow work, school and personal accounts.", link: ["Open Entra admin center", "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade"] },
  { title: "Add the redirect URL", text: "Choose platform Web and paste this exact address.", redirect: true },
  { title: "Allow mail and calendar", text: "Under API permissions add Microsoft Graph delegated permissions: Mail.ReadWrite, Mail.Send, Calendars.ReadWrite, offline_access." },
  { title: "Create a client secret", text: "Under Certificates and secrets choose New client secret. Copy the value right away, Microsoft shows it once." },
  { title: "Paste the two values", text: "The client ID is on the Overview page. Paste both in Your values." },
];

/** Who will sign in decides the Google audience, and with it every later promise (warning screen, 7 days, user cap). */
type Audience = "me" | "workspace" | "several";
const WHO: Record<Audience, string> = {
  me: "Only me, with one Google account",
  workspace: "A Google Workspace organization",
  several: "Several Google accounts (family, a second Gmail)",
};
const AUDIENCE_STEP: Record<Audience, Step> = {
  me: { title: "Choose Personal", text: "Under Audience choose Personal. There is no warning screen, no user limit, and the sign-in does not expire after 7 days. Only the Google account that creates this project can sign in, and Google makes this choice permanent for the project. If Google does not offer Personal for your account, start over with Several Google accounts." },
  workspace: { title: "Choose Internal", text: "Under Audience choose Internal. Only people in your Google Workspace organization can sign in, with no warning screen and no 7-day sign-out." },
  several: { title: "Choose External and publish it", text: "Under Audience choose External, then press Publish app so the status is In production. Never leave it in Testing: Google signs everyone out every 7 days. Signing in then shows Google's \"Google hasn't verified this app\" screen: press Advanced, then Go to OmniKrux (unsafe). Google allows 100 accounts for the life of the project." },
};
const googleSteps = (who: Audience): Step[] => [
  { title: "Create a project", text: "In Google Cloud Console create a project, then open Google Auth Platform and choose Get started.", link: ["Open Google Cloud Console", "https://console.cloud.google.com/auth/overview"] },
  { title: "Turn on the APIs", text: "Under APIs and services, Library, enable the Gmail API and the Google Calendar API." },
  AUDIENCE_STEP[who],
  { title: "Allow mail and calendar", text: "Under Data Access add the Gmail and Google Calendar scopes." },
  { title: "Create the OAuth client", text: "Under Clients choose Create client, type Web application. Add this redirect URL.", redirect: true },
  { title: "Paste the two values", text: "Copy the client ID and client secret Google shows, and paste them in Your values." },
];

export const isSet = (c: OauthClient) => !!c.client_id && c.secret_set;

/** The numbered setup steps, the redirect URL with a copy button, and the sticky "Your values" panel. */
export function ProviderGuide({ client, notice, onSaved, onSignIn, onAppPassword }: { client: OauthClient; notice?: string; onSaved: (c: OauthClient) => void; onSignIn: () => void; onAppPassword: () => void }) {
  const name = NAME[client.provider];
  const [id, setId] = useState(client.client_id ?? "");
  const [secret, setSecret] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [copied, setCopied] = useState(false);
  const [busy, setBusy] = useState(false);
  const [who, setWho] = useState<Audience>("me");
  const steps = client.provider === "google" ? googleSteps(who) : MICROSOFT_STEPS;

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
    {/* The first thing read by someone who only wants their mail: whose job the steps below are, and the other way in. */}
    {!isSet(client) && <div className={s.status}>
      {client.provider === "google" ? <>
        <p>Sign in with Google is set up once by whoever runs OmniKrux. To connect just your own mailbox, use an app password.</p>
        <button type="button" className={s.primary} onClick={onAppPassword}>Use an app password</button>
      </> : <p>Sign in with Microsoft is set up once by whoever runs OmniKrux. To connect your mailbox, ask them: Microsoft does not take app passwords for mail.</p>}
    </div>}
    {notice && <p className={s.note} role="alert">{notice}</p>}
    <p className={s.sm}>Register OmniKrux once in your own {name} account. It is free and takes about 5 minutes. After that, Sign in with {name} works for every account.</p>
    {client.provider === "google" && <fieldset className={s.radios}>
      <legend><b>Who will sign in?</b></legend>
      {(Object.keys(WHO) as Audience[]).map(a => <label key={a}><input type="radio" name="who" checked={who === a} onChange={() => setWho(a)} />{WHO[a]}</label>)}
    </fieldset>}
    <div className={s.split}>
      <ol className={s.steps} aria-label={`${name} setup steps`}>
        {steps.map(step => <li key={step.title}>
          <h3>{step.title}</h3>
          <p>{step.text}</p>
          {step.link && <a className={s.btn} href={step.link[1]} target="_blank" rel="noreferrer">{step.link[0]}</a>}
          {step.redirect && <div className={s.copy}>
            <input readOnly value={client.redirect_url} aria-label="Redirect URL" onFocus={e => e.currentTarget.select()} />
            <button type="button" className={s.btn} onClick={() => void copy()}><Swap face={copied ? "on" : "off"} faces={{ off: "Copy", on: "Copied" }} /></button>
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
