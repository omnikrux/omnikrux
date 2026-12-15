import type { ReactNode } from "react";
import { SEVERITIES, type Counts, type Severity } from "./model";
import s from "./Secops.module.css";

export const SEV_COLOR: Record<Severity, string> = { critical: "var(--sev-c)", high: "var(--sev-h)", medium: "var(--sev-m)", low: "var(--sev-l)" };

export function Sev({ v }: { v: Severity }) {
  return <span className={s.sev} data-s={v}><i />{v[0].toUpperCase() + v.slice(1)}</span>;
}

/** Score 0 to 100; null means the repo was never fully read, so no number is made up. */
export const grade = (n: number | null) => (n === null ? "none" : n >= 80 ? "good" : n >= 65 ? "mid" : "bad");
export function Score({ n }: { n: number | null }) {
  return <span className={s.score} data-g={grade(n)}>{n === null ? "Not scored" : n}</span>;
}

export function Mix({ counts }: { counts: Counts }) {
  const total = SEVERITIES.reduce((a, k) => a + counts[k], 0);
  return (
    <>
      <div className={s.mix} role="img" aria-label={`Open findings by severity: ${SEVERITIES.map(k => `${counts[k]} ${k}`).join(", ")}`}>
        {SEVERITIES.filter(k => counts[k]).map(k => <span key={k} style={{ width: `${(counts[k] / total) * 100}%`, background: SEV_COLOR[k] }} />)}
      </div>
      <div className={s.leg}>
        {SEVERITIES.map(k => <span key={k} className={s.sev} data-s={k} style={{ fontWeight: 500 }}><i /><b>{counts[k]}</b>{k}</span>)}
      </div>
    </>
  );
}

export function Empty({ title, children }: { title: string; children: ReactNode }) {
  return <div className={s.empty}><b>{title}</b>{children}</div>;
}

export function Head({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className={s.sh}><div><h2>{title}</h2>{children && <p>{children}</p>}</div><span className={s.grow} />{action}</div>;
}

export const where = (path: string, line: number | null) => (line ? `${path}:${line}` : path);
