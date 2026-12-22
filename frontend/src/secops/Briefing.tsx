import type { ReactNode } from "react";
import { Coverage, type Gap } from "../design/Coverage";
import { SetupPrompt, Strip, sourceChips, type Setup } from "./Home";
import { SEVERITIES, type Finding, type ScanView } from "./model";
import { Head, Sev, where } from "./parts";
import s from "./Secops.module.css";

type Props = {
  scan: ScanView; admin: boolean;
  findings?: Finding[]; truncated?: boolean; // undefined until read: the tiles show placeholders, never a zero
  top?: ReactNode; // Fix first
  sources?: { total: number; gaps: Gap[] }; setup?: Setup; // undefined until every source answered
};

const sentence = (scan: ScanView) =>
  scan.state === "running" ? "A scan is running." : scan.failed ? `The last scan failed. ${scan.failed} Press Scan now to try again.` : scan.last ? `Last scan ${scan.last}.` : "Not scanned yet.";

/** The home page: the counts and the sources they rest on, what to fix first, at most one setup prompt. */
export function Briefing({ scan, admin, findings, truncated, top, sources, setup }: Props) {
  const chips = sources && setup ? sourceChips(setup, sources.gaps) : undefined;
  return (
    <>
      <Head title="Security briefing">{sources && sentence(scan)}</Head>
      <Strip findings={findings} truncated={truncated} chips={chips} />
      {sources && sources.gaps.length > 0 && <Coverage total={sources.total} noun="source" gaps={sources.gaps} when={scan.state === "idle" ? scan.last : null} />}
      {top}
      {findings && findings.length > 0 && <p className={s.tiny}><a href="#/secops/findings">All {findings.length}{truncated ? "+" : ""} open findings</a></p>}
      {chips && <SetupPrompt chips={chips} admin={admin} />}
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
