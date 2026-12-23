// One line under a summary: what it could and could not read. A summary with any gap must not say all is well.
import s from "./Coverage.module.css";

export type GapKind = "unreachable" | "failed" | "never" | "partly";
export interface Gap { name: string; kind: GapKind; why?: string | null; n?: number; href?: string; onOpen?(newTab: boolean): void; /** Counted in the line, but not listed: the page says it somewhere else. */ unlisted?: boolean }

const WORDS: Record<GapKind, string> = { unreachable: "unreachable", failed: "could not be read", never: "not read yet", partly: "partly read" };
const MOST_MARKS = 24;
const SHOWN = 6;

export function Coverage({ total, noun, gaps, when, onRetry }: { total: number; noun: string; gaps: Gap[]; when?: string | null; /** Reads again: shown beside the gaps. */ onRetry?: () => void }) {
  if (total === 0) return null;
  const sum = (list: Gap[]) => list.reduce((n, g) => n + (g.n ?? 1), 0); // one line may stand for n sources
  const read = total - sum(gaps.filter((g) => g.kind !== "partly"));
  const item = (g: Gap, i: number) => (
    <li key={`${i}:${g.name}`}>
      {g.href ? <a href={g.href}>{g.name}</a>
        : g.onOpen ? <button type="button" onClick={(e) => g.onOpen!(e.ctrlKey || e.metaKey)}>{g.name}</button>
        : <b>{g.name}</b>}
      <span>{g.why || WORDS[g.kind]}</span>
    </li>
  );
  const listed = gaps.filter((g) => !g.unlisted);
  const counts = (Object.keys(WORDS) as GapKind[])
    .map((k) => [sum(gaps.filter((g) => g.kind === k)), WORDS[k]] as const)
    .filter(([n]) => n > 0);
  return (
    <div className={s.line} data-gaps={gaps.length > 0 || undefined}>
      <p className={s.sum}>
        {total >= 3 && total <= MOST_MARKS && ( /* one or two marks say nothing the words do not */
          <span className={s.marks} aria-hidden="true">
            {Array.from({ length: total }, (_, i) => <i key={i} data-read={i < read || undefined} />)}
          </span>
        )}
        <span role="status">{`${read} of ${total} ${noun}${total === 1 ? "" : "s"} read${counts.map(([n, w]) => `, ${n} ${w}`).join("")}`}</span>
        {when && <span className={s.when}>Last read {when}</span>}
      </p>
      {listed.length > 0 && <ul className={s.gaps}>{listed.slice(0, SHOWN).map(item)}</ul>}
      {gaps.length > 0 && onRetry && <button type="button" className="okx-btn okx-btn--sm" onClick={onRetry}>Try again</button>}
      {listed.length > SHOWN && (
        <details className={s.more}>
          <summary>{`${listed.length - SHOWN} more`}</summary>
          <ul className={s.gaps}>{listed.slice(SHOWN).map(item)}</ul>
        </details>
      )}
    </div>
  );
}
