import { useState, type ReactNode } from "react";
import { HowToGet } from "../page/HowToGet";
import { DIRECTORY } from "../howto";
import { failure, postJson, putJson } from "../../../api/http";
import h from "../HubSettings.module.css";
import a from "./Access.module.css";
import { SettingsCard, SettingsRow, SettingsSection } from "../page";
import { clock } from "../ChannelsSection";
import { Drawer } from "../Drawer";
import { useConfirm } from "../../shell/ReviewSheet";
import { useDirectory, useReload, type Directory } from "./data";
import { Stale } from "./Stale";

const URL = "/api/hub/sso/directory";
const OLD_MS = 2 * 24 * 3600 * 1000; // a read older than two days is shown as old, never as current

/** What each provider needs, in its own words. Read only: OmniKrux never writes to the directory. */
const NEEDS: Record<string, { name: string; how: string; secret?: string; clientId?: boolean }> = {
  entra: { name: "Microsoft Entra ID", clientId: true, secret: "Client secret",
    how: "In the app registration, add the Microsoft Graph application permissions User.Read.All and GroupMember.Read.All and grant admin consent. The sign-in app registration can be reused: leave both fields empty." },
  keycloak: { name: "Keycloak", clientId: true, secret: "Client secret",
    how: "Use a confidential client with service accounts on, and give its service account the realm-management roles view-users and query-groups. The sign-in client can be reused: leave both fields empty." },
  google: { name: "Google Workspace", secret: "Service account key",
    how: "Make a service account, give it domain-wide delegation for the scopes admin.directory.user.readonly and admin.directory.group.readonly, and name an admin it reads as." },
  okta: { name: "Okta", secret: "API token", how: "Make an API token while signed in as a read-only admin." },
  authentik: { name: "Authentik", secret: "API token", how: "Make an API token for a user who may view users and groups." },
};

export function DirectoryCard({ admin }: { admin: boolean }) {
  const dir = useDirectory();
  const reload = useReload();
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const wrap = (x: ReactNode) => <SettingsSection title="Directory" hint="Who OmniKrux counts as your people, read from your sign-in provider. Read only.">{x}</SettingsSection>;
  if (dir.isLoadingError) return wrap(<p role="alert" className={h.err}>The directory settings could not be read. {failure(dir.error)}</p>);
  const d = dir.data;
  if (!d?.provider) return null; // no single sign-on: nothing to read
  if (!d.supported) return wrap(<p className={h.sm}>This sign-in provider has no directory OmniKrux reads, so the Compliance app counts the people who have signed in.</p>);
  const needs = NEEDS[d.provider];
  const old = d.read_at !== null && Date.now() - Date.parse(d.read_at) > OLD_MS;
  const failed = d.error !== null;
  const group = d.groups.find(g => g.id === d.settings?.group)?.name ?? d.settings?.group;
  const [chip, tone] = d.reading ? ["Reading", ""] : !d.settings ? ["Not set up", ""] : failed ? ["Last read failed", h.warn] : !d.read_at ? ["Not read yet", ""] : old ? ["Read is old", h.warn] : ["Read", h.ok];

  async function readNow() {
    setBusy(true);
    setProblem(null);
    try { await postJson(`${URL}/read`); await reload(); } catch (e) { setProblem(failure(e)); }
    setBusy(false);
  }

  return wrap(<>
    <Stale q={dir} />
    <SettingsCard padded={false}>
      <SettingsRow title={needs.name} hint={d.read_at ? `Read ${clock(d.read_at)}` : `Reads its people and groups, never changes them.`}>
        <span className={`${h.chip} ${tone}`}>{chip}</span>
        {admin && d.settings && <button type="button" disabled={busy || d.reading} onClick={() => void readNow()}>{busy || d.reading ? "Reading…" : "Read now"}</button>}
        {admin && d.settings && <button type="button" onClick={() => setOpen(true)}>Edit</button>}
        {admin && !d.settings && <button type="button" onClick={() => setOpen(true)}>Set up directory read</button>}
      </SettingsRow>
      {d.read_at && <SettingsRow title="People">{d.people}</SettingsRow>}
      {d.read_at && <SettingsRow title="Who counts">{d.counted}{group ? ` in ${group}` : " active"}</SettingsRow>}
      {d.read_at && <SettingsRow title="Signed in">{d.signed_in} of {d.counted}</SettingsRow>}
      {failed && <SettingsRow title={<span role="alert" className={h.err}>The read at {clock(d.failed_at!)} failed: {d.error} {d.read_at ? `The list read ${clock(d.read_at)} is kept.` : "Until a read works, the Compliance app counts the people who have signed in."}</span>} />}
      {!failed && old && <SettingsRow title={<span role="status" className={h.sm}>The last read is more than two days old. The Compliance app says so where it counts these people.</span>} />}
      {problem && <SettingsRow title={<span role="alert" className={h.err}>{problem}</span>} />}
    </SettingsCard>
    {open && <DirectoryForm dir={d} onClose={() => setOpen(false)} />}
  </>);
}

function DirectoryForm({ dir, onClose }: { dir: Directory; onClose(): void }) {
  const reload = useReload();
  const needs = NEEDS[dir.provider!];
  const [openedFor] = useState(dir.provider);
  const [saved] = useState(dir.settings); // what the form was opened with; a background refresh never moves it
  const [clientId, setClientId] = useState(saved?.client_id ?? "");
  const [adminEmail, setAdminEmail] = useState(saved?.admin_email ?? "");
  const [group, setGroup] = useState(saved?.group ?? "");
  const [secret, setSecret] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const reuses = dir.reuses_sign_in;

  async function put(body: object | null) {
    setBusy(true);
    setProblem(null);
    try { await putJson(URL, body); await reload(); onClose(); } catch (e) { setProblem(failure(e)); }
    setBusy(false);
  }
  // Only what was changed goes out, so a colleague's change to another field is kept; "" clears a field.
  const save = () => {
    const body: Record<string, string> = { provider: openedFor! };
    if (clientId.trim() !== (saved?.client_id ?? "")) body.client_id = clientId.trim();
    if (adminEmail.trim() !== (saved?.admin_email ?? "")) body.admin_email = adminEmail.trim();
    if (group !== (saved?.group ?? "")) body.group = group;
    if (secret) body.secret = secret;
    return put(body);
  };

  const [ask, sheet] = useConfirm();
  return <><Drawer title={`Directory: ${needs.name}`} hint="OmniKrux only reads: it never invites, disables or changes anyone." onClose={onClose}>
    <form className={a.form} onSubmit={e => { e.preventDefault(); void save(); }}>
      <HowToGet id={`directory-${dir.provider}`} steps={DIRECTORY(needs.how, needs.name)} />
      {needs.clientId && <label className={h.field}>Client ID<input className={h.mono} value={clientId} onChange={e => setClientId(e.target.value)} autoComplete="off" placeholder={reuses ? "The sign-in client" : ""} /></label>}
      {dir.provider === "google" && <label className={h.field}>Admin to read as<input type="email" required value={adminEmail} onChange={e => setAdminEmail(e.target.value)} placeholder="admin@example.com" /></label>}
      {dir.provider === "google"
        ? <label className={h.field}>{needs.secret}<input type="file" accept="application/json,.json" required={!saved?.secret_saved} onChange={e => { const f = e.target.files?.[0]; if (f) void f.text().then(setSecret); }} />
            <small>{saved?.secret_saved ? "A key is saved and is never shown. Choose a file only to replace it." : "The JSON key file Google gives for the service account."}</small></label>
        : <label className={h.field}>{needs.secret}<input type="password" required={!reuses && !saved?.secret_saved} value={secret} onChange={e => setSecret(e.target.value)} autoComplete="new-password" placeholder={reuses ? "The sign-in secret" : ""} />
            {saved?.secret_saved && <small>A secret is saved and is never shown. Leave empty to keep it.</small>}</label>}
      <label className={h.field}>Who counts in the Compliance app
        <select value={group} onChange={e => setGroup(e.target.value)} disabled={!dir.groups.length}>
          <option value="">Everyone active in the directory</option>
          {dir.groups.map(g => <option key={g.id} value={g.id}>Only members of {g.name}</option>)}
        </select>
        <small>{dir.groups.length ? "Disabled people drop out at the next read. Guests and service accounts never count." : "Groups to pick from appear after the first read."}</small></label>
      {problem && <p role="alert" className={h.err}>{problem}</p>}
      <div className={`${h.foot} ${a.stick}`}>
        {saved ? <button type="button" className={`${h.btn} ${a.danger}`} disabled={busy} onClick={() => { void ask({ title: "Stop reading the directory?", text: "The list read so far is forgotten, and the Compliance app counts the people who have signed in.", confirmLabel: "Stop reading", danger: true }).then(yes => { if (yes) void put(null); }); }}>Stop reading</button> : <span />}
        <button type="submit" className={h.primary} disabled={busy}>{busy ? "Saving…" : "Save"}</button>
      </div>
    </form>
  </Drawer>{sheet}</>;
}
