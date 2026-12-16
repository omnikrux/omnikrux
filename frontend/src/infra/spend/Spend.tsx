import { useState, type FormEvent } from "react";
import { useMutation } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { useCan } from "../../api/useCan";
import { useNow } from "../../hooks/useNow";
import { ago, providerOf } from "../api";
import { Failed, Skeleton } from "../discovery/parts";
import shared from "../Infra.module.css";
import { money, refreshSpend, removeSource, saveSource, useInvalidateSpend, useSpend, type Named, type SpendAccount } from "./api";
import styles from "./Spend.module.css";

function Table({ title, rows, currency }: { title: string; rows: Named[]; currency: string }) {
  return (
    <table className={shared.table}>
      <caption className={shared.sr}>{title}</caption>
      <thead><tr><th scope="col">{title}</th><th scope="col" className={styles.num}>Last 30 days</th><th scope="col" className={styles.num}>This month</th></tr></thead>
      <tbody>{rows.map(r => <tr key={r.name}><th scope="row" style={{ fontWeight: 400 }}>{r.name}</th><td className={styles.num}>{money(r.last30, currency)}</td><td className={styles.num}>{money(r.month, currency)}</td></tr>)}</tbody>
    </table>
  );
}

/** Where an AWS account keeps its cost export. OmniKrux never creates the export. */
function Source({ a }: { a: SpendAccount }) {
  const operator = useCan("infra", "operator");
  const invalidate = useInvalidateSpend();
  const [bucket, setBucket] = useState(a.aws?.bucket ?? "");
  const [prefix, setPrefix] = useState(a.aws?.prefix ?? "");
  const [region, setRegion] = useState(a.aws?.region ?? "");
  const save = useMutation({ mutationFn: () => saveSource(a.id, { bucket: bucket.trim(), prefix: prefix.trim(), region: region.trim() }), onSuccess: invalidate });
  const submit = (e: FormEvent) => { e.preventDefault(); save.mutate(); };
  if (!operator) return null;
  return (
    <form className={styles.setup} onSubmit={submit}>
      <label><span>S3 bucket</span><input className={shared.field} value={bucket} required onChange={e => setBucket(e.target.value)} /></label>
      <label><span>Folder (optional)</span><input className={shared.field} value={prefix} onChange={e => setPrefix(e.target.value)} /></label>
      <label><span>Region</span><input className={shared.field} value={region} required placeholder="eu-west-1" onChange={e => setRegion(e.target.value)} /></label>
      <button type="submit" className={`${shared.btn} ${shared.btnPrimary}`} disabled={save.isPending}>{a.aws?.bucket ? "Save and read" : "Save and read the export"}</button>
      {save.isError && <p className={`${shared.alert} ${styles.note}`} data-tone="bad" role="alert">{failure(save.error)}</p>}
    </form>
  );
}

/** Stops reading an export that is wrong or unwanted. */
function RemoveSource({ a }: { a: SpendAccount }) {
  const invalidate = useInvalidateSpend();
  const [asking, setAsking] = useState(false);
  const remove = useMutation({ mutationFn: () => removeSource(a.id), onSuccess: invalidate });
  if (!asking) return <button type="button" className={`${shared.btn} ${shared.btnSm} ${shared.btnGhost}`} onClick={() => setAsking(true)}>Remove export</button>;
  return (
    <div className={styles.setup} role="group" aria-label="Remove the export">
      <p className={styles.note}>OmniKrux stops reading this export and forgets the spend it read. The export stays in your bucket.</p>
      <button type="button" className={`${shared.btn} ${shared.btnPrimary}`} autoFocus disabled={remove.isPending} onClick={() => remove.mutate()}>Remove</button>
      <button type="button" className={shared.btn} disabled={remove.isPending} onClick={() => setAsking(false)}>Keep it</button>
      {remove.isError && <p className={`${shared.alert} ${styles.note}`} data-tone="bad" role="alert">{failure(remove.error)}</p>}
    </div>
  );
}

function Account({ a, now }: { a: SpendAccount; now: Date }) {
  const operator = useCan("infra", "operator");
  const tone = a.state === "failed" ? "bad" : a.state === "setup" ? "warn" : undefined;
  const cur = a.currency ?? "USD";
  return (
    <li className={`${shared.island} ${styles.account}`} data-tone={tone} aria-label={a.name}>
      <div className={styles.head}>
        <h3>{a.name} <small className={shared.hint}>{providerOf(a.provider as never).label}</small></h3>
        <span className={shared.hint}>{a.running ? "Reading now…" : a.updated_at && a.state === "ok" ? `Updated ${ago(a.updated_at, now)}` : null}</span>
      </div>
      {a.state === "ok" && <>
        <p className={styles.sums}><span><b>{money(a.last30 ?? 0, cur)}</b>last 30 days</span><span><b>{money(a.month ?? 0, cur)}</b>this month</span></p>
        <div className={styles.tables}>
          {!!a.services?.length && <Table title="Service" rows={a.services} currency={cur} />}
          {!!a.environments?.length && <Table title="Environment" rows={a.environments} currency={cur} />}
        </div>
      </>}
      {a.state === "failed" && <p className={`${shared.alert} ${styles.note}`} data-tone="bad" role="alert"><span><b>Could not read the spend.</b> {a.message} {a.fix}</span></p>}
      {a.state === "waiting" && <p className={shared.hint}>{a.running ? "Reading the billing data…" : "Not read yet. Press Refresh."}</p>}
      {(a.state === "unavailable") && <p className={styles.note}>{a.message}</p>}
      {a.state === "setup" && <><p className={styles.how}>{a.message} {a.fix}</p><Source a={a} /></>}
      {a.state === "failed" && a.aws && <Source a={a} />}
      {a.aws?.bucket && operator && <RemoveSource a={a} />}
    </li>
  );
}

/** `#/infra/spend`: what each account really spent, from its own billing data. */
export default function Spend() {
  const operator = useCan("infra", "operator");
  const now = useNow(30_000);
  const q = useSpend();
  const invalidate = useInvalidateSpend();
  const refresh = useMutation({ mutationFn: refreshSpend, onSuccess: invalidate });
  const d = q.data;
  const busy = refresh.isPending || !!d?.running;
  return (
    <div className={styles.page}>
      <div className={styles.bar}>
        <h2 className={styles.heading}>Spend</h2>
        {operator && <button type="button" className={shared.btn} aria-disabled={busy} onClick={() => { if (!busy) refresh.mutate(); }}>{busy ? "Reading…" : "Refresh"}</button>}
      </div>
      <p className={`${shared.hint} ${styles.note}`}>What your clouds billed you, read from their own billing data: Azure Cost Management, Oracle's Usage API and the cost export in your own AWS bucket. Last 30 days and this month so far. It is read once a day, never from a paid API.</p>
      {q.isPending && <Skeleton what="the spend" />}
      {q.isError && <Failed error={q.error} kept={!!d} retry={() => void q.refetch()} />}
      {refresh.isError && <p className={shared.alert} data-tone="bad" role="alert">{failure(refresh.error)}</p>}
      {d && !q.isError && <>
        {d.totals.length > 0 && <ul className={`${shared.plain} ${styles.totals}`} aria-label="Totals">
          {d.totals.map(t => <li key={t.currency} className={`${shared.island} ${styles.total}`}>
            <span className={styles.big}>{money(t.last30, t.currency)}</span><small>last 30 days, {t.currency}</small>
            <small>{money(t.month, t.currency)} this month</small>
          </li>)}
        </ul>}
        {d.accounts.length === 0 ? <p className={`${shared.island} ${styles.total}`}>No cloud accounts yet.</p>
          : <ul className={`${shared.plain} ${styles.tables}`} style={{ gridTemplateColumns: "1fr" }} aria-label="Accounts">{d.accounts.map(a => <Account key={a.id} a={a} now={now} />)}</ul>}
      </>}
    </div>
  );
}
