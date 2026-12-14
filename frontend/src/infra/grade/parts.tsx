import { useState, type CSSProperties } from "react";
import { failure } from "../../api/http";
import { useCanChange } from "../roles";
import { openPlan } from "../code/api";
import shared from "../Infra.module.css";
import { fix, useGrade, type Score, type Severity } from "./api";
import styles from "./Grade.module.css";

export const SEVERITY_TONE: Record<Severity, string | undefined> = { high: "bad", medium: "warn", low: undefined };
const TONE = { A: "ok", B: "ok", C: "warn", D: "bad", F: "bad" } as const;

/** The grade as a seal: the letter inside a ring filled as far as the score. */
export function Seal({ score, letter, size = "md" }: Score & { size?: "sm" | "md" | "lg" }) {
  return (
    <span className={styles.seal} data-size={size} data-tone={letter ? TONE[letter] : undefined} role="img"
      aria-label={letter ? `Grade ${letter}` : "Not graded"} style={{ "--score": score ?? 0 } as CSSProperties}>
      <b aria-hidden="true">{letter ?? "?"}</b>
    </span>
  );
}

/** Makes the plan that fixes a finding, in the resource's own state. Nothing changes until it is applied. */
export function FixButton({ id, title, environment, service }: { id: string; title: string; environment?: string | null; service?: string | null }) {
  const operator = useCanChange(environment ? { id: environment, service: service ?? "" } : undefined);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const go = () => {
    setBusy(true);
    setError(null);
    fix(id).then(r => openPlan(r.environment_id, r.plan.id), err => setError(failure(err))).finally(() => setBusy(false));
  };
  if (!operator) return null;
  return (
    <>
      <button type="button" className={`${shared.btn} ${shared.btnSm} ${shared.btnPrimary}`} aria-label={`Fix: ${title}`} disabled={busy} onClick={go}>{busy ? "Planning…" : "Fix"}</button>
      {error && <span className={shared.alert} data-tone="bad" role="alert">{error}</span>}
    </>
  );
}

/** The account letter on Overview. Nothing until a real answer says there is a grade. */
export function GradeLink() {
  const g = useGrade().data;
  if (!g?.graded_at) return null;
  return (
    <a className={styles.chip} href="#/infra/grade">
      <Seal size="sm" score={g.score} letter={g.letter} />
      <span>{g.letter ? `Grade ${g.score} of 100` : g.tags_only ? "Grade: only tag rules apply" : "Not graded"}</span>
    </a>
  );
}
