import { useState } from "react";
import { useNow } from "../../hooks/useNow";
import { failure } from "../../api/http";
import { ago, type Account } from "../api";
import { missedReads, useCoverage, useScan, type Scan, type StepStatus } from "./api";
import { Failed, num, regionLabel, Skeleton, useRescan } from "./parts";
import { useCan } from "../../api/useCan";
import base from "../Infra.module.css";
import styles from "./Discovery.module.css";

export const STEP: Record<StepStatus, string> = { waiting: "Waiting", reading: "Reading", done: "Done", denied: "Denied", not_enabled: "Not enabled", failed: "Failed" };
const FINISHED: StepStatus[] = ["done", "denied", "not_enabled", "failed"];
const clock = (s: number) => `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;

function Live({ scan }: { scan: Scan }) {
  const now = useNow(1000);
  const { steps } = scan;
  const finished = steps.filter(s => FINISHED.includes(s.status)).length;
  const found = steps.reduce((n, s) => n + (s.count ?? 0), 0);
  const refused = steps.filter(s => s.status === "denied" || s.status === "failed").length;
  const regions = [...new Set(steps.map(s => s.region))];
  const elapsed = scan.started_at ? Math.max(0, Math.round(((scan.finished_at ? new Date(scan.finished_at) : now).getTime() - new Date(scan.started_at).getTime()) / 1000)) : null;
  const percent = steps.length ? Math.round((finished / steps.length) * 100) : 0;
  return (
    <>
      <div className={styles.prog} role="progressbar" aria-label="Scan progress" aria-valuenow={percent} aria-valuemin={0} aria-valuemax={100}><b style={{ width: `${percent}%` }} /></div>
      {!scan.running && refused > 0 && refused === steps.filter(s => s.status !== "not_enabled").length && <p className={base.alert} data-tone="bad" role="alert"><span>Nothing was read: every read was denied or failed.</span></p>}
      <dl className={styles.nums}>
        <div><dt>resources found{scan.running ? " so far" : ""}</dt><dd>{num(found)}</dd></div>
        <div><dt>reads finished</dt><dd>{num(finished)} of {num(steps.length)}</dd></div>
        <div><dt>denied or failed</dt><dd>{num(refused)}</dd></div>
        <div><dt>not enabled</dt><dd>{num(steps.filter(s => s.status === "not_enabled").length)}</dd></div>
        {elapsed !== null && <div><dt>{scan.running ? "elapsed" : "it took"}</dt><dd>{clock(elapsed)}</dd></div>}
      </dl>
      <div className={styles.regions}>
        {regions.map(region => {
          const mine = steps.filter(s => s.region === region);
          const state = mine.every(s => s.status === "not_enabled") ? "off" : mine.some(s => s.status === "reading") ? "reading" : mine.every(s => FINISHED.includes(s.status)) ? "done" : "waiting";
          return (
            <section key={region ?? "global"} className={`${base.island} ${styles.region}`} data-state={state} aria-label={`Region ${regionLabel(region)}`}>
              <h2>{regionLabel(region)} <em>{state === "off" ? "not enabled" : num(mine.reduce((n, s) => n + (s.count ?? 0), 0))}</em></h2>
              {state !== "off" && (
                <ul className={base.plain}>
                  {mine.map(s => (
                    <li key={s.service} data-status={s.status}>
                      <span>{s.service}</span>
                      <span>{s.status === "done" ? num(s.count ?? 0) : STEP[s.status]}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>
          );
        })}
      </div>
    </>
  );
}

function AccountScan({ account, now }: { account: Account; now: Date }) {
  const q = useScan(account.id);
  const scan = q.data;
  const missed = missedReads(useCoverage("").data?.accounts.find(c => c.id === account.id));
  const first = !account.updated_at;
  return (
    <section aria-label={`Scan of ${account.name}`}>
      <div className={styles.head}>
        <h2>{scan?.running && first ? `First scan of ${account.name}` : `Scan of ${account.name}`}</h2>
        {scan?.running && <span className={base.spin} aria-hidden="true" />}
        {scan && !scan.running && <span className={base.hint} role="status">{scan.finished_at ? `Finished ${ago(scan.finished_at, now)}${missed > 0 ? `, ${missed} ${missed === 1 ? "read" : "reads"} failed` : ""}` : "No scan has run yet"}</span>}
      </div>
      {scan?.running && <p className={base.hint}>Reads only: nothing is created, changed or turned on in the account. You can leave this page, the scan goes on.</p>}
      {account.state === "failed" && account.error && <p className={base.alert} data-tone="bad" role="alert"><span>{account.error.message}{account.updated_at ? ` The inventory still shows what was read ${ago(account.updated_at, now)}.` : ""}</span></p>}
      {q.isPending && <Skeleton what="the scan" />}
      {q.isError && <Failed error={q.error} kept={!!scan} retry={() => void q.refetch()} />}
      {scan && scan.steps.length > 0 && <Live scan={scan} />}
    </section>
  );
}

/** One account at a time: the first one still being scanned for the first time, kept until the user picks another. */
export default function ScanView({ accounts, now }: { accounts: Account[]; now: Date }) {
  // Chosen once, so a scan that ends stays on screen.
  const [chosen, setChosen] = useState(() => (accounts.find(a => a.state === "syncing" && !a.updated_at) ?? accounts.find(a => a.state === "syncing") ?? accounts[0])?.id);
  const account = accounts.find(a => a.id === chosen) ?? accounts[0];
  const job = useRescan();
  const operator = useCan("infra", "operator");
  if (!account) return <p className={base.hint}>No account to scan yet.</p>;
  return (
    <div className={styles.page}>
      <div className={styles.tools}>
        {accounts.length > 1 && (
          <select className={styles.select} aria-label="Account" value={account.id} onChange={e => setChosen(e.target.value)}>
            {accounts.map(a => <option key={a.id} value={a.id}>{a.name}{a.state === "syncing" ? ", scan running" : ""}</option>)}
          </select>
        )}
        {operator && <button type="button" className={base.btn} aria-disabled={account.state === "syncing" || job.isPending} onClick={() => { if (account.state !== "syncing" && !job.isPending) job.mutate(account.id); }}>Scan again</button>}
        <a className={`${base.btn} ${base.push}`} href="#/infra/inventory">Open the inventory</a>
      </div>
      {job.isError && <p className={base.alert} data-tone="bad" role="alert"><span>{failure(job.error)}</span></p>}
      <AccountScan key={account.id} account={account} now={now} />
    </div>
  );
}
