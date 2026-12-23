import { Fragment, useEffect, useRef, useState } from "react";
import { useCan } from "../../api/useCan";
import { STATE_SERVICE } from "../roles";
import { useQueries, useQuery, useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { useNow } from "../../hooks/useNow";
import { ago, providerOf, type Account } from "../api";
import type { Environment } from "../build/api";
import shared from "../Infra.module.css";
import { applyMove, archiveUrl, getMove, placeName, placeText, planMove, planStateBucket, repoQuery, usePlace, type Move, type Place, type PlaceTarget } from "./api";
import Download from "./Download";
import styles from "./Places.module.css";
import { HowToGet } from "../../features/settings/page/HowToGet";
import { STATE_BUCKET, GUIDE as CLOUD_GUIDE } from "../howto";

/** The environment's folder in the repo, written the way the server writes it. */
const folderPart = (text: string) => text.toLowerCase().replace(/[^a-z0-9._-]+/g, "-").replace(/^[-.]+|[-.]+$/g, "") || "state";
// The bucket a plan was just made for is offered as the place to move to; the move's check catches one not applied.
const suggestKey = (account: string) => `okx-state-bucket-${account}`;
const suggested = (account: string): PlaceTarget | null => {
  try { return JSON.parse(sessionStorage.getItem(suggestKey(account)) ?? "null"); } catch { return null; }
};
const CHECK_NAMES: Record<string, string> = { no_run: "Nothing is running", from: "Read from the old place", to: "Write to the new place" };

export default function WhereItLives({ env, account }: { env: Environment; account: Account | undefined }) {
  return (
    <div className={styles.lives}>
      <CodeCard env={env} />
      <StateCard env={env} account={account} />
    </div>
  );
}

function CodeCard({ env }: { env: Environment }) {
  // The server commits to the repo of every account the environment uses.
  const viewer = useCan("infra", "viewer");
  const admin = useCan("infra", "admin");
  const all = useQueries({ queries: viewer ? env.account_ids.map(repoQuery) : [] });
  const now = useNow(30_000);
  const pending = all.some(q => q.isPending);
  const error = all.find(q => q.isError)?.error;
  const repos = all.flatMap(q => (q.data ? [q.data] : []));
  return (
    <section className={`${shared.island} ${styles.card}`} aria-label="Code">
      <h2>Code</h2>
      {pending && <p className={shared.hint} role="status">Loading…</p>}
      {error && <p className={shared.alert} data-tone="bad" role="alert">{failure(error)}</p>}
      {viewer && !pending && !error && !repos.length && <>
        <p className={styles.where}>Inside OmniKrux</p>
        {admin && <p className={shared.hint}>To also keep it in your own Git, <a href="#/settings/infra">connect a repo in Settings</a>.</p>}
      </>}
      {repos.length > 0 && <p className={styles.where}>In Git and inside OmniKrux</p>}
      {repos.map(repo => <Fragment key={`${repo.url} ${repo.branch} ${repo.folder}`}>
        <dl className={styles.facts}>
          <dt>Repo</dt><dd>{repo.url}</dd>
          <dt>Branch</dt><dd>{repo.branch}</dd>
          <dt>Folder</dt><dd><code>{[repo.folder, folderPart(env.service), folderPart(env.name)].filter(Boolean).join("/")}/</code></dd>
          <dt>Last commit</dt><dd>{repo.last_commit ? `${repo.last_commit.message} (${ago(repo.last_commit.at, now)})` : "None yet"}</dd>
        </dl>
        {repo.error && <p className={shared.alert} data-tone="bad" role="alert">{repo.error.message}</p>}
      </Fragment>)}
      <p className={shared.hint}>{env.last_apply_at ? "The code as last applied." : "The code OmniKrux keeps for this state. It was never applied."} Secrets are variables, so they are not in it.</p>
      <div><Download url={archiveUrl.environment(env.id)} fileName={`${folderPart(env.service)}-${folderPart(env.name)}.zip`} label="Download the code" /></div>
    </section>
  );
}

function StateCard({ env, account }: { env: Environment; account: Account | undefined }) {
  const client = useQueryClient();
  const q = usePlace(env.id);
  const admin = useCan("infra", "admin", { environment: env.id });
  const appAdmin = useCan("infra", "admin");
  const place = q.data;
  const [move, setMove] = useState<Move | null>(null);
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState("");
  const status = useRef<HTMLDivElement>(null);
  const moving = move?.status === "moving";
  const watched = useQuery({ queryKey: ["infra", "move", move?.id], queryFn: () => getMove(move!.id), enabled: moving, refetchInterval: 1500, gcTime: 0 });
  useEffect(() => {
    const m = watched.data;
    if (!m || !moving || m.status === "moving") return;
    setMove(m);
    void client.invalidateQueries({ queryKey: ["infra", "environment", env.id] });
  }, [watched.data, moving, client, env.id]);
  // The button that was pressed goes away with the plan it applied.
  useEffect(() => { if (move) status.current?.focus(); }, [move?.id, move?.status]); // eslint-disable-line react-hooks/exhaustive-deps

  const run = (fn: () => Promise<void>) => { setBusy(true); setBad(""); fn().catch(e => setBad(failure(e))).finally(() => setBusy(false)); };
  const plan = (target: PlaceTarget) => run(async () => { setMove(await planMove(env.id, target)); });
  const apply = () => run(async () => { await applyMove(move!.id); setMove({ ...move!, status: "moving" }); });

  return (
    <section className={`${shared.island} ${styles.card}`} aria-label="State">
      <h2>State</h2>
      {q.isPending && <p className={shared.hint} role="status">Loading…</p>}
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert">{failure(q.error)}</p>}
      {place && <Where place={place} />}
      {move && <div ref={status} tabIndex={-1} className={styles.move} role="group" aria-label="Move of the state">
        <p><b>{placeName[move.from.kind]}</b> <code>{placeText(move.from)}</code></p>
        <p>to <b>{placeName[move.to.kind]}</b> <code>{placeText(move.to)}</code></p>
        {(!move.status || move.status === "planned") && <>
          <ul className={shared.plain}>
            {move.checks.map(c => <li key={c.name} className={styles.check} data-ok={c.ok}><span aria-hidden="true">{c.ok ? "✓" : "✗"}</span><span><b>{CHECK_NAMES[c.name] ?? c.name}</b> <span className={shared.sr}>{c.ok ? "passed" : "failed"}</span><small>{c.message}</small></span></li>)}
          </ul>
          <p className={shared.hint}>Nothing has moved yet. The old copy is removed only after the new one is read back. Plans waiting for apply are cancelled.</p>
          <div className={styles.buttons}>
            <button type="button" className={shared.btn} disabled={busy} onClick={() => setMove(null)}>Back</button>
            <button type="button" className={`${shared.btn} ${shared.btnPrimary}`} disabled={busy || move.checks.some(c => !c.ok)} onClick={apply}>Move the state</button>
          </div>
        </>}
        {moving && <p role="status"><span className={shared.spin} aria-hidden="true" /> Moving. You can leave this page, it keeps running.</p>}
        {move.status === "done" && <p className={shared.alert} data-tone={move.error ? "warn" : undefined} role="status"><span><b>Moved.</b> {move.error?.message}</span></p>}
        {move.status === "failed" && <p className={shared.alert} data-tone="bad" role="alert"><span><b>Not moved.</b> {move.error?.message}</span></p>}
        {(move.status === "done" || move.status === "failed") && <div className={styles.buttons}><button type="button" className={shared.btn} onClick={() => setMove(null)}>Close</button></div>}
        {watched.isError && <p className={shared.alert} data-tone="bad" role="alert">{failure(watched.error)}</p>}
      </div>}
      {admin && place && !move && account && <MoveForm env={env} account={account} place={place} busy={busy} onPlan={plan} />}
      {bad && <p className={shared.alert} data-tone="bad" role="alert">{bad}</p>}
      {place && !move && !account && <p className={shared.hint}>The cloud login of this environment is not available, so its state cannot move.</p>}
      {appAdmin && place && !move && account && env.service !== STATE_SERVICE && <NewBucket env={env} account={account} />}
    </section>
  );
}

const KIND: Record<string, Exclude<Place["kind"], "omnikrux">> = { aws: "s3", azure: "azurerm", gcp: "gcs", oci: "oci" };
const TO: Record<Exclude<Place["kind"], "omnikrux">, string> = {
  s3: "an S3 bucket", azurerm: "Azure storage", gcs: "a Cloud Storage bucket", oci: "an OCI Object Storage bucket",
};

function Where({ place }: { place: Place }) {
  return <>
    <p className={styles.where}>{placeName[place.kind]}</p>
    <dl className={styles.facts}>
      {place.kind === "s3" && <><dt>Bucket</dt><dd>{place.bucket}</dd><dt>Region</dt><dd>{place.region}</dd><dt>Key</dt><dd><code>{place.key}</code></dd></>}
      {place.kind === "gcs" && <><dt>Bucket</dt><dd>{place.bucket}</dd><dt>Prefix</dt><dd><code>{place.key}</code></dd></>}
      {place.kind === "oci" && <><dt>Namespace</dt><dd>{place.namespace}</dd><dt>Bucket</dt><dd>{place.bucket}</dd><dt>Region</dt><dd>{place.region}</dd><dt>Key</dt><dd><code>{place.key}</code></dd></>}
      {place.kind === "azurerm" && <><dt>Storage account</dt><dd>{place.storage_account}</dd><dt>Container</dt><dd>{place.container}</dd><dt>Resource group</dt><dd>{place.resource_group}</dd><dt>Key</dt><dd><code>{place.key}</code></dd></>}
      <dt>Encryption</dt><dd>Encrypted, the key stays in OmniKrux</dd>
    </dl>
  </>;
}

function MoveForm({ env, account, place, busy, onPlan }: { env: Environment; account: Account; place: Place; busy: boolean; onPlan(t: PlaceTarget): void }) {
  const kind = KIND[account.provider] ?? null;
  const offer = suggested(account.id);
  const [f, setF] = useState({ bucket: "", region: env.region, storage_account: "", container: "data", resource_group: "", namespace: "", key: "" });
  const field = (name: keyof typeof f, label: string, required = true, placeholder?: string) => (
    <label className={styles.fl}>{label}
      <input className={shared.field} required={required} value={f[name]} spellCheck={false} placeholder={placeholder} onChange={e => setF({ ...f, [name]: e.target.value })} />
    </label>
  );
  if (place.kind !== "omnikrux") return <div><button type="button" className={shared.btn} disabled={busy} onClick={() => onPlan({ kind: "omnikrux" })}>{busy ? "Checking…" : "Plan a move back into OmniKrux"}</button></div>;
  if (!kind) return <p className={shared.hint}>Keeping state in a {providerOf(account.provider).label} bucket comes later.</p>;
  return (
    <details className={styles.more}>
      <summary>Move it to {TO[kind]}</summary>
      <HowToGet key={kind} id={`bucket-${kind}`} steps={STATE_BUCKET[kind]} docs={CLOUD_GUIDE} />
      <form onSubmit={e => {
        e.preventDefault();
        const key = f.key.trim() ? { key: f.key.trim() } : {};
        onPlan(kind === "s3" ? { kind, bucket: f.bucket.trim(), region: f.region.trim(), ...key }
          : kind === "gcs" ? { kind, bucket: f.bucket.trim(), ...key }
          : kind === "oci" ? { kind, namespace: f.namespace.trim(), bucket: f.bucket.trim(), region: f.region.trim(), ...key }
          : { kind, storage_account: f.storage_account.trim(), container: f.container.trim(), resource_group: f.resource_group.trim(), ...key });
      }}>
        {offer && offer.kind === kind && <button type="button" className={`${shared.btn} ${shared.btnSm} ${styles.wrapBtn}`} onClick={() => setF({ ...f, ...offer, key: f.key })}>Use the bucket you planned: {offer.kind === "azurerm" ? offer.storage_account : offer.bucket}</button>}
        <div className={styles.fields}>
          {kind === "s3" ? <>{field("bucket", "Bucket name")}{field("region", "Bucket region")}</>
            : kind === "gcs" ? field("bucket", "Bucket name")
            : kind === "oci" ? <>{field("namespace", "Object Storage namespace")}{field("bucket", "Bucket name")}{field("region", "Bucket region")}</>
            : <>{field("storage_account", "Storage account")}{field("container", "Container")}{field("resource_group", "Resource group")}</>}
          {field("key", kind === "gcs" ? "Prefix (optional)" : "Key (optional)", false, `${folderPart(env.service)}/${folderPart(env.name)}${kind === "gcs" ? "" : ".tfstate"}`)}
        </div>
        <button type="submit" className={`${shared.btn} ${shared.btnPrimary}`} disabled={busy}>{busy ? "Checking…" : "Plan the move"}</button>
      </form>
    </details>
  );
}

/** A bucket is a resource the provider may bill, so the user is told, and only a plan is made. */
function NewBucket({ env, account }: { env: Environment; account: Account }) {
  const client = useQueryClient();
  const azure = account.provider === "azure", oci = account.provider === "oci";
  const [name, setName] = useState("");
  const [region, setRegion] = useState(env.region);
  const [storage, setStorage] = useState("");
  const [namespace, setNamespace] = useState("");
  const [busy, setBusy] = useState(false);
  const [bad, setBad] = useState("");
  if (!KIND[account.provider]) return null;
  async function create() {
    setBusy(true);
    setBad("");
    try {
      const r = await planStateBucket(account.id, { name: name.trim(), region: region.trim(), ...(azure ? { storage_account: storage.trim() } : {}), ...(oci ? { namespace: namespace.trim() } : {}) });
      try { sessionStorage.setItem(suggestKey(account.id), JSON.stringify(r.place)); } catch { /* the user can type it */ }
      void client.invalidateQueries({ queryKey: ["infra", "environments"] });
      location.hash = `#/infra/build/${encodeURIComponent(r.environment_id)}?plan=${encodeURIComponent(r.plan.id)}`;
    } catch (e) {
      setBad(failure(e));
      setBusy(false);
    }
  }
  return (
    <details className={styles.more}>
      <summary>Create a bucket for state</summary>
      <p className={styles.cost}><b>This may cost money.</b> A bucket is a resource in your {providerOf(account.provider).label} account, and your provider may bill you for it. OmniKrux creates nothing until you review the plan and apply it.</p>
      <form onSubmit={e => { e.preventDefault(); void create(); }}>
        <div className={styles.fields}>
          <label className={styles.fl}>{azure ? "Name in Build" : "Bucket name"}
            <input className={shared.field} required minLength={3} value={name} spellCheck={false} onChange={e => setName(e.target.value)} />
          </label>
          <label className={styles.fl}>Region
            <input className={shared.field} required value={region} spellCheck={false} onChange={e => setRegion(e.target.value)} />
          </label>
          {azure && <label className={styles.fl}>Storage account
            <input className={shared.field} required value={storage} spellCheck={false} onChange={e => setStorage(e.target.value)} />
          </label>}
          {oci && <label className={styles.fl}>Object Storage namespace
            <input className={shared.field} required value={namespace} spellCheck={false} onChange={e => setNamespace(e.target.value)} />
          </label>}
        </div>
        <button type="submit" className={shared.btn} disabled={busy}>Plan the bucket</button>
        {bad && <p className={shared.alert} data-tone="bad" role="alert">{bad}</p>}
      </form>
    </details>
  );
}
