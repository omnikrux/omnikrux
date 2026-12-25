import { useRef, useState } from "react";
import styles from "../Calendar.module.css";
import { longDay } from "../time";
import { useNarrow } from "../useNarrow";
import { AllDayCell, daysBetween, dayItems, EventChip, KeyDateChip, onCallLine, PtoChip, RotaNote, TaskChip, WindowChip, WorkChip, weekdayIndex, type ViewData } from "./items";

const NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];

export default function MonthView({ d, grid, month }: { d: ViewData; grid: string[]; month: string }) {
  // The chip being dragged, and the day it was picked up on: a drop on another day moves the event by the difference.
  const held = useRef<{ key: string; from: string } | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const phone = useNarrow();
  const [sel, setSel] = useState<string | null>(null);
  if (phone) return <PhoneMonth d={d} grid={grid} month={month} sel={sel && grid.includes(sel) ? sel : grid.includes(d.today) ? d.today : `${month}-01`} onSel={setSel} />;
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
          ...it.pto.filter(p => p.mine).map(p => <PtoChip key={p.id} p={p} named={it.ptoNamed.has(p.id)} />),
          ...it.freezes.map(w => <WindowChip key={w.id} d={d} w={w} />),
          ...it.allDay.map(e => <EventChip key={e.key} d={d} e={e} day={day} keys="days" drag />),
          ...it.tasks.map(t => <TaskChip key={t.id} d={d} t={t} />),
          ...it.work.map(w => <WorkChip key={w.id} d={d} w={w} />),
          ...it.keys.map(k => <KeyDateChip key={k.id} d={d} k={k} />),
          ...it.maint.map(({ w, part }) => <WindowChip key={`${w.id}-${part.top}`} d={d} w={w} at={part.top} />),
          ...it.timed.map(({ event, part }) => <EventChip key={`${event.key}-${part.top}`} d={d} e={event} timed keys="days" drag part={part} />),
          ...it.pto.filter(p => !p.mine).map(p => <PtoChip key={p.id} p={p} />),
        ];
        // Room for two chips (one when the on-call band takes a line); the rest is one "more" in the same flow, never over the date.
        const room = who ? 1 : 2;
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
              const days = h ? daysBetween(h.from, day) : 0;
              if (event && days) d.onShift?.(event, days, 0, false);
            }}>
            <button type="button" className={styles.monthNum} onClick={() => d.onPickDay?.(day)} aria-label={`Open ${longDay(day)}`}>{Number(day.slice(8))}</button>
            {who && <div className={`${styles.band} ${who.includes(", then ") ? styles.bandCover : styles.bandOn}`} title={`On call: ${who}`}>{starts ? who : " "}</div>}
            {nodes.slice(0, nodes.length <= room + 1 ? nodes.length : room)}
            {nodes.length > room + 1 && <button type="button" className={styles.more} onClick={() => d.onPickDay?.(day)} aria-label={`${nodes.length - room} more on ${longDay(day)}. Open the day.`}>{nodes.length - room} more</button>}
          </div>
        );
      })}
        </div>
      ))}
    </div>
    </>
  );
}

/** A phone: one dot per event on a date grid, and the chosen day's events as a list under it. */
function PhoneMonth({ d, grid, month, sel, onSel }: { d: ViewData; grid: string[]; month: string; sel: string; onSel(day: string): void }) {
  const it = dayItems(d, sel, false);
  const empty = it.allDay.length + it.timed.length + it.tasks.length + it.work.length + it.keys.length + it.freezes.length + it.maint.length + it.pto.length === 0;
  return (
    <div className={styles.phoneMonth}>
      <div className={styles.monthHead} aria-hidden="true">{NAMES.map(n => <span key={n}>{n[0]}</span>)}</div>
      <div className={styles.dotGrid} role="grid" aria-label="Month">
        {grid.map(day => {
          const x = dayItems(d, day, false);
          const dots = [...x.allDay, ...x.timed.map(t => t.event)].slice(0, 3);
          const rest = x.allDay.length + x.timed.length - dots.length + x.tasks.length + x.work.length + x.keys.length;
          return (
            <button key={day} type="button" role="gridcell" className={styles.dotCell} data-out={!day.startsWith(month)} data-today={day === d.today} aria-selected={day === sel} aria-label={`${longDay(day)}, ${x.allDay.length + x.timed.length} events${x.freezes.length ? ", a code freeze" : ""}${x.maint.length ? ", maintenance" : ""}`} onClick={() => onSel(day)}>
              <span className={styles.dotNum}>{Number(day.slice(8))}</span>
              <span className={styles.dots} aria-hidden="true">
                {dots.map(e => <i key={e.key} style={{ background: d.colours[e.calendar] ?? "var(--okx-green)" }} />)}
                {rest > 0 && <i className={styles.dotMore} />}
                {x.freezes.length + x.maint.length > 0 && <i className={styles.dotWin} data-freeze={x.freezes.length > 0} />}
              </span>
            </button>
          );
        })}
      </div>
      <div className={styles.dayList} aria-label={longDay(sel)}>
        <div className={styles.row}><h3>{longDay(sel)}</h3><button type="button" className={`${styles.btn} ${styles.push}`} onClick={() => d.onPickDay?.(sel)}>Open day</button></div>
        <RotaNote d={d} day={sel} />
        {empty && <p className={styles.hint}>Nothing on this day.</p>}
        <AllDayCell d={d} items={it} detail />
        {it.timed.map(({ event, part }) => <EventChip key={`${event.key}-${part.top}`} d={d} e={event} timed detail part={part} />)}
      </div>
    </div>
  );
}
