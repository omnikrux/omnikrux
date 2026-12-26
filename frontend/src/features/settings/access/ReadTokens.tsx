import { useContext, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { deleteEmpty, failure, getJson, postJson } from "../../../api/http";
import { SignedInGrants } from "../../../api/session";
import { canDoSomewhere } from "../../../api/useCan";
import h from "../HubSettings.module.css";
import a from "./Access.module.css";
import { SettingsCard, SettingsRow, SettingsSection, pageStyles as ps } from "../page";
import { clock } from "../ChannelsSection";
import { CopyButton } from "../../inspector/CopyButton";
import { Drawer } from "../Drawer";
import { useConfirm } from "../../shell/ReviewSheet";
import { useCompliance } from "./data";
import { APPS } from "./model";

/** The apps a read token can read (the hub's READ_APPS), each with one address that stays. */
const READ: [string, string][] = [["kubernetes", "/api/clusters"], ["monitoring", "/api/monitoring/alerts/overview"],
  ["infra", "/api/infra/costs"], ["compliance", "/api/compliance/process"], ["secops", "/api/secops/findings"]];
const DOCS = "https://omnikrux.com/docs/user/api";
const KEY = ["account", "read-tokens"];

type Mine = { id: string; name: string; expires_at: string; revoked_at: string | null; last_used_at: string | null; read_only?: boolean; grants: { app: string }[] };

const day = (iso: string) => new Date(iso).toLocaleDateString(undefined, { day: "numeric", month: "short", year: "numeric" });
const appsOf = (t: Mine) => [...new Set(t.grants.map(g => APPS[g.app] ?? g.app))].join(", ");

/** A person's own tokens that only read (X230): for a script or a spreadsheet that reads OmniKrux as them. */
export function ReadTokens() {
  const grants = useContext(SignedInGrants);
  const offered = READ.filter(([app]) => canDoSomewhere(grants, app, "viewer"));
  const qc = useQueryClient(), [ask, sheet] = useConfirm();
  const list = useQuery({ queryKey: KEY, queryFn: ({ signal }) => getJson<Mine[]>("/api/hub/my-tokens", signal), retry: false, enabled: offered.length > 0 });
  const [creating, setCreating] = useState(false), [problem, setProblem] = useState<string | null>(null);
  const mine = (list.data ?? []).filter(t => t.read_only && !t.revoked_at && new Date(t.expires_at).getTime() > Date.now());
  if (offered.length === 0) return null; // nothing this person can read, so nothing a token could

  async function revoke(t: Mine) {
    if (!await ask({ title: `Revoke ${t.name}?`, text: "Whatever reads with it stops at once.", confirmLabel: "Revoke", danger: true })) return;
    setProblem(null);
    try { await deleteEmpty(`/api/hub/my-tokens/${encodeURIComponent(t.id)}`); } catch (e) { setProblem(failure(e)); }
    await qc.invalidateQueries({ queryKey: KEY });
  }

  return <SettingsSection title="Read tokens" hint="For a script or a spreadsheet that reads OmniKrux as you. It can only read, only the apps you pick, and never more than you can see now.">
    <SettingsCard padded={false}>
      {list.isError ? <p role="alert" className={`${h.err} ${ps.pad}`}>Your read tokens could not be read. {failure(list.error)}</p>
        : !list.data ? <p role="status" className={`${h.sm} ${ps.pad}`}>Reading your read tokens…</p>
        : mine.map(t => <SettingsRow key={t.id} title={t.name} hint={`Reads ${appsOf(t)}. Expires ${day(t.expires_at)}. ${t.last_used_at ? `Last used ${clock(t.last_used_at)}.` : "Never used."}`}>
          <button type="button" onClick={() => void revoke(t)}>Revoke</button></SettingsRow>)}
      <SettingsRow title={mine.length ? "Another read token" : "No read tokens yet"} hint={<>The addresses a token can read and keep are listed in the <a href={DOCS} target="_blank" rel="noreferrer noopener">API guide</a>.</>}>
        <button type="button" onClick={() => setCreating(true)}>Create read token</button></SettingsRow>
    </SettingsCard>
    {problem && <p role="alert" className={h.err}>{problem}</p>}
    {creating && <CreateReadToken offered={offered} onClose={() => setCreating(false)} />}
    {sheet}
  </SettingsSection>;
}

function CreateReadToken({ offered, onClose }: { offered: [string, string][]; onClose(): void }) {
  const qc = useQueryClient(), strict = useCompliance().data?.on; // compliance mode allows 90 days at most
  const [name, setName] = useState(""), [days, setDays] = useState(90), [apps, setApps] = useState<string[]>([]);
  const [busy, setBusy] = useState(false), [problem, setProblem] = useState<string | null>(null);
  const [token, setToken] = useState<string | null>(null);

  async function create() {
    setBusy(true); setProblem(null);
    try {
      // The secret lives only in this drawer's state: it is not cached and cannot be read again.
      setToken((await postJson<{ token: string }>("/api/hub/my-tokens", { name: name.trim(), expires_in_days: days, apps })).token);
      await qc.invalidateQueries({ queryKey: KEY });
    } catch (e) { setProblem(failure(e)); }
    setBusy(false);
  }

  if (token) {
    const example = offered.find(([app]) => apps.includes(app))?.[1] ?? "/api/hub/me";
    // The example never holds the secret: it reads it from a variable the person sets.
    const curl = `curl -H "Authorization: Bearer $OMNIKRUX_TOKEN" ${location.origin}${example}`;
    return <Drawer key="shown" keep title="Copy the token now" hint="It is shown this once. If you lose it, revoke it and create another." onClose={onClose}>
      <div className={a.form}>
        <div className={h.copy}><input readOnly aria-label="Token" value={token} onFocus={e => e.target.select()} /><CopyButton className={h.btn} text={token} /></div>
        <p className={h.sm}>Put it in the variable <span className={h.mono}>OMNIKRUX_TOKEN</span>, then try it:</p>
        <div className={h.copy}><textarea readOnly rows={6} aria-label="Example command" value={curl} onFocus={e => e.target.select()} /><CopyButton className={h.btn} text={curl} label="Copy command" /></div>
        <div className={h.foot}><span /><button type="button" className={h.primary} onClick={onClose}>Done</button></div>
      </div>
    </Drawer>;
  }

  return <Drawer title="Create read token" hint="It can only read, only these apps, and never more than you can see." onClose={onClose}>
    <form className={a.form} onSubmit={e => { e.preventDefault(); void create(); }}>
      <label className={h.field}>Name<input required maxLength={80} value={name} onChange={e => setName(e.target.value)} placeholder="weekly report" /></label>
      <fieldset className={a.roles}><legend>Apps it reads</legend>
        {offered.map(([app]) => <label key={app} className={a.role}>
          <input type="checkbox" checked={apps.includes(app)} onChange={e => setApps(e.target.checked ? [...apps, app] : apps.filter(x => x !== app))} />
          <span><b>{APPS[app]}</b></span></label>)}
      </fieldset>
      <label className={h.field}>Expires after<select value={days} onChange={e => setDays(Number(e.target.value))}>{(strict ? [30, 90] : [30, 90, 180, 366]).map(d => <option key={d} value={d}>{d} days</option>)}</select></label>
      {apps.length === 0 && <p role="status" className={h.sm}>Pick at least one app.</p>}
      {problem && <p role="alert" className={h.err}>{problem}</p>}
      <div className={`${h.foot} ${a.stick}`}><span /><button type="button" className={h.btn} onClick={onClose}>Cancel</button>
        <button type="submit" className={h.primary} disabled={busy || !name.trim() || apps.length === 0}>{busy ? "Creating…" : "Create read token"}</button></div>
    </form>
  </Drawer>;
}
