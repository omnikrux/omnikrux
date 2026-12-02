import styles from "../Calendar.module.css";
import { monthGrid } from "../time";

const NAMES = ["M", "T", "W", "T", "F", "S", "S"];
const title = (month: string) => new Date(`${month}-01T00:00:00Z`).toLocaleDateString("en-GB", { month: "long", year: "numeric", timeZone: "UTC" });

export default function MiniMonth({ anchor, today, onPick }: { anchor: string; today: string; onPick(day: string): void }) {
  const month = anchor.slice(0, 7);
  return (
    <div className={styles.mini} aria-label="Month overview" role="group">
      <div className={styles.miniHead}><b>{title(month)}</b></div>
      <div className={styles.miniGrid}>{NAMES.map((n, i) => <span key={i} className={styles.miniName}>{n}</span>)}</div>
      <div className={styles.miniGrid}>
        {monthGrid(month).map(day => (
          <button key={day} type="button" className={styles.cell} data-out={!day.startsWith(month)} data-today={day === today} aria-current={day === anchor ? "date" : undefined}
            aria-label={new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" })} onClick={() => onPick(day)}>
            {Number(day.slice(8))}
          </button>
        ))}
      </div>
    </div>
  );
}
