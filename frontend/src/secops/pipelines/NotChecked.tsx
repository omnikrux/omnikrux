import { PLATFORM_NAME, type Gap } from "./api";
import s from "./Pipelines.module.css";

// What a scan could not read, and the right the token needs. Never a pass.
export function NotChecked({ gaps }: { gaps: Gap[] }) {
  return (
    <section className={s.island} aria-labelledby="nc-h">
      <h2 id="nc-h">Not checked</h2>
      {gaps.length === 0 ? <p className={s.muted}>Everything the scans asked for was read.</p> : (
        <ul className={s.list}>
          {gaps.map((g, i) => (
            <li key={`${g.connection_id}-${g.repo?.id ?? g.org}-${g.field}-${i}`}>
              <strong>{g.repo?.full_name ?? g.org ?? PLATFORM_NAME[g.platform]}</strong>
              <span className={s.sub}>{g.field}</span>
              <span className={s.need}>Add: {g.need}</span>
            </li>
          ))}
        </ul>
      )}
    </section>
  );
}
