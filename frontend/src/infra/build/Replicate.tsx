import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import type { Account } from "../api";
import { Mark } from "../Landing";
import { plural } from "../discovery/parts";
import { copyEnvironment, previewCopy, previewRebuild, rebuildEnvironment, useAccountRegions, type Environment, type Picks, type Plan, type ReplicaPreview } from "./api";
import { Panel } from "./Environments";
import shared from "../Infra.module.css";
import styles from "./Build.module.css";

const KEY = String.raw`[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?`;
const NAMES: Record<string, string> = { aws: "AWS", azure: "Azure", gcp: "Google Cloud", oci: "Oracle Cloud", hetzner: "Hetzner", digitalocean: "DigitalOcean", proxmox: "Proxmox", vsphere: "VMware" };

/** Picks, the preview they give and the call that asks for it again after a short pause. */
function usePreview(ask: (picks: Picks) => Promise<ReplicaPreview>, deps: unknown[]) {
  const [picks, setPicks] = useState<Picks>({});
  const [preview, setPreview] = useState<ReplicaPreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => {
    let live = true;
    const timer = setTimeout(() => {
      ask(picks).then(p => { if (live) { setPreview(p); setError(null); } }, err => { if (live) { setPreview(null); setError(failure(err)); } });
    }, 250);
    return () => { live = false; clearTimeout(timer); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [picks, ...deps]);
  const pick = (key: string, path: string, value: string) => setPicks(p => ({ ...p, [key]: { ...p[key], [path]: value } }));
  return { picks, preview, error, pick };
}

function Parameters({ preview, picks, pick, busy }: { preview: ReplicaPreview; picks: Picks; pick(key: string, path: string, value: string): void; busy: boolean }) {
  if (!preview.fields.length) return null;
  return (
    <fieldset className={styles.replicaFields} disabled={busy}>
      <legend>Parameters</legend>
      {preview.fields.map(f => {
        const id = `okx-rf-${f.key}-${f.path}`;
        const mine = picks[f.key]?.[f.path];
        const missing = f.value === null || f.value === "";
        const number = typeof f.value === "number" || (f.from !== null && typeof f.from === "number");
        return (
          <div key={id} className={styles.fl} data-changed={f.from !== null || undefined}>
            <label htmlFor={id}>{f.key} {f.label.toLowerCase()}</label>
            {f.options?.length ? (
              <select id={id} className={shared.field} value={String(mine ?? f.value ?? "")} onChange={e => pick(f.key, f.path, e.target.value)}>
                {missing && <option value="">No equivalent size, pick one</option>}
                {f.options.map(o => <option key={o} value={o}>{o}</option>)}
              </select>
            ) : (
              <input id={id} className={shared.field} type={number ? "number" : "text"} min={number ? 1 : undefined} placeholder={missing ? `Pick ${f.label.toLowerCase()}` : undefined}
                value={String(mine ?? f.value ?? "")} onChange={e => pick(f.key, f.path, e.target.value)} />
            )}
            {f.from !== null && !missing && <small>Was {String(f.from)}</small>}
            {missing && <small>Needs a value before a plan can be made.</small>}
          </div>
        );
      })}
    </fieldset>
  );
}

function Left({ preview }: { preview: ReplicaPreview }) {
  if (!preview.not_carried.length) return null;
  return (
    <section aria-label="Not carried over">
      <h3 className={styles.adoptHead}>Not carried over</h3>
      <ul className={shared.plain}>
        {preview.not_carried.map((n, i) => <li key={i} className={styles.adoptRow}><span><b>{n.key}: {n.what}</b><small>{n.reason}</small></span></li>)}
      </ul>
    </section>
  );
}

const planned = (id: string, plan: Plan | null) => { location.hash = `#/infra/build/${encodeURIComponent(id)}${plan ? `?plan=${encodeURIComponent(plan.id)}` : ""}`; };

export function CopyPanel({ env, accounts, onClose }: { env: Environment; accounts: Account[]; onClose(): void }) {
  const [name, setName] = useState("");
  const [accountId, setAccountId] = useState(accounts.some((a) => a.id === env.account_ids[0]) ? env.account_ids[0] : accounts[0]?.id ?? "");
  const [region, setRegion] = useState("");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const regions = useAccountRegions().data?.accounts.find(a => a.id === accountId)?.regions.filter(r => r.enabled && r.region !== "global").map(r => r.region) ?? [];
  const account = accounts.find(a => a.id === accountId);
  const ready = new RegExp(`^${KEY}$`).test(name) && !!accountId && !!region;
  const { picks, preview, error, pick } = usePreview(p => (ready ? previewCopy(env.id, { name, account_id: accountId, region, overrides: p }) : Promise.reject(new Error("waiting"))), [name, accountId, region, ready]);
  const shown = ready ? error : null;
  const blocked = !ready || !preview || preview.unresolved.length > 0;
  const qc = useQueryClient();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFailed(null);
    copyEnvironment(env.id, { name, account_id: accountId, region, overrides: picks }).then(r => {
      void qc.invalidateQueries({ queryKey: ["infra"] });
      planned(r.environment.id, r.plan);
    }, err => { setFailed(failure(err)); setBusy(false); });
  };
  const moving = preview?.moving;
  return (
    <Panel title={`Copy ${env.service} / ${env.name}`} onClose={onClose}>
      <form className={shared.pathForm} onSubmit={submit}>
        <p className={shared.hint}>The copy is a new environment with its own name, its own secrets and a plan to review. {env.name} is not touched.</p>
        <label className={styles.fl}><span>New name</span><input className={shared.field} required pattern={KEY} maxLength={63} placeholder="staging" value={name} onChange={e => setName(e.target.value.trim())} /></label>
        <label className={styles.fl}><span>Account</span>
          <select className={shared.field} required value={accountId} onChange={e => { setAccountId(e.target.value); setRegion(""); }}>
            {accounts.map(a => <option key={a.id} value={a.id}>{a.name} ({NAMES[a.provider] ?? a.provider})</option>)}
          </select>
        </label>
        <label className={styles.fl}><span>Region</span>{regions.length
          ? <select className={shared.field} required value={region} onChange={e => setRegion(e.target.value)}><option value="">Pick a region…</option>{regions.map(r => <option key={r} value={r}>{r}</option>)}</select>
          : <input className={shared.field} required placeholder="eu-west-1" value={region} onChange={e => setRegion(e.target.value.trim())} />}</label>
        {moving && account && <p className={shared.alert} data-tone="info"><Mark provider={account.provider} /><span>This moves the design to {NAMES[account.provider] ?? account.provider}. Sizes are matched to the nearest one there; check each below. {env.name} stays where it is.</span></p>}
        {shown && <p className={shared.alert} data-tone="bad" role="alert">{shown}</p>}
        {preview && <Parameters preview={preview} picks={picks} pick={pick} busy={busy} />}
        {preview && <Left preview={preview} />}
        {preview && preview.problems && preview.problems.length > 0 && <ul className={shared.plain} aria-label="To fix first">{preview.problems.map((p, i) => <li key={i} className={shared.alert} data-tone="warn">{p.message}</li>)}</ul>}
        {preview && preview.unresolved.length > 0 && <p className={shared.hint} role="status">{plural(preview.unresolved.length, "value")} to pick before the plan can be made: {preview.unresolved.join(", ")}.</p>}
        {failed && <p className={shared.alert} data-tone="bad" role="alert">{failed}</p>}
        <button type="submit" className={`${shared.btn} ${shared.btnPrimary}`} disabled={busy || blocked}>{busy ? "Making the plan…" : "Copy and review plan"}</button>
      </form>
    </Panel>
  );
}

export function RebuildPanel({ env, accounts, onClose }: { env: Environment; accounts: Account[]; onClose(): void }) {
  const gone = env.vanished ?? [];
  const [region, setRegion] = useState(env.region);
  const own = useMemo(() => accounts.filter(a => env.definitions.some(d => d.provider === a.provider)), [accounts, env.definitions]);
  const [accountId, setAccountId] = useState(own.some((a) => a.id === env.account_ids[0]) ? env.account_ids[0] : own[0]?.id ?? "");
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  // only an environment that is wholly gone can move: the boxes are hidden otherwise
  const moving = !!env.all_vanished && (region !== env.region || !env.account_ids.includes(accountId));
  const regions = useAccountRegions().data?.accounts.find(a => a.id === accountId)?.regions.filter(r => r.enabled && r.region !== "global").map(r => r.region) ?? [];
  const { picks, preview, error, pick } = usePreview(p => (moving ? previewRebuild(env.id, { account_id: accountId, region, overrides: p }) : Promise.resolve({ fields: [], not_carried: [], unresolved: [] })), [moving, accountId, region]);
  const qc = useQueryClient();
  const go = () => {
    setBusy(true);
    setFailed(null);
    rebuildEnvironment(env.id, moving ? { account_id: accountId, region, overrides: picks } : { overrides: {} }).then(r => {
      void qc.invalidateQueries({ queryKey: ["infra"] });
      planned(r.environment.id, r.plan);
    }, err => { setFailed(failure(err)); setBusy(false); });
  };
  const nothing = !moving && gone.length === 0;
  return (
    <Panel title={`Rebuild ${env.service} / ${env.name}`} onClose={onClose}>
      <div className={shared.pathForm}>
        {gone.length > 0
          ? <p>{plural(gone.length, "resource")} of this environment no longer {gone.length === 1 ? "exists" : "exist"} in the cloud: {gone.join(", ")}. Rebuild plans to create {gone.length === 1 ? "it" : "them"} again. Nothing is created until you apply the plan.</p>
          : <p>Nothing it made is gone from the cloud.</p>}
        {env.all_vanished ? <>
        <label className={styles.fl}><span>Account</span>
          <select className={shared.field} value={accountId} onChange={e => { setAccountId(e.target.value); setRegion(""); }}>
            {own.map(a => <option key={a.id} value={a.id}>{a.name}</option>)}
          </select>
        </label>
        <label className={styles.fl}><span>Region</span>
          {regions.length || region
            ? <select className={shared.field} value={region} onChange={e => setRegion(e.target.value)}>{[...new Set([env.region, ...regions])].map(r => <option key={r} value={r}>{r}{r === env.region ? " (where it is now)" : ""}</option>)}</select>
            : <input className={shared.field} value={region} onChange={e => setRegion(e.target.value.trim())} />}
        </label>
        </> : gone.length > 0 && <p className={shared.hint}>Part of it still runs, so Rebuild brings back only what is gone. To build it somewhere else, use Copy.</p>}
        {error && moving && <p className={shared.alert} data-tone="bad" role="alert">{error}</p>}
        {moving && preview && <Parameters preview={preview} picks={picks} pick={pick} busy={busy} />}
        {moving && preview && <Left preview={preview} />}
        {nothing && <p className={shared.hint}>Nothing it made is gone from the cloud, so there is nothing to rebuild.</p>}
        {failed && <p className={shared.alert} data-tone="bad" role="alert">{failed}</p>}
        <div className={styles.buttons}>
          <button type="button" className={`${shared.btn} ${shared.btnPrimary}`} disabled={busy || nothing || (moving && (!preview || preview.unresolved.length > 0 || !!error))} onClick={go}>{busy ? "Making the plan…" : "Rebuild and review plan"}</button>
        </div>
      </div>
    </Panel>
  );
}
