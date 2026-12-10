import type { CSSProperties } from "react";
import { useGrade, type Score, type Severity } from "./api";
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

/** The account letter on Overview. Nothing until a real answer says there is a grade. */
export function GradeLink() {
  const g = useGrade().data;
  if (!g?.graded_at) return null;
  return (
    <a className={styles.chip} href="#/infra/grade">
      <Seal size="sm" score={g.score} letter={g.letter} />
      <span>{g.letter ? `Grade ${g.score} of 100` : "Not graded"}</span>
    </a>
  );
}
