import { useState } from "react";
import { SEVERITIES } from "../model";
import { Empty, Head, Sev, where } from "../parts";
import s from "../Secops.module.css";
import i from "../images/Images.module.css";
import { CODE_KINDS, type CodeKind, type CodeRow } from "../images/model";

type Props = { rows: CodeRow[]; gaps?: string[]; cut?: string | null; reposRead: number | null; canFix: boolean; busy: boolean; onOpen: (id: string) => void; onOpenFix: (id: string) => void };

/** Code findings from the connected repos: one table, a kind switch and a repo filter. */
export function CodePage({ rows, gaps = [], cut = null, reposRead, canFix, busy, onOpen, onOpenFix }: Props) {
  const [kind, setKind] = useState<CodeKind | "all">("all");
  const [repo, setRepo] = useState("all");
  const kinds = Object.keys(CODE_KINDS) as CodeKind[];
  const shown = rows.filter(r => kind === "all" || r.kind === kind).filter(r => repo === "all" || r.repo === repo)
    .sort((a, b) => SEVERITIES.indexOf(a.severity) - SEVERITIES.indexOf(b.severity));
  const unchecked = gaps.length > 0 && gaps.length >= (reposRead ?? 0); // every repo has a gap: a 0 would mean "clean"
  const repos = [...new Set(rows.map(r => r.repo))].sort();
  return (
    <>
      <Head title="Code">Findings from the repos that are connected.</Head>
      {reposRead === 0 ? <Empty title="No repo read yet">Connect a code platform and run a scan. Code findings come from the files OmniKrux reads in each repo.</Empty> : (
        <>
          <div className={i.strip}>
            {kinds.map(k => <div key={k}><b>{unchecked ? "Not checked" : rows.filter(r => r.kind === k).length}</b>{CODE_KINDS[k][0]}</div>)}
            <div><b>{reposRead ?? "Not checked"}</b>Repos read</div>
          </div>
          {cut && <p className={s.tiny} role="status">{cut}</p>}
          {gaps.length > 0 && <div className={s.warnnote} role="status"><b>Not checked</b>{gaps.map(g => <span key={g}>{g}</span>)}</div>}
          <div className={i.tools}>
            <div className={s.seg} role="group" aria-label="Kind">
              <button aria-pressed={kind === "all"} onClick={() => setKind("all")}>All</button>
              {kinds.map(k => <button key={k} aria-pressed={kind === k} title={CODE_KINDS[k][1]} onClick={() => setKind(k)}>{CODE_KINDS[k][0]}</button>)}
            </div>
            <span className={i.sep} />
            <select className="okx-select" aria-label="Repo" value={repo} onChange={e => setRepo(e.target.value)}>
              <option value="all">All repos</option>{repos.map(r => <option key={r}>{r}</option>)}
            </select>
          </div>
          {shown.length === 0 ? <Empty title="Nothing here">{rows.length ? "No finding matches this filter." : "The scan found nothing in the files it read."}</Empty> : (
            <div className={s.tablewrap}>
              <table className={s.tbl}>
                <thead><tr><th>Severity</th><th>Finding</th><th className={s.hm}>Kind</th><th>Repo</th><th>Fix</th><th><span className={s.sr}>Action</span></th></tr></thead>
                <tbody>
                  {shown.map(r => (
                    <tr key={r.id} onClick={() => onOpen(r.id)}>
                      <td><Sev v={r.severity} /></td>
                      <td><button className={s.link} onClick={e => { e.stopPropagation(); onOpen(r.id); }}>{r.title}</button>
                        <span className={s.file}>{where(r.path, r.line)}</span><span className={s.file}>{r.check}</span></td>
                      <td className={s.hm}>{CODE_KINDS[r.kind][0]}</td>
                      <td>{r.repo}</td>
                      <td style={{ color: "var(--okx-text-muted)" }}>{r.kind === "config" ? "" : r.fix}</td>
                      <td>{r.fixable ? <button className="okx-btn okx-btn--sm" disabled={!canFix || busy} onClick={e => { e.stopPropagation(); onOpenFix(r.id); }}>Open fix PR</button> : null}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
          <p className={s.tiny}>Dockerfile and pipeline checks are on <a href="#/secops/findings?area=dockerfile">Findings</a>. Git history is not scanned yet. Only the current files are read. Secrets are masked and never stored.</p>
        </>
      )}
    </>
  );
}
