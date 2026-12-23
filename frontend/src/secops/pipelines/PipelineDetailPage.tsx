import { duration, percent, PLATFORM_NAME, type PipelineDetail } from "./api";
import { Weeks } from "./PipelinesPage";
import s from "./Pipelines.module.css";

export interface DetailProps {
  data: PipelineDetail;
  onBack: () => void;
  onFinding: (id: string) => void; // S1d's finding view (diff and Open fix PR) opens from here
}

export function PipelineDetailPage({ data: d, onBack, onFinding }: DetailProps) {
  return (
    <div className={s.page}>
      <section className={s.island} aria-labelledby="pd-h">
        <button className={s.back} onClick={onBack}>Back to pipelines</button>
        <h2 id="pd-h">{d.pipeline}</h2>
        <p className={s.sub}>{d.repo.full_name} · {PLATFORM_NAME[d.repo.platform]}</p>
        <dl className={s.facts}>
          <div><dt>Runs</dt><dd>{d.runs}</dd></div>
          <div><dt>Success</dt><dd><Weeks weekly={d.weekly} />{percent(d.success_rate)}</dd></div>
          <div><dt>p50</dt><dd>{duration(d.p50_seconds)}</dd></div>
          <div><dt>p95</dt><dd>{duration(d.p95_seconds)}</dd></div>
          <div><dt>Queue</dt><dd>{duration(d.queue_p50_seconds)}</dd></div>
        </dl>
        <h2>Latest runs</h2>
        <div className={s.wrap}>
          <table className={s.table}>
            <thead><tr><th>Result</th><th>Commit</th><th>Branch</th><th>Started</th><th>Failed jobs</th></tr></thead>
            <tbody>
              {d.latest.map((r) => (
                <tr key={r.id}>
                  <td className={r.status === "success" ? s.ok : r.status === "failure" ? s.failure : ""}>{r.status}</td>
                  <td><code>{r.commit.slice(0, 7)}</code></td><td>{r.branch ?? "-"}</td>
                  <td>{new Date(r.created).toLocaleString()}</td><td>{r.failed_jobs.join(", ") || "-"}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <div className={s.side}>
        <section className={s.island} aria-labelledby="pd-slow">
          <h2 id="pd-slow">Slowest steps</h2>
          {d.slowest_steps.length === 0 ? <p className={s.muted}>No step times were read.</p> : (
            <ul className={s.list}>{d.slowest_steps.map((x) => <li key={`${x.job}/${x.step}`}>{x.job}: {x.step} <strong>{duration(x.p50_seconds)}</strong></li>)}</ul>
          )}
        </section>
        <section className={s.island} aria-labelledby="pd-flaky">
          <h2 id="pd-flaky">Flaky jobs</h2>
          {d.flaky_jobs.length === 0 ? <p className={s.muted}>No job passed on a rerun of the same commit.</p> : (
            <ul className={s.list}>{d.flaky_jobs.map((j) => <li key={j.job}>{j.job}: failed {j.times} {j.times === 1 ? "time" : "times"}</li>)}</ul>
          )}
        </section>
        <section className={s.island} aria-labelledby="pd-find">
          <h2 id="pd-find">Findings from these runs</h2>
          {d.findings.length === 0 ? <p className={s.muted}>None open.</p> : (
            <ul className={s.list}>
              {d.findings.map((f) => (
                <li key={f.id}><span className={`${s.sev} ${s[f.severity]}`}>{f.severity}</span>
                  <button className={s.back} onClick={() => onFinding(f.id)}>{f.title}</button></li>
              ))}
            </ul>
          )}
        </section>
      </div>
    </div>
  );
}
