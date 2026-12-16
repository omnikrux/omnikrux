import { useRef, useState } from "react";
import styles from "../Calendar.module.css";
import { longDay } from "../time";
import { dayItems, EventChip, onCallLine, PtoChip, TaskChip, WindowChip, weekdayIndex, type ViewData } from "./items";

const NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const between = (from: string, to: string) => Math.round((Date.parse(`${to}T00:00:00Z`) - Date.parse(`${from}T00:00:00Z`)) / 86_400_000);

export default function MonthView({ d, grid, month }: { d: ViewData; grid: string[]; month: string }) {
  // The chip being dragged, and the day it was picked up on: a drop on another day moves the event by the difference.
  const held = useRef<{ key: string; from: string } | null>(null);
  const [over, setOver] = useState<string | null>(null);
  return (
    <>
    <div className={styles.monthHead} aria-hidden="true">{NAMES.map(n => <span key={n}>{n}</span>)}</div>
    <div className={styles.month} role="grid" aria-label="Month">
      {Array.from({ length: grid.length / 7 }, (_, w) => (
        <div key={grid[w * 7]} role="row" style={{ display: "contents" }}>
      {grid.slice(w * 7, w * 7 + 7).map((day, j) => {
        const i = w * 7 + j;
        const it = dayItems(d, day, false);
        const who = onCallLine(d, day);
        // The name sits on the first day of a run, or on Monday when the run continues from the week before.
        const starts = !!who && (i % 7 === 0 || onCallLine(d, grid[i - 1]) !== who);
        const nodes = [
          ...it.pto.map(p => <PtoChip key={p.id} p={p} named={it.ptoNamed.has(p.id)} />),
          ...it.freezes.map(w => <WindowChip key={w.id} d={d} w={w} />),
          ...it.allDay.map(e => <EventChip key={e.key} d={d} e={e} day={day} keys="days" drag />),
          ...it.tasks.map(t => <TaskChip key={t.id} d={d} t={t} />),
          ...it.maint.map(({ w, part }) => <WindowChip key={`${w.id}-${part.top}`} d={d} w={w} at={part.top} />),
          ...it.timed.map(({ event, part }) => <EventChip key={`${event.key}-${part.top}`} d={d} e={event} timed keys="days" drag />),
        ];
        return (
          <div key={day} className={styles.monthCell} data-out={!day.startsWith(month)} data-today={day === d.today} data-weekend={weekdayIndex(day) > 4 || undefined} data-over={over === day || undefined} role="gridcell" aria-label={longDay(day)}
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
            <button type="button" className={styles.monthNum} onClick={() => d.onPickDay?.(day)} aria-label={`Open ${longDay(day)}`}>{Number(day.slice(8))}</button>
            {who && <div className={`${styles.band} ${who.includes(", then ") ? styles.bandCover : styles.bandOn}`} title={`On call: ${who}`}>{starts ? who : " "}</div>}
            {nodes.slice(0, 3)}
            {nodes.length > 3 && <button type="button" className={styles.more} onClick={() => d.onPickDay?.(day)}>{nodes.length - 3} more</button>}
          </div>
        );
      })}
        </div>
      ))}
    </div>
    </>
  );
}
