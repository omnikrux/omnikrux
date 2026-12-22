import type { ReactNode } from "react";
import { Coverage, type Gap } from "../design/Coverage";
import { SEVERITIES, type Counts, type Finding, type RepoScore, type ScanView } from "./model";
import { Empty, Head, Mix, Score, Sev, grade, where } from "./parts";
import s from "./Secops.module.css";

type Props = {
  connected: boolean; scan: ScanView; findings: Finding[]; repos: RepoScore[];
  onOpen: (id: string) => void; onConnect?: () => void; onSeeAreas: () => void;
  top?: ReactNode; // Fix first, above everything else
  sources?: { total: number; gaps: Gap[] }; // undefined until known: nothing reads as clean without it
};

const sentence = (scan: ScanView) =>
  scan.state === "running" ? "A scan is running." : scan.failed ? `The last scan failed. ${scan.failed} Press Scan now to try again.` : scan.last ? `Last scan ${scan.last}.` : "Not scanned yet.";

/** The home page: one line summary, the severity mix, one dense table, repo scores beside it. */
export function Briefing({ connected, scan, findings, repos, onOpen, onConnect, onSeeAreas, top, sources }: Props) {
  if (!connected)
    return (
      <>
        <Head title="Security briefing" />
        {sources && <Coverage total={sources.total} noun="source" gaps={sources.gaps} />}
        {top}
        <Empty title="No platform connected">
          Connect GitHub, GitLab or Azure DevOps and OmniKrux reads your pipeline files and Dockerfiles, then lists what to fix and why.
          <br />{onConnect ? <button className="okx-btn okx-btn--primary" onClick={onConnect}>Connect a platform</button> : "An admin connects the platforms."}
        </Empty>
      </>
    );
  const counts = Object.fromEntries(SEVERITIES.map(k => [k, findings.filter(f => f.severity === k).length])) as Counts;
  const scored = [...repos].sort((a, b) => (a.score ?? -1) - (b.score ?? -1));
  const clean = !!sources && sources.total > 0 && sources.gaps.length === 0;
  return (
    <>
      <Head title="Security briefing">
        {findings.length} open {findings.length === 1 ? "finding" : "findings"}. {sentence(scan)}
      </Head>
      {sources && <Coverage total={sources.total} noun="source" gaps={sources.gaps} when={scan.state === "idle" ? scan.last : null} />}
      {top}
      {findings.length > 0 && <Mix counts={counts} />}
      <div className={s.cols}>
        {findings.length === 0 ? (
          <Empty title={scan.state === "idle" && scan.failed ? "The last scan failed" : scan.state === "running" ? "Reading your repos" : scan.state === "idle" && !scan.last ? "Waiting for the first scan" : clean ? "Nothing open" : "Nothing found in what was read"}>
            {scan.state === "idle" && scan.failed ? `${scan.failed} Press Scan now to try again.` : scan.state === "running" ? "Findings show up here as each repo is read." : scan.state === "idle" && !scan.last ? "Press Scan now to read the connected repos." : "The last scan found nothing to fix in the repos it could read."}
          </Empty>
        ) : (
          <FindingsTable findings={findings} onOpen={onOpen} />
        )}
        <div>
          <div className={s.box}>
            <h3>Repository scores</h3>
            {scored.length === 0 && <p className={s.tiny}>No repo read yet.</p>}
            {scored.map(r => (
              <div className={s.rl} key={r.id}>
                <span>{r.name}{r.partly && <span className={s.partly}> Partly checked</span>}</span>
                <Score n={r.score} />
                {r.score !== null && <div className={s.bar}><span style={{ width: `${r.score}%`, background: `var(--okx-${{ good: "success", mid: "warning", bad: "danger", none: "text-faint" }[grade(r.score)]})` }} /></div>}
              </div>
            ))}
          </div>
          <div className={`${s.box} ${s.dashed}`}>
            <h3>Not set up yet</h3>
            <p className={s.tiny}>Clusters, Exposure and Identity add their own findings here once connected.</p>
            <button className="okx-btn okx-btn--sm" onClick={onSeeAreas}>See what is missing</button>
          </div>
        </div>
      </div>
    </>
  );
}

/** The dense table: worst first, a row opens the finding. */
export function FindingsTable({ findings, onOpen }: { findings: Finding[]; onOpen: (id: string) => void }) {
  const worst = [...findings].sort((a, b) => SEVERITIES.indexOf(a.severity) - SEVERITIES.indexOf(b.severity));
  return (
    <div className={s.tablewrap}>
            <table className={s.tbl}>
              <thead><tr><th>Severity</th><th>Finding</th><th className={s.hm}>Where</th><th>Status</th><th className={s.hm}>Open for</th></tr></thead>
              <tbody>
                {worst.map(f => (
                  <tr key={f.id} onClick={() => onOpen(f.id)}>
                    <td><Sev v={f.severity} /></td>
                    <td>
                      <button className={s.link} onClick={e => { e.stopPropagation(); onOpen(f.id); }}>{f.title}</button>
                      <span className={s.file}>{where(f.path, f.line)}</span>
                    </td>
                    <td className={s.hm}>{f.repo}</td>
                    <td>{f.status[0].toUpperCase() + f.status.slice(1)}</td>
                    <td className={`${s.hm} ${s.age}`}>{f.openFor}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
  );
}
