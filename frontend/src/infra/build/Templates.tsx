import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { useCan } from "../../api/useCan";
import type { Account, Overview } from "../api";
import { Mark } from "../Landing";
import { plural } from "../discovery/parts";
import { useAccountRegions, type Cost } from "./api";
import { about, CostNote } from "./Cost";
import { Panel } from "./Environments";
import { exampleOf } from "./model";
import { costOfUse, previewUse, removeTemplate, useTemplate, useTemplates, type Template, type TemplateRow, type UseBody, type UsePreview } from "./templatesApi";
import shared from "../Infra.module.css";
import styles from "./Build.module.css";

const KEY = String.raw`[a-z0-9](?:[a-z0-9\-]{0,61}[a-z0-9])?`;
const PREFIX = "[a-z](-?[a-z0-9])*";
const NAMES: Record<string, string> = { aws: "AWS", azure: "Azure", gcp: "Google Cloud", oci: "Oracle Cloud", hetzner: "Hetzner", digitalocean: "DigitalOcean", proxmox: "Proxmox", vsphere: "VMware" };
const SAVE_HINT = "Open an environment and choose Save as template to keep its design here.";

function Row({ row, label, hint, value, onChange, disabled }: { row: TemplateRow; label: string; hint?: string; value: string | number | boolean | undefined; onChange(v: string | boolean): void; disabled: boolean }) {
  const id = `okx-tp-${row.key}-${row.path}`;
  const shown = value ?? row.value ?? "";
  return (
    <div className={styles.fl} data-changed={value !== undefined || undefined}>
      {typeof row.value === "boolean"
        ? <label><input type="checkbox" checked={Boolean(shown)} disabled={disabled} onChange={e => onChange(e.target.checked)} /> {label}</label>
        : <label htmlFor={id}>{label}</label>}
      {typeof row.value === "boolean" ? null : row.options?.length ? (
        <select id={id} className={shared.field} value={String(shown)} disabled={disabled} onChange={e => onChange(e.target.value)}>
          {row.missing && <option value="">Pick one</option>}
          {row.options.map(o => <option key={o} value={o}>{o}</option>)}
        </select>
      ) : (
        <input id={id} className={shared.field} type={typeof row.value === "number" ? "number" : "text"} min={typeof row.value === "number" ? 0 : undefined}
          placeholder={row.missing ? `Fill in ${row.label.toLowerCase()}` : undefined} value={String(shown)} disabled={disabled} onChange={e => onChange(e.target.value)} />
      )}
      {(hint || row.missing) && <small>{[hint, row.missing && "Needed before a plan can be made."].filter(Boolean).join(" ")}</small>}
    </div>
  );
}

/** Asks for a name, a place and the parameters, shows the result before anything is made. */
export function UsePanel({ template, accounts, onClose }: { template: Template; accounts: Account[]; onClose(): void }) {
  const mine = template.starter ? accounts.filter(a => a.provider === template.cloud) : accounts;
  const [service, setService] = useState("");
  const [name, setName] = useState("");
  const [prefix, setPrefix] = useState("");
  const [accountId, setAccountId] = useState(mine[0]?.id ?? "");
  const [region, setRegion] = useState("");
  const [values, setValues] = useState<Record<string, string | number | boolean>>({});
  const [preview, setPreview] = useState<UsePreview | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [cost, setCost] = useState<Cost | null>(null);
  const [busy, setBusy] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const regions = useAccountRegions().data?.accounts.find(a => a.id === accountId)?.regions.filter(r => r.enabled && r.region !== "global").map(r => r.region) ?? [];
  const key = new RegExp(`^${KEY}$`);
  const ready = key.test(service) && key.test(name) && !!accountId && !!region && (!template.prefix || prefix === "" || new RegExp(`^${PREFIX}$`).test(prefix));
  const body: UseBody = useMemo(() => ({ template_id: template.id, service, name, account_id: accountId, region, ...(template.prefix && prefix ? { prefix } : {}), values }), [template, service, name, accountId, region, prefix, values]);
  const blocked = !ready || !preview || preview.rows.some(r => r.missing) || preview.problems.length > 0;

  useEffect(() => {
    if (!ready) { setPreview(null); setError(null); return; }
    let live = true;
    const timer = setTimeout(() => previewUse(body).then(p => { if (live) { setPreview(p); setError(null); } }, err => { if (live) { setPreview(null); setError(failure(err)); } }), 250);
    return () => { live = false; clearTimeout(timer); };
  }, [ready, body]);
  const complete = !!preview && !blocked;
  useEffect(() => {
    setCost(null);
    if (!complete) return;
    let live = true;
    // The price list can be slow, so the form never waits for it. Without a price the line stays out.
    const timer = setTimeout(() => costOfUse(body).then(r => { if (live) setCost(r.cost); }, () => undefined), 500);
    return () => { live = false; clearTimeout(timer); };
  }, [complete, body]);

  const qc = useQueryClient();
  const submit = (e: FormEvent) => {
    e.preventDefault();
    setBusy(true);
    setFailed(null);
    useTemplate(body).then(r => {
      void qc.invalidateQueries({ queryKey: ["infra"] });
      location.hash = `#/infra/build/${encodeURIComponent(r.environment.id)}${r.plan ? `?plan=${encodeURIComponent(r.plan.id)}` : ""}`;
    }, err => { setFailed(failure(err)); setBusy(false); });
  };
  const moving = mine.find(a => a.id === accountId)?.provider !== template.cloud;
  const priced = cost && about(cost);
  return (
    <Panel title={`Use ${template.name}${template.starter ? ` on ${NAMES[template.cloud] ?? template.cloud}` : ""}`} onClose={onClose}>
      {mine.length === 0 ? <p className={shared.alert}><span>This starter needs {/^[AEIO]/.test(NAMES[template.cloud] ?? template.cloud) ? "an" : "a"} {NAMES[template.cloud] ?? template.cloud} login. <a href="#/settings/cloud-accounts">Add a cloud account in Settings</a></span></p> : (
        <form className={shared.pathForm} onSubmit={submit}>
          <p className={shared.hint}>{template.description} It makes a new environment with its own secrets and a plan to review. Nothing is created until you apply the plan.</p>
          <label className={styles.fl}><span>Service</span><input className={shared.field} required pattern={KEY} maxLength={63} placeholder="shop" value={service} onChange={e => setService(e.target.value.trim())} /></label>
          <label className={styles.fl}><span>Environment name</span><input className={shared.field} required pattern={KEY} maxLength={63} placeholder="staging" value={name} onChange={e => setName(e.target.value.trim())} /></label>
          {template.prefix && <label className={styles.fl}><span>Name prefix for the resources</span><input className={shared.field} pattern={PREFIX} maxLength={20} placeholder="shop" value={prefix} onChange={e => setPrefix(e.target.value.trim())} /></label>}
          <label className={styles.fl}><span>Account</span>
            <select className={shared.field} required value={accountId} onChange={e => { setAccountId(e.target.value); setRegion(""); }}>
              {mine.map(a => <option key={a.id} value={a.id}>{a.name} ({NAMES[a.provider] ?? a.provider})</option>)}
            </select>
          </label>
          <label className={styles.fl}><span>Region</span>{regions.length
            ? <select className={shared.field} required value={region} onChange={e => setRegion(e.target.value)}><option value="">Pick a region…</option>{regions.map(r => <option key={r} value={r}>{r}</option>)}</select>
            : <input className={shared.field} required placeholder="eu-west-1" value={region} onChange={e => setRegion(e.target.value.trim())} />}</label>
          {moving && !template.starter && <p className={shared.alert} data-tone="info"><Mark provider={mine.find(a => a.id === accountId)?.provider ?? template.cloud} /><span>This template comes from {NAMES[template.cloud] ?? template.cloud}. Sizes are matched to the nearest ones here; check each below.</span></p>}
          {error && ready && <p className={shared.alert} data-tone="bad" role="alert">{error}</p>}
          {preview && preview.rows.length > 0 && (
            <fieldset className={styles.replicaFields} disabled={busy}>
              <legend>Parameters</legend>
              {preview.rows.map(r => <Row key={`${r.key}:${r.path}`} row={r} disabled={busy}
                // the block's name only where two rows would read the same
                label={preview.rows.filter(x => x.label === r.label).length > 1 ? `${r.label} (${r.key})` : r.label}
                hint={r.path === "core.image" ? exampleOf("vm.image", mine.find(a => a.id === accountId)?.provider ?? template.cloud)?.hint : undefined} value={values[`${r.key}:${r.path}`]} onChange={v => setValues(x => ({ ...x, [`${r.key}:${r.path}`]: v }))} />)}
            </fieldset>
          )}
          {preview && preview.not_carried.length > 0 && (
            <section aria-label="Not carried over">
              <h3 className={styles.adoptHead}>Not carried over</h3>
              <ul className={shared.plain}>{preview.not_carried.map((n, i) => <li key={i} className={styles.adoptRow}><span><b>{n.key}: {n.what}</b><small>{n.reason}</small></span></li>)}</ul>
            </section>
          )}
          {preview && preview.problems.length > 0 && <ul className={shared.plain} aria-label="To fix first">{preview.problems.map((p, i) => <li key={i} className={shared.alert} data-tone="warn">{p.message}</li>)}</ul>}
          {preview && preview.rows.some(r => r.missing) && <p className={shared.hint} role="status">{plural(preview.rows.filter(r => r.missing).length, "value")} to fill in before the plan can be made.</p>}
          {priced && cost && <p className={shared.hint}>{priced}. <CostNote listedAt={cost.listed_at} unpriced={cost.unpriced} /></p>}
          {failed && <p className={shared.alert} data-tone="bad" role="alert">{failed}</p>}
          <button type="submit" className={`${shared.btn} ${shared.btnPrimary}`} disabled={busy || blocked}>{busy ? "Making the plan…" : "Make the plan"}</button>
        </form>
      )}
    </Panel>
  );
}

function SavedCard({ t, operator, onUse }: { t: Template; operator: boolean; onUse(): void }) {
  const qc = useQueryClient();
  const [asking, setAsking] = useState(false);
  const [failed, setFailed] = useState<string | null>(null);
  const remove = () => removeTemplate(t.id).then(() => qc.invalidateQueries({ queryKey: ["infra", "templates"] }), err => { setFailed(failure(err)); setAsking(false); });
  return (
    <li className={`${styles.card} ${styles.wide}`}>
      <b><Mark provider={t.cloud} />{t.name}</b>
      {t.description && <small>{t.description}</small>}
      <small>From {t.source}, {plural(t.params.length, "parameter")}</small>
      {failed && <small data-tone="bad" role="alert">{failed}</small>}
      {operator && (
        <span className={styles.buttons}>
          <button type="button" className={`${shared.btn} ${shared.btnSm} ${shared.btnPrimary}`} onClick={onUse}>Use template</button>
          {asking
            ? <><button type="button" className={`${shared.btn} ${shared.btnSm}`} autoFocus onClick={remove}>Delete {t.name}</button><button type="button" className={`${shared.btn} ${shared.btnSm} ${shared.btnGhost}`} onClick={() => setAsking(false)}>Keep it</button></>
            : <button type="button" className={`${shared.btn} ${shared.btnSm} ${shared.btnGhost}`} aria-label={`Delete ${t.name}`} onClick={() => setAsking(true)}>Delete</button>}
        </span>
      )}
    </li>
  );
}

export default function Templates({ o }: { o: Overview }) {
  const q = useTemplates();
  const operator = useCan("infra", "operator");
  const [using, setUsing] = useState<Template | null>(null);
  const saved = q.data?.templates ?? [];
  const groups = useMemo(() => {
    const by = new Map<string, Template[]>();
    for (const s of q.data?.starters ?? []) by.set(s.starter ?? s.id, [...(by.get(s.starter ?? s.id) ?? []), s]);
    return [...by.values()];
  }, [q.data]);
  return (
    <>
      <div className={styles.listHead}>
        <p><a href="#/infra/build">Environments</a> / Templates. A template is a design you can build again: choose the values that change, and each use makes a new environment with a plan to review.</p>
      </div>
      {q.isPending && <p className={shared.hint} role="status">Loading templates…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert"><span><b>The templates could not be loaded.</b> {failure(q.error)}</span><button type="button" className={shared.btn} onClick={() => void q.refetch()}>Try again</button></p>}
      {q.data && (
        <>
          <section className={`${shared.island} ${shared.tile}`} aria-label="Your templates">
            <h2>Your templates</h2>
            {saved.length === 0
              ? <p className={shared.hint}>No templates saved yet. {SAVE_HINT}</p>
              : <ul className={`${shared.plain} ${styles.cards}`}>{saved.map(t => <SavedCard key={t.id} t={t} operator={operator} onUse={() => setUsing({ ...t })} />)}</ul>}
          </section>
          <section className={`${shared.island} ${shared.tile}`} aria-label="Starters">
            <h2>Starters</h2>
            <p className={shared.hint}>Ready-made designs for each cloud. The monthly estimate shows once you pick an account and a region.</p>
            {groups.map(g => (
              <div key={g[0].starter} className={styles.starter}>
                <b>{g[0].name}</b>
                <small>{g[0].description}</small>
                {operator && o.accounts.length > 0 && (
                  <span className={styles.buttons}>
                    {g.map(s => { const login = o.accounts.some(a => a.provider === s.cloud); return <button key={s.id} type="button" className={`${shared.btn} ${shared.btnSm}`} aria-label={`Use ${s.name} on ${NAMES[s.cloud] ?? s.cloud}${login ? "" : ", no login yet"}`} onClick={() => setUsing(s)}><Mark provider={s.cloud} />{NAMES[s.cloud] ?? s.cloud}{!login && <small>no login</small>}</button>; })}
                  </span>
                )}
              </div>
            ))}
            {o.accounts.length === 0 && <p className={shared.alert}><span>A starter needs a cloud login. <a href="#/settings/cloud-accounts">Add a cloud account in Settings</a></span></p>}
          </section>
        </>
      )}
      {using && <UsePanel key={using.id} template={using} accounts={o.accounts} onClose={() => setUsing(null)} />}
    </>
  );
}
