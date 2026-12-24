import { duration, percent, PLATFORM_NAME, type Gap, type RunFinding, type PipelineList, type PipelineRow, type Platform } from "./api";
import { NotChecked } from "./NotChecked";
import s from "./Pipelines.module.css";

export function Weeks({ weekly }: { weekly: (number | null)[] }) {
  return (
    <span className={s.weeks} aria-hidden="true">
      {weekly.map((w, i) => (
        <i key={i} className={w === null ? s.none : w < 0.8 ? s.bad : ""} style={w === null ? undefined : { height: `${Math.max(w, 0.1) * 100}%` }} />
      ))}
    </span>
  );
}

export interface PipelinesPageProps {
  data: PipelineList;
  days: 30 | 90;
  onDays: (d: 30 | 90) => void;
  gaps: Gap[];
  findings?: (RunFinding & { repo: { full_name: string } | null })[] | null; // null: not read
  onFinding?: (id: string) => void;
  scanning?: boolean;
  onOpen: (row: PipelineRow) => void;
}

// Data comes in as props; the screen holds no numbers of its own.
export function PipelinesPage({ data, days, onDays, gaps, findings = [], onFinding, scanning, onOpen }: PipelinesPageProps) {
  const shown = new Set(data.not_read.map((g) => g.repo.id));
  // This page speaks of run history only; a repo the table already marks "Not read" is not said twice.
  const rest = gaps.filter((g) => g.field === "runs" && !(g.repo && shown.has(g.repo.id)));
  const total = Object.values(data.minutes_by_platform).reduce((a, b) => a + (b ?? 0), 0);
  if (!data.read && data.pipelines.length === 0 && data.not_read.length === 0) {
    return (
      <section className={s.island} aria-labelledby="pl-empty">
        <h2 id="pl-empty">{scanning ? "Reading run history" : "No runs read yet"}</h2>
        <p className={s.muted}>
          {scanning ? "A scan is running. Pipelines show here when it finishes." : "Run a scan to read each repo's pipeline runs of the last 90 days."}{" "}
          Reading runs needs: GitHub, Actions read on the repo; GitLab, Reporter on the project; Azure DevOps, Build read.
        </p>
      </section>
    );
  }
  return (
    <div className={s.page}>
      <section className={s.island} aria-labelledby="pl-h">
        <div className={s.head}>
          <h2 id="pl-h">Pipelines{scanning ? " (scan running)" : ""}</h2>
          <div className={s.switch} role="group" aria-label="Period">
            {([30, 90] as const).map((d) => <button key={d} aria-pressed={days === d} onClick={() => onDays(d)}>{d} days</button>)}
          </div>
        </div>
        {total > 0 && (
          <>
            {Object.keys(data.minutes_by_platform).length > 1 && <div className={s.bar} role="img" aria-label="Minutes by platform">
              {(Object.entries(data.minutes_by_platform) as [Platform, number][]).map(([p, m]) => <span key={p} className={s[p]} style={{ flex: m }} />)}
            </div>}
            <div className={s.legend}>
              {(Object.entries(data.minutes_by_platform) as [Platform, number][]).map(([p, m]) => <span key={p}>{PLATFORM_NAME[p]} {Math.round(m).toLocaleString()} min</span>)}
            </div>
          </>
        )}
        <div className={s.wrap}>
          <table className={s.table} role="table">
            <thead role="rowgroup"><tr role="row">
              <th role="columnheader">Pipeline</th><th role="columnheader" className={s.num}>Runs</th><th role="columnheader">Success</th><th role="columnheader">Flaky jobs</th>
              <th role="columnheader" className={s.num}>p50</th><th role="columnheader" className={s.num}>p95</th><th role="columnheader" className={s.num}>Queue</th><th role="columnheader" className={s.num}>Minutes</th>
            </tr></thead>
            <tbody role="rowgroup">
              {data.pipelines.map((r) => {
                const key = `${r.repo.id}:${r.pipeline}`;
                return (
                  <tr key={key} role="row">
                    <td role="cell">
                      <button className={s.name} onClick={() => onOpen(r)}>{r.pipeline}</button>
                      <span className={s.sub}>{r.repo.full_name} · {PLATFORM_NAME[r.repo.platform]}</span>
                    </td>
                    <td role="cell" className={s.num} data-l="Runs">{r.runs}</td>
                    <td role="cell" data-l="Success"><Weeks weekly={r.weekly} />{percent(r.success_rate)}</td>
                    <td role="cell" data-l="Flaky jobs">{r.flaky_jobs.length === 0 ? "-" : r.flaky_jobs.map((j) => `${j.job} (${j.times})`).join(", ")}</td>
                    <td role="cell" className={s.num} data-l="p50">{duration(r.p50_seconds)}</td>
                    <td role="cell" className={s.num} data-l="p95">{duration(r.p95_seconds)}</td>
                    <td role="cell" className={s.num} data-l="Queue">{duration(r.queue_p50_seconds)}</td>
                    <td role="cell" className={s.num} data-l="Minutes">{Math.round(r.minutes).toLocaleString()}</td>
                  </tr>
                );
              })}
              {data.not_read.map((g) => (
                <tr key={`nr-${g.repo.id}`} className={s.grey} role="row">
                  <td role="cell"><span className={s.name}>{g.repo.full_name}</span><span className={s.sub}>{PLATFORM_NAME[g.repo.platform]}</span></td>
                  <td role="cell" colSpan={7} className={s.need}>Not read. Add: {g.need}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
      <div className={s.side}>
        {rest.length > 0 && <NotChecked gaps={rest} />}
        {findings && <section className={s.island} aria-labelledby="pl-find">
          <h2 id="pl-find">Findings from runs</h2>
          {findings.length === 0 ? <p className={s.muted}>None open.</p> : (
            <ul className={s.list}>{findings.map((f) => (
              <li key={f.id}><span className={`${s.sev} ${s[f.severity]}`}>{f.severity}</span>
                <button className={s.back} onClick={() => onFinding?.(f.id)}>{f.title}</button>
                <span className={s.sub}>{f.repo?.full_name}</span></li>
            ))}</ul>
          )}
        </section>}
      </div>
    </div>
  );
}
