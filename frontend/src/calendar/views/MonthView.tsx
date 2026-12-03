import { useRef, useState } from "react";
import styles from "../Calendar.module.css";
import { AllDayCell, dayItems, EventChip, RotaNote, type ViewData } from "./items";

const NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const between = (from: string, to: string) => Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000);

export default function MonthView({ d, grid, month }: { d: ViewData; grid: string[]; month: string }) {
  // The chip being dragged, and the day it was picked up on: a drop on another day moves the event by the difference.
  const held = useRef<{ key: string; from: string } | null>(null);
  const [over, setOver] = useState<string | null>(null);
  return (
    <div className={styles.month} role="grid" aria-label="Month">
      {NAMES.map(n => <div key={n} className={styles.hint} style={{ padding: "6px 8px" }}>{n}</div>)}
      {grid.map(day => {
        const it = dayItems(d, day);
        return (
          <div key={day} className={styles.monthCell} data-out={!day.startsWith(month)} data-today={day === d.today} data-over={over === day || undefined} role="gridcell"
            onDragStart={e => {
              const key = (e.target as HTMLElement).closest("[data-ekey]")?.getAttribute("data-ekey");
              if (!key) return;
              held.current = { key, from: day };
              e.dataTransfer.effectAllowed = "move";
              e.dataTransfer.setData("text/plain", key);
            }}
            onDragOver={e => { if (held.current) { e.preventDefault(); setOver(day); } }}
            onDragLeave={() => setOver(o => (o === day ? null : o))}
            onDragEnd={() => { held.current = null; setOver(null); }}
            onDrop={e => {
              e.preventDefault();
              const h = held.current;
              held.current = null;
              setOver(null);
              const event = h && d.events.find(x => x.key === h.key);
              const days = h ? between(h.from, day) : 0;
              if (event && days) d.onShift?.(event, days, 0, false);
            }}>
            <button type="button" className={styles.monthNum} onClick={() => d.onPickDay?.(day)} aria-label={`Open ${day}`}>{Number(day.slice(8))}</button>
            <RotaNote d={d} day={day} />
            <AllDayCell d={d} items={it} keys="days" drag />
            {it.timed.map(({ event, part }) => <EventChip key={`${event.key}-${part.top}`} d={d} e={event} timed keys="days" drag />)}
          </div>
        );
      })}
    </div>
  );
}
