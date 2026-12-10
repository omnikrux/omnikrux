import { failure } from "../../api/http";
import shared from "../Infra.module.css";
import { useFindings, useGrade } from "./api";
import { Seal } from "./parts";
import styles from "./Grade.module.css";

const TONE = { high: "bad", medium: "warn", low: undefined } as const;

/** The Inspector's Grade section: this resource's score and what is open on it. */
export default function GradeSection({ id }: { id: string }) {
  const grade = useGrade({ resource: id });
  const open = useFindings({ resource: id, status: "open" });
  const g = grade.data;
  const error = grade.error ?? open.error;
  return (
    <section className={shared.sect}>
      <h3>Grade</h3>
      {(grade.isPending || open.isPending) && !error && <p className={shared.hint} role="status">Loading the grade…</p>}
      {error && <p className={shared.alert} data-tone="warn" role="alert"><span>Could not read the grade. {failure(error)}</span><button type="button" className={shared.btn} onClick={() => { void grade.refetch(); void open.refetch(); }}>Try again</button></p>}
      {g && open.data && (
        <>
          <p className={styles.mine}><Seal size="sm" score={g.score} letter={g.letter} />
            {!g.graded_at ? "Not graded yet" : g.score === null ? "Not graded: no rule could check this resource" : `${g.score} of 100`}
            {g.not_checked > 0 && <small className={shared.hint}>{g.not_checked} not checked</small>}
          </p>
          <ul className={shared.plain}>
            {open.data.items.map(f => (
              <li key={f.id} className={styles.line}>
                <span className={shared.badge} data-tone={TONE[f.severity]}>{f.severity}</span>
                <span><b>{f.title}</b><small>{f.fix}</small></span>
              </li>
            ))}
          </ul>
          {g.score !== null && open.data.total === 0 && <p className={shared.hint}>No open findings.</p>}
          <a className={styles.go} href="#/infra/grade">Open the Grade page</a>
        </>
      )}
    </section>
  );
}
