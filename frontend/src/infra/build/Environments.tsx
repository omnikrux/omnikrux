import { useEffect, useRef, useState, type FormEvent, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { useCan } from "../../api/useCan";
import { useNow } from "../../hooks/useNow";
import { ago, type Overview } from "../api";
import { Lock, Mark } from "../Landing";
import { plural } from "../discovery/parts";
import { adopt, adoptPreview, createEnvironment, goneText, useAccountRegions, useCosts, useEnvironments, type AdoptRow, type EnvStatus, type Environment, type EnvironmentCost } from "./api";
import { about, CostNote } from "./Cost";
import shared from "../Infra.module.css";
import styles from "./Build.module.css";

const STATUS: Record<EnvStatus, [string, string]> = {
  in_sync: ["In sync", "ok"], drift: ["Drifted", "warn"], plan_waiting: ["Plan waiting", "info"], planning: ["Planning", "info"], waiting_delete: ["Delete pending", "warn"], applying: ["Applying", "info"], failed: ["Failed", "bad"], new: ["New", "info"], changed: ["Edited since apply", "info"], in_code: ["In code", "ok"], approval: ["Waiting for approval", "warn"],
};
const snapshotCount = (e: Environment) => e.snapshots.filter(s => s.status !== "removed").length;

const EXAMPLE_REGION: Record<string, string> = { hetzner: "fsn1", digitalocean: "fra1", cloudflare: "global", proxmox: "pve1", vsphere: "Datacenter" };

export function StatusBadge({ status, unchecked }: { status: EnvStatus; unchecked?: boolean }) {
  // Nothing is "in sync" when the last check could not read the cloud.
  const [text, tone] = unchecked && status === "in_sync" ? ["Applied", "info"] : STATUS[status] ?? [status, "info"];
  return <span className={shared.badge} data-tone={tone}>{text}</span>;
}
/** The card's one line: what happened last and when. */
function statusLine(e: Environment, now: Date): [string, string] {
  // Said first: whatever the last run said, the code now names things that are not there.
  if (e.gone) return [goneText(e.gone), "warn"];
  const when = e.last_apply_at && ago(e.last_apply_at, now);
  const since = when ? `applied ${when}` : "never applied";
  const lines: Record<EnvStatus, string> = {
    in_sync: `In sync, ${since}`, changed: `Edited since the apply ${when}`, drift: `Drifted since the apply ${when}`,
    plan_waiting: `Plan waiting, ${since}`, planning: `Planning now, ${since}`, waiting_delete: "Delete pending, open to cancel", applying: "Applying now", approval: "Waiting for a second person to approve", failed: `Last run failed, ${since}`, new: "Never applied",
    in_code: `In code, ${plural(e.resource_count ?? 0, "resource")}${e.needs_you ? `, ${e.needs_you} ${e.needs_you === 1 ? "needs" : "need"} you` : ""}`,
  };
  if (e.status === "drift" && e.drift?.status === "drifted" && e.drift.found_at) lines.drift = `Drifted, found ${ago(e.drift.found_at, now)}`;
  if (e.status === "in_sync" && e.drift?.status === "failed") return [`Applied ${when}`, "info"];
  return [lines[e.status] ?? e.status, STATUS[e.status]?.[1] ?? "info"];
}
function CardCost({ cost }: { cost?: EnvironmentCost }) {
  const text = cost && about(cost);
  return text ? <small>{text}{cost.monthly_usd !== null && cost.unpriced > 0 && `, ${cost.unpriced} left out`}</small> : null;
}
const protectedMark = <span role="img" aria-label="Protected"><Lock /></span>;
const open = (id: string) => { location.hash = `#/infra/build/${encodeURIComponent(id)}`; };

export function Panel({ title, onClose, children }: { title: string; onClose(): void; children: ReactNode }) {
  const ref = useRef<HTMLElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  useEffect(() => {
    const back = document.activeElement as HTMLElement | null;
    ref.current?.focus();
    const keys = (e: KeyboardEvent) => {
      if (e.key === "Escape") { e.stopPropagation(); close.current(); return; }
      if (e.key !== "Tab" || !ref.current) return;
      const stops = [...ref.current.querySelectorAll<HTMLElement>("a[href], button, input, select, textarea")].filter(el => !el.matches(":disabled"));
      const at = stops.indexOf(document.activeElement as HTMLElement);
      const next = e.shiftKey ? (at <= 0 ? stops.length - 1 : null) : at === -1 || at === stops.length - 1 ? 0 : null;
      if (next !== null) { e.preventDefault(); stops[next]?.focus(); }
    };
    document.addEventListener("keydown", keys);
    return () => { document.removeEventListener("keydown", keys); back?.focus?.(); };
  }, []);
  return (
    <aside ref={ref} className={shared.panel} role="dialog" aria-label={title} tabIndex={-1}>
      <div className={shared.panelHead}><h2>{title}</h2><button type="button" className={`${shared.btn} ${shared.btnGhost}`} onClick={onClose}>Close</button></div>
      <div className={shared.panelBody}>{children}</div>
    </aside>
  );
}

/** The server refuses anything else for a new service or environment name. */
const KEY = String.raw`[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?`;
const KEY_HINT = "Lowercase letters, numbers and hyphens.";
// The hint is described, not named: the label stays "Service" or "Name". The browser still says it when the pattern fails.
const keyRule = { "aria-describedby": "okx-key-hint", onInvalid: (e: { currentTarget: HTMLInputElement }) => e.currentTarget.setCustomValidity(e.currentTarget.validity.patternMismatch ? KEY_HINT : ""), onInput: (e: { currentTarget: HTMLInputElement }) => e.currentTarget.setCustomValidity("") };

function NewEnvironment({ o, services, onClose }: { o: Overview; services: string[]; onClose(): void }) {
  const [v, setV] = useState({ service: "", name: "", account_id: o.accounts[0]?.id ?? "", region: "" });
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const set = (k: keyof typeof v) => (e: { target: { value: string } }) => setV(x => ({ ...x, [k]: e.target.value, ...(k === "account_id" && { region: "" }) }));
  const read = useAccountRegions().data?.accounts.find(a => a.id === v.account_id)?.regions.filter(r => r.enabled && r.region !== "global").map(r => r.region) ?? [];
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setError(null);
    createEnvironment({ ...v, service: v.service.trim(), name: v.name.trim(), region: v.region.trim() }).then(env => open(env.id), err => { setError(failure(err)); setBusy(false); });
  };
  return (
    <Panel title="New environment" onClose={onClose}>
      <form className={shared.pathForm} onSubmit={submit}>
        <label className={styles.fl}><span>Service</span><input className={shared.field} required list="okx-services" pattern={KEY} maxLength={63} {...keyRule} value={v.service} onChange={set("service")} /></label>
        <datalist id="okx-services">{services.map(s => <option key={s} value={s} />)}</datalist>
        <label className={styles.fl}><span>Name</span><input className={shared.field} required pattern={KEY} maxLength={63} {...keyRule} placeholder="dev, staging, prod" value={v.name} onChange={set("name")} /></label>
        <p id="okx-key-hint" className={shared.hint}>{KEY_HINT}</p>
        <label className={styles.fl}><span>Account</span><select className={shared.field} required value={v.account_id} onChange={set("account_id")}>{o.accounts.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}</select></label>
        <label className={styles.fl}><span>Region</span>{read.length
          ? <select className={shared.field} required value={v.region} onChange={set("region")}><option value="">Pick a region…</option>{read.map(r => <option key={r} value={r}>{r}</option>)}</select>
          : <input className={shared.field} required placeholder={EXAMPLE_REGION[o.accounts.find(a => a.id === v.account_id)?.provider ?? ""] ?? "eu-west-1"} value={v.region} onChange={set("region")} />}</label>
        <p className={shared.hint}>prod, production and names starting with prod- or production- start protected. Nothing is created in the cloud until you apply a plan.</p>
        {error && <p className={shared.alert} data-tone="bad" role="alert">{error}</p>}
        <button type="submit" className={`${shared.btn} ${shared.btnPrimary}`} disabled={busy || !v.account_id}>Create environment</button>
      </form>
    </Panel>
  );
}

function Adopt({ service, environment, onClose }: { service: string; environment: string; onClose(): void }) {
  const [rows, setRows] = useState<AdoptRow[] | null>(null);
  const [chosen, setChosen] = useState<string[]>([]);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    adoptPreview(service, environment).then(r => { setRows(r.resources); setChosen(r.resources.filter(x => x.include).map(x => x.id)); }, err => setError(failure(err)));
  }, [service, environment]);
  const optional = rows?.filter(r => r.pickable && !r.include) ?? [];
  const leftOut = rows?.filter(r => !r.pickable && !r.include) ?? [];
  const what = (r: AdoptRow) => <><Mark provider={r.provider} /><span><b>{r.name}</b><small>{r.type}</small>{r.reason && <small className={styles.warn}>{r.reason}</small>}</span></>;
  // The server always takes what it can manage; only what another tool seems to own is a choice.
  const go = () => {
    setBusy(true);
    setError(null);
    adopt(service, environment, chosen).then(r => open(r.environment.id), err => { setError(failure(err)); setBusy(false); });
  };
  return (
    <Panel title={environment ? `Adopt ${service} / ${environment}` : `Adopt ${service}`} onClose={onClose}>
      <p>OmniKrux writes definitions for what is adopted and plans its import. Nothing in the cloud changes. If the plan finds no difference, the adoption finishes by itself; otherwise you review it first.</p>
      {!rows && !error && <p className={shared.hint} role="status"><span className={shared.spin} aria-hidden="true" /> Looking at the resources…</p>}
      {rows && <p><b>{chosen.length} of {rows.length} will be adopted.</b>{leftOut.length > 0 && ` ${leftOut.length} cannot be edited by Build yet.`}</p>}
      {rows && <ul className={shared.plain}>{rows.filter(r => r.include).map(r => <li key={r.id} className={styles.adoptRow}>{what(r)}</li>)}</ul>}
      {optional.length > 0 && (
        <>
          <h3 className={styles.adoptHead}>Your choice</h3>
          <ul className={shared.plain}>
            {optional.map(r => (
              <li key={r.id}>
                <label className={styles.adoptRow}>
                  <input type="checkbox" disabled={busy} checked={chosen.includes(r.id)} onChange={e => setChosen(c => (e.target.checked ? [...c, r.id] : c.filter(x => x !== r.id)))} />
                  {what(r)}
                </label>
              </li>
            ))}
          </ul>
        </>
      )}
      {leftOut.length > 0 && (
        <>
          <h3 className={styles.adoptHead}>Left out</h3>
          <ul className={shared.plain} aria-label="Left out">{leftOut.map(r => <li key={r.id} className={styles.adoptRow}>{what(r)}</li>)}</ul>
        </>
      )}
      {rows && <p><a href="#/infra/split">Open Split</a></p>}
      {error && <p className={shared.alert} data-tone="bad" role="alert">{error}</p>}
      {rows && <button type="button" className={`${shared.btn} ${shared.btnPrimary}`} disabled={busy || chosen.length === 0} onClick={go}>{busy ? "Writing the definitions…" : `Adopt ${chosen.length} ${chosen.length === 1 ? "resource" : "resources"}`}</button>}
    </Panel>
  );
}

export default function Environments({ o }: { o: Overview }) {
  const now = useNow(30_000);
  const client = useQueryClient();
  const q = useEnvironments();
  const operator = useCan("infra", "operator");
  const costs = useCosts().data?.environments ?? [];
  const priced = costs.filter(c => c.monthly_usd !== null);
  const [creating, setCreating] = useState(false);
  const [adopting, setAdopting] = useState<{ service: string; environment: string } | null>(null);
  useEffect(() => { void client.invalidateQueries({ queryKey: ["infra", "environments"] }); }, [client]);
  const managed = q.data?.environments ?? [];
  const suggested = q.data?.suggested ?? [];
  const services = [...new Set([...managed.map(e => e.service), ...suggested.map(s => s.service)])].sort();

  return (
    <>
      {q.isPending && <p className={shared.hint} role="status">Loading environments…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert"><span><b>The environments could not be loaded.</b> {failure(q.error)}</span><button type="button" className={shared.btn} onClick={() => void q.refetch()}>Try again</button></p>}
      {q.data && (
        <>
          <div className={styles.listHead}>
            <p>Create and change resources through plans. Every change is written as code and applied only after you confirm.</p>
            {operator && <a className={shared.btn} href="#/infra/build/templates">Templates</a>}
            {operator && o.accounts.length > 0 && <button type="button" className={`${shared.btn} ${shared.btnPrimary}`} onClick={() => setCreating(true)}>New environment</button>}
          </div>
          {o.accounts.length === 0 && <p className={shared.alert}><span>A new environment needs a cloud login. <a href="#/settings/cloud-accounts">Add a cloud account in Settings</a></span></p>}
          {services.length === 0 && o.accounts.length > 0 && <p className={shared.hint}>No environments yet. Make a new one, or tag resources with a service and an environment so they can be adopted.</p>}
          {services.map(service => (
            <section key={service} className={`${shared.island} ${shared.tile}`} aria-label={service}>
              <h2>{service}</h2>
              <div className={styles.cards}>
                {managed.filter(e => e.service === service).map(e => (
                  <a key={e.id} className={styles.card} href={`#/infra/build/${encodeURIComponent(e.id)}`}>
                    <b>{e.name}{e.protected && protectedMark}</b>
                    <small data-tone={statusLine(e, now)[1]}>{statusLine(e, now)[0]}</small>
                    <CardCost cost={costs.find(c => c.id === e.id)} />
                    {e.account_ids.length > 0 && !o.accounts.some(a => e.account_ids.includes(a.id)) && <small data-tone="warn">login removed</small>}
                    {e.drift?.status === "failed" && <small data-tone="warn">Could not check {ago(e.drift.checked_at, now)}</small>}
                    {snapshotCount(e) > 0 && <small>{snapshotCount(e)} final {snapshotCount(e) === 1 ? "snapshot" : "snapshots"}</small>}
                  </a>
                ))}
                {suggested.filter(s => s.service === service).map(s => (
                  <div key={s.environment} className={`${styles.card} ${styles.suggested}`}>
                    <b>{s.environment || "No environment tag"}{o.grid.protected.includes(s.environment) && protectedMark}</b>
                    <small>Suggested, {s.resources} {s.resources === 1 ? "resource" : "resources"}, not managed</small>
                    {operator && <button type="button" className={`${shared.btn} ${shared.btnSm}`} aria-label={`Adopt ${service} ${s.environment}`.trim()} onClick={() => setAdopting(s)}>Adopt</button>}
                  </div>
                ))}
              </div>
            </section>
          ))}
        </>
      )}
      {priced.length > 0 && <p className={shared.hint}><CostNote listedAt={priced.map(c => c.listed_at).filter(Boolean).sort()[0] ?? null} /></p>}
      {creating && <NewEnvironment o={o} services={services} onClose={() => setCreating(false)} />}
      {adopting && <Adopt key={`${adopting.service}/${adopting.environment}`} {...adopting} onClose={() => setAdopting(null)} />}
    </>
  );
}
