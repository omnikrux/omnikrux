import { Fragment, useEffect, useLayoutEffect, useRef, type ReactNode } from "react";
import styles from "./Code.module.css";

/**
 * A plain editor with line numbers. A note goes under its line (from 0), which splits the text into one
 * textarea per stretch, so a conflict sits in the file where it happens. The whole thing scrolls as one.
 */
export default function CodeText({ text, label, readOnly, notes = [], marked, onChange }: {
  text: string; label: string; readOnly?: boolean; notes?: { key: string; line: number; node: ReactNode }[]; marked?: number; onChange?(text: string): void;
}) {
  const root = useRef<HTMLDivElement>(null);
  // Where typing left the cursor in the whole text: a new line can move it into another stretch.
  const caret = useRef<number | null>(null);
  useLayoutEffect(() => {
    const at = caret.current;
    caret.current = null;
    if (at === null || !root.current) return;
    const area = [...root.current.querySelectorAll("textarea")].reverse().find(a => Number(a.dataset.at) <= at);
    if (!area) return;
    const inside = at - Number(area.dataset.at);
    if (document.activeElement !== area) area.focus();
    if (area.selectionStart !== inside) area.setSelectionRange(inside, inside);
  });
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
  const offset = (line: number) => lines.slice(0, line).reduce((n, l) => n + l.length + 1, 0);
  return (
    <div className={styles.text} ref={root}>
      {parts.map(p => (
        <Fragment key={p.key}>
          {p.to > p.from && (
            <div className={styles.stretch}>
              <div className={styles.gutter} aria-hidden="true">
                {lines.slice(p.from, p.to).map((_, n) => <span key={n} data-marked={marked === p.from + n + 1 || undefined}>{p.from + n + 1}</span>)}
              </div>
              <textarea aria-label={parts.length > 1 ? `${label}, lines ${p.from + 1} to ${p.to}` : label} value={lines.slice(p.from, p.to).join("\n")} rows={p.to - p.from} wrap="off" spellCheck={false} autoCapitalize="off" autoComplete="off" readOnly={readOnly} data-at={offset(p.from)}
                style={{ minWidth: `${width + 4}ch` }}
                onChange={e => {
                  if (parts.length > 1) caret.current = offset(p.from) + e.target.selectionStart;
                  onChange?.([...lines.slice(0, p.from), e.target.value, ...lines.slice(p.to)].join("\n"));
                }} />
            </div>
          )}
          {p.note}
        </Fragment>
      ))}
    </div>
  );
}
