import styles from "../Calendar.module.css";
import { AllDayCell, dayItems, EventChip, RotaNote, type ViewData } from "./items";

const NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export default function MonthView({ d, grid, month }: { d: ViewData; grid: string[]; month: string }) {
  return (
    <div className={styles.month} role="grid" aria-label="Month">
      {NAMES.map(n => <div key={n} className={styles.hint} style={{ padding: "6px 8px" }}>{n}</div>)}
      {grid.map((day, i) => {
        const it = dayItems(d, day);
        return (
          <div key={day} className={styles.monthCell} data-out={!day.startsWith(month)} data-today={day === d.today} role="gridcell">
            <button type="button" className={styles.monthNum} onClick={() => d.onPickDay?.(day)} aria-label={`Open ${day}`}>{Number(day.slice(8))}</button>
            {(i % 7 === 0) && <RotaNote d={d} day={day} />}
            <AllDayCell d={d} items={it} />
            {it.timed.map(({ event, part }) => <EventChip key={`${event.key}-${part.top}`} d={d} e={event} timed />)}
          </div>
        );
      })}
    </div>
  );
}
