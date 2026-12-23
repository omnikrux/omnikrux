import { useState, type ReactNode } from "react";
import { useWatch } from "../../../api/useWatch";
import h from "../HubSettings.module.css";
import a from "./Access.module.css";
import type { useScopes } from "./data";
import { ALL_APPS, ALL_BUT_ASSISTANT, APPS, ROLES, roleName, scopeWords, specs, type Choice, type Held } from "./model";

type Scopes = ReturnType<typeof useScopes>;

export function GrantChip({ role, words, onClick }: { role: Held["role"]; words: string; onClick?: () => void }) {
  const body = <><span className={a.dot} data-role={role} /><span>{roleName(role)}</span><em>{words}</em></>;
  return onClick ? <button type="button" className={a.grant} onClick={onClick}>{body}</button> : <span className={a.grant}>{body}</span>;
}

export function Chips({ grants, names }: { grants: Held[]; names: Scopes["names"] }) {
  return <span className={a.grants}>{grants.map((g, i) => <GrantChip key={i} role={g.role} words={scopeWords(g.app, g.scope, names)} />)}</span>;
}

function Pill({ on, onClick, children }: { on: boolean; onClick(): void; children: ReactNode }) {
  return <button type="button" className={a.pill} aria-pressed={on} onClick={onClick}>{children}</button>;
}

const toggle = (list: string[], v: string) => list.includes(v) ? list.filter(x => x !== v) : [...list, v];

/** The cluster's own namespaces; a name can be typed when the cluster cannot be read just now. */
function Namespaces({ cluster, picked, onPick }: { cluster: string; picked: string[]; onPick(next: string[]): void }) {
  const watch = useWatch("namespaces");
  const [typed, setTyped] = useState("");
  const found = [...(watch.rows[cluster]?.values() ?? [])].map(r => r.name);
  const names = [...new Set([...found, ...picked])].sort();
  const add = () => { const name = typed.trim(); if (name && !picked.includes(name)) onPick([...picked, name]); setTyped(""); };
  return <>
    <div className={a.pills}>{names.map(n => <Pill key={n} on={picked.includes(n)} onClick={() => onPick(toggle(picked, n))}>{n}</Pill>)}</div>
    {found.length === 0 && <div className={h.inline}><label className={h.field}>Namespace name
      <input value={typed} onChange={e => setTyped(e.target.value)} onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); add(); } }} />
    </label><button type="button" className={h.btn} onClick={add} disabled={!typed.trim()}>Add namespace</button></div>}
    {picked.length === 0 && <p className={h.sm}>Pick at least one namespace.</p>}
  </>;
}

/** Role, app and scope. `label` tells two pickers in one form apart. */
export function GrantPicker({ value, onChange, scopes, label = "" }: { value: Choice; onChange(next: Choice): void; scopes: Scopes; label?: string }) {
  const { role, app, clusters, onlySome, namespaces, environments } = value;
  const set = (patch: Partial<Choice>) => onChange({ ...value, ...patch });
  // An existing grant may name an app, a cluster or an environment that is gone: it stays visible and removable.
  const apps = [...new Set(["omnikrux", ...scopes.apps.filter(id => id in APPS), ...(app.startsWith("*") ? [] : [app])])];
  const clusterIds = [...new Set([...scopes.clusters.map(c => c.id), ...clusters])];
  const environmentIds = [...new Set([...scopes.environments.map(e => e.id), ...environments])];
  return <>
    <fieldset className={a.roles}><legend>Role{label}</legend>{ROLES.map(r => <label key={r.id} className={a.role}>
      <input type="radio" name={`role${label}`} checked={role === r.id} onChange={() => set(r.id === "member" ? { role: r.id, app: "compliance", clusters: [], namespaces: [], environments: [], onlySome: false } : { role: r.id })} />
      <span><b>{r.name}</b><small>{r.words}</small></span>
    </label>)}</fieldset>
    <div className={a.group} role="group" aria-label={`App${label}`}><b>App</b><div className={a.pills}>
      {role !== "member" && <Pill on={app === ALL_APPS} onClick={() => set({ app: ALL_APPS })}>All apps</Pill>}
      {app === ALL_BUT_ASSISTANT && <Pill on onClick={() => undefined}>All apps except the OmniKrux assistant</Pill>}
      {apps.filter(id => role !== "member" || id === "compliance").map(id => <Pill key={id} on={app === id} onClick={() => set({ app: id })}>{APPS[id] ?? id}</Pill>)}
    </div></div>
    {app === "kubernetes" && <div className={a.group} role="group" aria-label={`Clusters${label}`}><b>Clusters</b><div className={a.pills}>
      <Pill on={clusters.length === 0} onClick={() => set({ clusters: [], namespaces: [], onlySome: false })}>All clusters</Pill>
      {clusterIds.map(id => <Pill key={id} on={clusters.includes(id)} onClick={() => set({ clusters: toggle(clusters, id), namespaces: [], onlySome: false })}>{scopes.names.cluster(id)}</Pill>)}
    </div></div>}
    {app === "kubernetes" && clusters.length === 1 && <div className={a.group} role="group" aria-label={`Namespaces${label}`}><b>Namespaces in {scopes.names.cluster(clusters[0])}</b><div className={a.pills}>
      <Pill on={!onlySome} onClick={() => set({ onlySome: false, namespaces: [] })}>All namespaces</Pill>
      <Pill on={onlySome} onClick={() => set({ onlySome: true })}>Only some</Pill>
    </div>{onlySome && <Namespaces cluster={clusters[0]} picked={namespaces} onPick={next => set({ namespaces: next })} />}</div>}
    {app === "infra" && <div className={a.group} role="group" aria-label={`Environments${label}`}><b>Environments</b><div className={a.pills}>
      <Pill on={environments.length === 0} onClick={() => set({ environments: [] })}>All environments</Pill>
      {environmentIds.map(id => <Pill key={id} on={environments.includes(id)} onClick={() => set({ environments: toggle(environments, id) })}>{scopes.names.environment(id)}</Pill>)}
    </div>{scopes.environmentsFailed && <p className={h.sm}>The environments could not be read, so only all of them can be granted just now.</p>}</div>}
  </>;
}

/** The choice as a sentence: "platform-oncall will be an Operator on Kubernetes, prod-eu, all namespaces." */
export function Summary({ subject, value, scopes }: { subject: string; value: Choice; scopes: Scopes }) {
  const wanted = specs(value);
  if (!subject || wanted.length === 0) return null;
  const { role, app } = value;
  const name = roleName(role);
  const where = app === "kubernetes" || app === "infra"
    ? `, ${wanted.map(s => s.cluster ? scopes.names.cluster(s.cluster) + (s.namespace ? ` / ${s.namespace}` : ", all namespaces") : s.environment ? scopes.names.environment(s.environment) : app === "infra" ? "all environments" : "all clusters").join(" and ")}` : "";
  const on = app.startsWith("*") ? scopeWords(app, null, scopes.names) : APPS[app] ?? app;
  return <p className={a.sum}>{`${subject} will be ${/^[AEIOU]/.test(name) ? "an" : "a"} ${name} on ${on}${where}.`}</p>;
}
