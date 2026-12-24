import { useRef, useState } from "react";
import { HowToGet } from "../page/HowToGet";
import { SSO } from "../howto";
import { failure, getJson, putJson } from "../../../api/http";
import { ChangedNotice, isChanged } from "../../../api/Changed";
import h from "../HubSettings.module.css";
import a from "./Access.module.css";
import { SettingsCard, SettingsRow } from "../page";
import { clock } from "../ChannelsSection";
import { CopyButton } from "../../inspector/CopyButton";
import { Drawer } from "../Drawer";
import { useConfirm } from "../../shell/ReviewSheet";
import { usePeople, useReload, useSso, type Sso } from "./data";
import { Stale } from "./Stale";

const PROVIDERS = [["entra", "Microsoft Entra ID"], ["google", "Google Workspace"], ["okta", "Okta"], ["keycloak", "Keycloak"], ["authentik", "Authentik"], ["oidc", "Other OIDC"]] as const;
const TEST_URL = "/api/hub/signin/sso?test=true";

export function SsoCard({ admin }: { admin: boolean }) {
  const sso = useSso();
  const people = usePeople();
  const [open, setOpen] = useState(false);
  if (sso.isLoadingError) return <p role="alert" className={h.err}>Single sign-on could not be read. {failure(sso.error)}</p>;
  if (!sso.data) return null;
  const { configured, settings, provider, label } = sso.data;
  const users = people.data?.users ?? [];
  const members = users.filter(u => u.kind === "sso");
  const latest = members.filter(u => u.last_seen_at).sort((x, y) => y.last_seen_at!.localeCompare(x.last_seen_at!))[0];
  const breakGlass = users.find(u => u.kind === "break_glass");
  const name = (provider === "oidc" ? label : PROVIDERS.find(p => p[0] === provider)?.[1]) || "Single sign-on";
  return <>
    <Stale q={sso} />
    <SettingsCard padded={false}>
      <SettingsRow title={configured ? name : "Single sign-on is off"} hint={configured ? settings?.issuer ?? "" : "Only the local account can sign in."}>
        {configured && <span className={`${h.chip} ${h.ok}`}>Connected</span>}
        {admin && configured && <a className={h.btn} href={TEST_URL} target="_blank" rel="noopener">Test connection</a>}
        {admin && <button type="button" onClick={() => setOpen(true)}>{configured ? "Edit" : "Set up single sign-on"}</button>}
      </SettingsRow>
      {configured && <SettingsRow title="Last sign-in">{latest ? `${clock(latest.last_seen_at!)}, ${latest.name}` : "None yet"}</SettingsRow>}
      {configured && <SettingsRow title="Groups seen">{new Set(members.flatMap(u => u.groups)).size}</SettingsRow>}
      {breakGlass && <SettingsRow title="Local administrator" hint="Signs in without single sign-on, for when the provider is down.">{breakGlass.username ?? breakGlass.name}, {breakGlass.totp ? "authenticator on" : "password only"}</SettingsRow>}
    </SettingsCard>
    {open && <SsoForm sso={sso.data} onClose={() => setOpen(false)} />}
  </>;
}

type Fields = { provider: string; issuer: string; client_id: string; allowed_domain: string; label: string };
const fieldsOf = (s: Sso["settings"]): Fields => ({ provider: s?.provider ?? "entra", issuer: s?.issuer ?? "", client_id: s?.client_id ?? "", allowed_domain: s?.allowed_domain ?? "", label: s?.label ?? "" });

function SsoForm({ sso, onClose }: { sso: Sso; onClose(): void }) {
  const reload = useReload();
  // what the form was opened with: the stamp and the values it is compared to. A background refresh of `sso` never moves them.
  const [opened, setOpened] = useState(() => ({ saved: !!sso.settings, version: sso.version ?? null, f: fieldsOf(sso.settings) }));
  const start = opened.f;
  const saved = opened.saved;
  const [provider, setProvider] = useState(start.provider);
  const [issuer, setIssuer] = useState(start.issuer);
  const [clientId, setClientId] = useState(start.client_id);
  const [secret, setSecret] = useState("");
  const [domain, setDomain] = useState(start.allowed_domain);
  const [label, setLabel] = useState(start.label);
  const [busy, setBusy] = useState(false);
  const [done, setDone] = useState(false);
  const [problem, setProblem] = useState<unknown>(null);

  async function put(body: object | null, after: (saved: Sso) => void) {
    setBusy(true);
    setProblem(null);
    setDone(false);
    try {
      const now = await putJson<Sso>("/api/hub/sso", body);
      await reload();
      after(now);
    } catch (e) { setProblem(e); }
    setBusy(false);
  }
  // Only what changed goes out (a new setup sends everything), with the stamp the form was opened with.
  // `o` says whether a setup exists now and its stamp; `was` is always what this form was opened with.
  function bodyFor(o: { saved: boolean; version: string | null }) {
    const was = opened.f, body: Record<string, unknown> = { version: o.version };
    const send = (k: keyof Fields, v: string) => { if (!o.saved || v !== was[k]) body[k] = v; };
    send("provider", provider); send("issuer", issuer.trim()); send("client_id", clientId.trim());
    if (secret) body.client_secret = secret;
    if (provider === "google") send("allowed_domain", domain.trim());
    else if (was.allowed_domain && provider !== was.provider) body.allowed_domain = "";
    if (provider === "oidc") send("label", label.trim());
    else if (was.label && provider !== was.provider) body.label = "";
    return body;
  }
  // the form now stands on what this save answered: its stamp and values, so a second save sends only the next change
  const after = (n: Sso) => { setSecret(""); setDone(true); setOpened({ saved: !!n.settings, version: n.version ?? null, f: fieldsOf(n.settings) }); };
  const save = () => put(bodyFor(opened), after);
  const firstField = useRef<HTMLSelectElement>(null);
  async function fresh() {
    try { return await getJson<Sso>("/api/hub/sso"); }
    catch (e) { setProblem(new Error(`The saved settings could not be read, nothing was changed. ${failure(e)}`)); return null; }
  }
  async function loadSaved() {
    const now = await fresh();
    if (!now) return;
    const f = fieldsOf(now.settings);
    setOpened({ saved: !!now.settings, version: now.version ?? null, f });
    setProvider(f.provider); setIssuer(f.issuer); setClientId(f.client_id); setDomain(f.allowed_domain); setLabel(f.label); setSecret("");
    setProblem(null); setDone(false);
    void reload();
    firstField.current?.focus();
  }
  async function keepMine() {
    const now = await fresh();
    if (!now) return;
    const o = { saved: !!now.settings, version: now.version ?? null };
    // when the other person turned sign-on off, mine goes as a new setup (every field sent) and needs a secret
    if (!o.saved && !secret) { setProblem(new Error("Sign-on was turned off meanwhile. Give the client secret to set it up again.")); return; }
    void put(bodyFor(o), after);
  }

  const [ask, sheet] = useConfirm();
  return <><Drawer title="Single sign-on" hint="Register OmniKrux as a web application at your provider, then copy its details here." onClose={onClose}>
    <form className={a.form} onChange={() => setDone(false)} onSubmit={e => { e.preventDefault(); void save(); }}>
      <HowToGet id="sso" steps={SSO} docs="https://omnikrux.com/docs/user/sign-in#single-sign-on" />
      <label className={h.field}>Callback URL to register at the provider
        <span className={h.copy}><input readOnly value={sso.redirect_uri} /><CopyButton className={h.btn} text={sso.redirect_uri} /></span>
      </label>
      <label className={h.field}>Provider<select ref={firstField} value={provider} onChange={e => setProvider(e.target.value)}>{PROVIDERS.map(([id, words]) => <option key={id} value={id}>{words}</option>)}</select></label>
      <label className={h.field}>Issuer<input className={h.mono} type="url" required placeholder="https://" value={issuer} onChange={e => setIssuer(e.target.value)} /></label>
      <label className={h.field}>Client ID<input className={h.mono} required value={clientId} onChange={e => setClientId(e.target.value)} autoComplete="off" /></label>
      <label className={h.field}>Client secret<input type="password" required={!saved} value={secret} onChange={e => setSecret(e.target.value)} autoComplete="new-password" />
        {saved && <small>A secret is saved and is never shown. Leave empty to keep it.</small>}</label>
      {provider === "google" && <label className={h.field}>Allowed domain<input value={domain} onChange={e => setDomain(e.target.value)} placeholder="example.com" /><small>Only accounts of this domain may sign in.</small></label>}
      {provider === "oidc" && <label className={h.field}>Name on the sign-in button<input value={label} onChange={e => setLabel(e.target.value)} /></label>}
      {!!problem && !isChanged(problem) && <p role="alert" className={h.err}>{failure(problem)}</p>}
      <ChangedNotice error={problem} busy={busy} onLoad={() => void loadSaved()} onKeep={() => void keepMine()} />
      {done && <p role="status" className={`${h.sm} okx-saved`}>Saved. Test sign-in opens in a new tab and leaves you signed in as you are now.</p>}
      <div className={`${h.foot} ${a.stick}`}>
        {saved ? <button type="button" className={`${h.btn} ${a.danger}`} disabled={busy} onClick={() => { void ask({ title: "Turn single sign-on off?", text: "Only the local account will be able to sign in.", confirmLabel: "Turn off", danger: true }).then(yes => { if (yes) void put(null, () => onClose()); }); }}>Turn off</button> : <span />}
        {saved && <a className={h.btn} href={TEST_URL} target="_blank" rel="noopener" title="Tests the saved settings">Test sign-in</a>}
        <button type="submit" className={h.primary} disabled={busy}>{busy ? "Saving…" : "Save"}</button>
      </div>
    </form>
  </Drawer>{sheet}</>;
}
