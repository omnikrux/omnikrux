import { Fragment, useEffect, useRef, type KeyboardEvent, type ReactNode } from "react";
import styles from "./Code.module.css";

/**
 * A plain editor with line numbers. A note goes under its line (from 0), which splits the text into one
 * textarea per stretch, so a conflict sits in the file where it happens. The whole thing scrolls as one.
 */
export default function CodeText({ text, label, readOnly, notes = [], marked, onChange, onPlan }: {
  text: string; label: string; readOnly?: boolean; notes?: { key: string; line: number; node: ReactNode }[]; marked?: number; onChange?(text: string): void; onPlan?(): void;
}) {
  const root = useRef<HTMLDivElement>(null);
  useEffect(() => { if (marked) root.current?.querySelector("[data-marked]")?.scrollIntoView?.({ block: "center" }); }, [marked]);
  const lines = text.split("\n");
  const width = lines.reduce((n, l) => Math.max(n, l.length), 0);
  const parts: { key: string; from: number; to: number; note?: ReactNode }[] = [];
  let from = 0;
  for (const n of [...notes].sort((a, b) => a.line - b.line)) {
    const to = Math.max(from, Math.min(n.line + 1, lines.length));
    parts.push({ key: n.key, from, to, note: n.node });
    from = to;
  }
  if (from < lines.length || !parts.length) parts.push({ key: "rest", from, to: lines.length });
  const keys = (e: KeyboardEvent) => { if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "s") { e.preventDefault(); onPlan?.(); } };
  return (
    <div className={styles.text} ref={root} onKeyDown={keys}>
      {parts.map(p => (
        <Fragment key={p.key}>
          {p.to > p.from && (
            <div className={styles.stretch}>
              <div className={styles.gutter} aria-hidden="true">
                {lines.slice(p.from, p.to).map((_, n) => <span key={n} data-marked={marked === p.from + n + 1 || undefined}>{p.from + n + 1}</span>)}
              </div>
              <textarea aria-label={parts.length > 1 ? `${label}, lines ${p.from + 1} to ${p.to}` : label} value={lines.slice(p.from, p.to).join("\n")} rows={p.to - p.from} wrap="off" spellCheck={false} autoCapitalize="off" autoComplete="off" readOnly={readOnly}
                style={{ minWidth: `${width + 4}ch` }}
                onChange={e => onChange?.([...lines.slice(0, p.from), e.target.value, ...lines.slice(p.to)].join("\n"))} />
            </div>
          )}
          {p.note}
        </Fragment>
      ))}
    </div>
  );
}
