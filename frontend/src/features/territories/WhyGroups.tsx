import type { KindInfo } from "../../api/types";
import type { ColumnFilter } from "./columnFilters";
import { compileFilters, textColumn, type Filters, type Territory } from "./model";
import s from "./WhyGroups.module.css";

/** "3 Pods: image not found": the unhealthy Pods by cause, one press to see only those. */
export function WhyGroups({ territories, filters, kind, onColumnFilter }: {
  territories: readonly Territory[];
  filters: Filters;
  kind: KindInfo;
  onColumnFilter: (key: string, f: ColumnFilter | null) => void;
}) {
  const active = filters.columns.find((f) => f.key === "cause");
  const picked = active?.op === "oneOf" ? active.values : [];
  // Counted as if no cause were picked, so the other causes stay there to switch to.
  const shows = compileFilters({ ...filters, columns: filters.columns.filter((f) => f !== active) }, kind, new Date());
  const counts = new Map<string, number>(picked.map((cause) => [cause, 0]));
  for (const t of territories) {
    if (t.state !== "ready") continue;
    for (const row of t.rows) {
      const cause = textColumn(row, "cause");
      if (cause && shows(row)) counts.set(cause, (counts.get(cause) ?? 0) + 1);
    }
  }
  if (counts.size === 0) return null;
  return (
    <div className={s.groups} role="group" aria-label="Pods by cause">
      {[...counts].sort((a, b) => b[1] - a[1] || a[0].localeCompare(b[0])).map(([cause, n]) => {
        const on = picked.length === 1 && picked[0] === cause;
        return (
          <button key={cause} type="button" className={s.group} aria-pressed={on}
            onClick={() => onColumnFilter("cause", on ? null : { key: "cause", op: "oneOf", values: [cause] })}>
            <span className={s.count}>{n} {n === 1 ? "Pod" : "Pods"}:</span> {cause}
          </button>
        );
      })}
    </div>
  );
}
