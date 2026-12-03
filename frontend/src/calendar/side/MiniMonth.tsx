import { useRef } from "react";
import styles from "../Calendar.module.css";
import { addDays, monthGrid } from "../time";

const NAMES = ["M", "T", "W", "T", "F", "S", "S"];
const title = (month: string) => new Date(`${month}-01T00:00:00Z`).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });

export default function MiniMonth({ anchor, today, onPick }: { anchor: string; today: string; onPick(day: string, keyboard?: boolean): void }) {
  const month = anchor.slice(0, 7);
  const grid = useRef<HTMLDivElement>(null);
  // One tab stop for the whole month; the arrow keys move between days.
  const move = (e: React.KeyboardEvent) => {
    const by = ({ ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 } as Record<string, number>)[e.key];
    if (!by) return;
    e.preventDefault();
    const next = addDays(anchor, by);
    onPick(next, true);
    requestAnimationFrame(() => grid.current?.querySelector<HTMLElement>(`[data-day="${next}"]`)?.focus());
  };
  return (
    <div className={styles.mini} aria-label="Month overview" role="group">
      <div className={styles.miniHead}><b>{title(month)}</b></div>
      <div className={styles.miniGrid}>{NAMES.map((n, i) => <span key={i} className={styles.miniName}>{n}</span>)}</div>
      <div className={styles.miniGrid} ref={grid} onKeyDown={move}>
        {monthGrid(month).map(day => (
          <button key={day} data-day={day} tabIndex={day === anchor ? 0 : -1} type="button" className={styles.cell} data-out={!day.startsWith(month)} data-today={day === today} aria-current={day === anchor ? "date" : undefined}
            aria-label={new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric", timeZone: "UTC" })} onClick={() => onPick(day)}>
            {Number(day.slice(8))}
          </button>
        ))}
      </div>
    </div>
  );
}
