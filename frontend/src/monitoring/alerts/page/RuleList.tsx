// The rule list (A2, left): a listbox of rules under their headings, firing ones pinned on top.
// One row holds the keyboard (roving focus); ↑ ↓ move and show each rule at once, Home and End
// jump, Enter goes to the details. The page owns the selection and writes it into the view.

import { useState, type KeyboardEvent } from "react";
import type { ListRow } from "./listModel";
import s from "./AlertsPage.module.css";

export interface RuleListProps {
  rows: ListRow[];
  /** The row that is selected and holds the keyboard; null: nothing selected. */
  activeKey: string | null;
  /** Shows the rule of the row `key` (a click or a key). */
  onPick(key: string, how: "click" | "key"): void;
  /** Enter on a row: the details take the keyboard. */
  onEnter(): void;
  rowRef(key: string, el: HTMLElement | null): void;
  /** The details region's id: the selected row controls it. */
  detailsId: string;
}

const FOLDED_KEY = "okx.monitoring.rules.folded";

function loadFolded(): Set<string> {
  try {
    const data: unknown = JSON.parse(localStorage.getItem(FOLDED_KEY) ?? "[]");
    return new Set(Array.isArray(data) ? data.filter((x): x is string => typeof x === "string") : []);
  } catch {
    return new Set(); // unreadable or blocked: everything stays open
  }
}

export function RuleList({ rows: all, activeKey, onPick, onEnter, rowRef, detailsId }: RuleListProps) {
  // A closed group hides its rules; open by default, remembered in this browser. A group opens when the
  // selection moves into it (first show, a link); after that the person can close it, and it stays closed
  // until the selection moves into it again.
  const [folded, setFolded] = useState(loadFolded);
  const save = (next: Set<string>) => {
    setFolded(next);
    try { localStorage.setItem(FOLDED_KEY, JSON.stringify([...next])); } catch { /* blocked: closed for this visit only */ }
  };
  const toggle = (key: string) => {
    const next = new Set(folded);
    if (!next.delete(key)) next.add(key);
    save(next);
  };
  const activeHead = activeKey === null ? null
    : (all.find((r) => r.kind === "heading" && r.owner && activeKey.startsWith(`rule:${r.key.slice("heading:".length)}:`))?.key ?? null);
  const [seenHead, setSeenHead] = useState<string | null>(null);
  if (activeHead !== seenHead) { // the selection moved to another group: open it
    setSeenHead(activeHead);
    if (activeHead && folded.has(activeHead)) { const next = new Set(folded); next.delete(activeHead); save(next); }
  }
  const closed = new Set<string>();
  const rows: ListRow[] = [];
  let shut = false;
  for (const r of all) {
    if (r.kind === "heading") {
      shut = !!r.owner && folded.has(r.key);
      if (shut) closed.add(r.key);
    } else if (shut) continue;
    rows.push(r);
  }
  const ruleRows = rows.filter((r) => r.kind === "rule");
  // Tab lands on the selected row, or on the first rule when none is selected.
  const tabKey = activeKey !== null && ruleRows.some((r) => r.key === activeKey) ? activeKey : (ruleRows[0]?.key ?? null);

  const onKeyDown = (e: KeyboardEvent<HTMLDivElement>) => {
    if (e.altKey || e.ctrlKey || e.metaKey) return;
    if (e.key === "Enter" && (e.target as HTMLElement).closest("button")) return; // a heading button folds
    const at = ruleRows.findIndex((r) => r.key === tabKey);
    const last = ruleRows.length - 1;
    let next = -1;
    if (e.key === "ArrowDown") next = Math.min(last, at + 1);
    else if (e.key === "ArrowUp") next = Math.max(0, at - 1);
    else if (e.key === "Home") next = 0;
    else if (e.key === "End") next = last;
    else if (e.key === "Enter") {
      if (at < 0) return;
      e.preventDefault();
      if (activeKey !== tabKey && tabKey !== null) onPick(tabKey, "key");
      onEnter();
      return;
    } else return;
    e.preventDefault();
    if (next < 0 || last < 0) return;
    onPick(ruleRows[next].key, "key");
  };

  return (
    <div role="listbox" aria-label="Alert rules" className={s.list} onKeyDown={onKeyDown}>
      {rows.map((row) => {
        if (row.kind === "heading" && row.owner) {
          const { word, name, count, firing } = row.owner;
          const open = !closed.has(row.key);
          return (
            <div key={row.key} role="presentation" className={s.groupHead} data-open={open || undefined}>
              <button type="button" className={s.groupToggle} aria-expanded={open} onClick={() => toggle(row.key)}
                aria-label={`${word} ${name}, ${count} ${count === 1 ? "rule" : "rules"}${firing ? `, ${firing} firing` : ""}`}>
                <span className={s.groupCaret} aria-hidden="true" />
                <span className={s.groupWord}>{word}</span>
                <span className={s.groupName}>{name}</span>
                <span className={s.groupCount}>{count} {count === 1 ? "rule" : "rules"}</span>
                {firing > 0 && <span className={s.groupFiring}>{firing} firing</span>}
              </button>
            </div>
          );
        }
        if (row.kind === "heading") {
          return (
            <div key={row.key} role="presentation" className={s.groupLabel} data-firing={row.key === "heading:firing" || undefined}>
              {row.label}
              {row.key === "heading:firing" && <span> (each also listed under its project)</span>}
            </div>
          );
        }
        const selected = row.key === activeKey;
        return (
          <div
            key={row.key}
            ref={(el) => rowRef(row.key, el)}
            role="option"
            aria-selected={selected}
            aria-controls={selected ? detailsId : undefined}
            tabIndex={row.key === tabKey ? 0 : -1}
            className={s.row} data-grouped={row.key.startsWith("rule:") || undefined}
            aria-label={[row.label, row.say ?? row.right, row.group ? `in ${row.group}` : null, row.silenced ? (row.quiet ?? "silenced") : null].filter(Boolean).join(", ")}
            data-rule-row={row.ruleId}
            onClick={() => onPick(row.key, "click")}
          >
            {row.dot && <span className={s.dot} data-tone={row.tone} aria-hidden="true" />}
            <span className={s.rowName}>{row.label}</span>
            {row.silenced && <span className={s.rowTag} title={row.quiet} aria-hidden="true">{row.quiet ? "Quiet" : "Silenced"}</span>}
            <span className={s.rowRight} data-tone={row.tone}>{row.right}</span>
          </div>
        );
      })}
    </div>
  );
}
