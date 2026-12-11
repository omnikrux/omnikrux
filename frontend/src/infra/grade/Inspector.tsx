import { Failed } from "../discovery/parts";
import shared from "../Infra.module.css";
import { useFindings, useGrade } from "./api";
import { FixButton, Seal, SEVERITY_TONE } from "./parts";
import styles from "./Grade.module.css";

/** The Inspector's Grade section: this resource's score and what is open on it. */
export default function GradeSection({ id, onClose }: { id: string; onClose(): void }) {
  const grade = useGrade({ resource: id });
  const open = useFindings({ resource: id, status: "open" });
  const g = grade.data;
  const error = grade.error ?? open.error;
  return (
    <section className={shared.sect}>
      <h3>Grade</h3>
      {(grade.isPending || open.isPending) && !error && <p className={shared.hint} role="status">Loading the grade…</p>}
      {error && <Failed error={error} kept={!!(g && open.data)} retry={() => { void grade.refetch(); void open.refetch(); }} />}
      {g && open.data && (
        <>
          <p className={styles.mine}><Seal size="sm" score={g.score} letter={g.letter} />
            {!g.graded_at ? "Not graded yet" : g.score === null ? "Not graded: no rule could run on this resource" : `${g.score} of 100`}
            {g.not_checked > 0 && <small className={shared.hint}>{g.not_checked} {g.not_checked === 1 ? "rule" : "rules"} not run</small>}
          </p>
          <ul className={shared.plain}>
            {open.data.items.map(f => (
              <li key={f.id} className={styles.line}>
                <span className={shared.badge} data-tone={SEVERITY_TONE[f.severity]}>{f.severity}</span>
                <span><b>{f.title}</b><small>{f.fix}</small>{f.fixable && <FixButton id={f.id} title={f.title} environment={f.environment_id} service={f.environment_service} />}</span>
              </li>
            ))}
          </ul>
          {g.score !== null && open.data.total === 0 && <p className={shared.hint}>No open findings.</p>}
          <a className={styles.go} href="#/infra/grade" onClick={onClose}>Open the Grade page</a>
        </>
      )}
    </section>
  );
}
