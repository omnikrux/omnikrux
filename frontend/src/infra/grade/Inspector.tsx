import { Failed } from "../discovery/parts";
import shared from "../Infra.module.css";
import { useFindings, useGrade } from "./api";
import { FixButton, Seal, SEVERITY_TONE } from "./parts";
import styles from "./Grade.module.css";

/** The Inspector's Grade section: this resource's score and what is open on it. */
export default function GradeSection({ id, cloudMade, onClose }: { id: string; cloudMade?: boolean; onClose(): void }) {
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
            {cloudMade ? "Made by the cloud, not graded" : !g.graded_at ? "Not graded yet" : g.score !== null ? `${g.score} of 100`
              : g.tags_only ? "Only tag rules apply to this, so it has no score" : "Not graded: no rule could run on this resource"}
          </p>
          {g.not_checked_why.length > 0 && (
            <ul className={`${shared.plain} ${shared.hint}`} aria-label="Rules not run">
              {g.not_checked_why.map((w, n) => <li key={n}>Not run: {w.title}. {w.reason}</li>)}
            </ul>
          )}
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
