import type { ReactNode } from "react";
import type { Severity } from "./model";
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

export function Empty({ title, children }: { title: string; children: ReactNode }) {
  return <div className={s.empty}><b>{title}</b>{children}</div>;
}

export function Head({ title, children, action }: { title: string; children?: ReactNode; action?: ReactNode }) {
  return <div className={s.sh}><div><h2>{title}</h2>{children && <p>{children}</p>}</div><span className={s.grow} />{action}</div>;
}

/** Backticks in the rules' texts are for the code view of the fix, never for a person reading the screen. */
export const plain = (t: string) => t.replaceAll("`", "");
export const where = (path: string, line: number | null) => (line ? `${path}:${line}` : path);
