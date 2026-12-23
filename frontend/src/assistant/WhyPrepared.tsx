import { useId } from "react";
import { ago } from "../features/shell/NoticeBell";
import s from "./WhyPrepared.module.css";

/** A tool the Assistant read before it prepared a change, and when. */
export interface ReadSource {
  name: string;
  read_at: string;
}

/**
 * The review sheet's `origin` section for a change the Assistant prepared: why (one or two lines),
 * what it read and when, and a warning when the plan made now differs from the one it prepared.
 * Lives in the Assistant's own chunk; the sheet only holds the slot.
 */
export function WhyPrepared({ why, sources, changed, now = Date.now() }: { why: readonly string[]; sources: readonly ReadSource[]; changed: boolean; now?: number }) {
  const id = useId();
  return (
    <section className={s.why} aria-labelledby={id}>
      <h3 id={id} className={s.head}>
        Why the OmniKrux assistant prepared it
      </h3>
      {changed && <p className={s.changed}>This changed since it was prepared. Read the changes again before you apply.</p>}
      {why.map((line, i) => (
        <p key={i}>{line}</p>
      ))}
      {sources.length > 0 && (
        <p className={s.read}>
          Read from{" "}
          {sources.map((src, i) => (
            <span key={`${src.name}-${i}`}>
              {i > 0 && ", "}
              {src.name} <time dateTime={src.read_at}>{ago(src.read_at, now)}</time>
            </span>
          ))}
        </p>
      )}
    </section>
  );
}
