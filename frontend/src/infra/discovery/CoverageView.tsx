import { useState } from "react";
import { CopyButton } from "../../features/inspector/CopyButton";
import { useCoverage, type CoverageAccount } from "./api";
import { Failed, num, plural, ReadAt, regionLabel, Skeleton } from "./parts";
import base from "../Infra.module.css";
import styles from "./Discovery.module.css";

const STATUS = { read: ["Read", "ok"], denied: ["Denied", "bad"], failed: ["Failed", "bad"], not_enabled: ["Not enabled", "warn"] } as const;
const ORDER = { denied: 0, failed: 1, not_enabled: 2, read: 3 };

const nextText = (iso: string | null, now: Date) => {
  if (!iso) return "No next scan planned";
  const min = Math.round((new Date(iso).getTime() - now.getTime()) / 60_000);
  return min <= 0 ? "Next scan is due now" : `Next scan in ${min} min`;
};

function One({ a, now }: { a: CoverageAccount; now: Date }) {
  const [only, setOnly] = useState(false);
  const count = (s: string) => a.services.filter(x => x.status === s).length;
  const rows = a.services.filter(s => !only || s.status !== "read").sort((x, y) => ORDER[x.status] - ORDER[y.status] || x.service.localeCompare(y.service) || regionLabel(x.region).localeCompare(regionLabel(y.region)));
  const off = a.regions.filter(r => !r.enabled);
  return (
    <section className={styles.account} aria-label={`Coverage of ${a.name}`}>
      <div className={styles.head}>
        <h2>{a.name}</h2>
        <ReadAt at={a.read_at} now={now} />
        <span className={base.hint}>{nextText(a.next_scan_at, now)}</span>
      </div>
      <p className={styles.totals}>
        <b>{num(count("read"))}</b> reads worked, <b>{num(count("denied"))}</b> denied, <b>{num(count("failed"))}</b> failed
        <button type="button" className="okx-chip" aria-pressed={only} onClick={() => setOnly(o => !o)}>Only what was not read</button>
      </p>
      {off.length > 0 && <p className={base.hint}>{plural(off.length, "region")} not enabled in this account, so not read: {off.map(r => r.region).join(", ")}.</p>}
      {a.services.length === 0 ? <p className={base.hint}>No scan has finished for this account yet.</p> : rows.length === 0 ? <p className={base.hint}>Everything was read.</p> : (
        <div className={`${base.island} ${styles.wrapTable}`}>
          <table className={styles.tbl}>
            <thead><tr><th scope="col">Service</th><th scope="col">Region</th><th scope="col">Status</th><th scope="col">Found</th><th scope="col">What is missing</th></tr></thead>
            <tbody>
              {rows.map(s => (
                <tr key={`${s.service} ${s.region}`} data-tone={s.status === "denied" || s.status === "failed" ? "bad" : undefined}>
                  <th scope="row">{s.service}</th>
                  <td>{regionLabel(s.region)}</td>
                  <td><span className={base.badge} data-tone={STATUS[s.status][1]}>{STATUS[s.status][0]}</span></td>
                  <td>{s.status === "read" ? num(s.count ?? 0) : ""}</td>
                  <td className={styles.missing}>
                    {s.action && <><span>Allow </span><code>{s.action}</code> <CopyButton text={s.action} className={styles.copy} /></>}
                    {s.message && <span className={base.hint}> {s.message}</span>}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </section>
  );
}

export default function CoverageView({ now }: { now: Date }) {
  const q = useCoverage("");
  return (
    <div className={styles.page}>
      {q.isPending && <Skeleton what="the coverage" />}
      {q.isError && <Failed error={q.error} kept={!!q.data} retry={() => void q.refetch()} />}
      {q.data?.accounts.length === 0 && <p className={base.hint}>No account has been scanned yet.</p>}
      {q.data?.accounts.map(a => <One key={a.id} a={a} now={now} />)}
    </div>
  );
}
