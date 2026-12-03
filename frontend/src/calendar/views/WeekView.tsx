import type { CSSProperties } from "react";
import styles from "../Calendar.module.css";
import { layoutLanes, MIN_BLOCK, zonedParts, type Placed } from "../time";
import type { EventOut, WindowOut } from "../api/types";
import { AllDayCell, dayItems, EventChip, onCallLine, WindowChip, weekdayIndex, type ViewData } from "./items";

const HOUR = 40;
const NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const dayName = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });

type Block = { part: Placed } & ({ event: EventOut; w?: undefined } | { w: WindowOut; event?: undefined });
const two = (n: number) => String(n).padStart(2, "0");

/** A week (seven days) or a single day. */
export default function WeekView({ d, days }: { d: ViewData; days: string[] }) {
  const items = days.map(day => dayItems(d, day));
  const now = zonedParts(d.now, d.zone);
  const rota = onCallLine(d, days[0], days.includes(d.today));
  const slot = (day: string, e: { target: EventTarget; currentTarget: HTMLElement; clientY: number }) => {
    if (e.target !== e.currentTarget || !d.onSlot) return;
    const minutes = Math.min(23 * 60 + 30, Math.floor(((e.clientY - e.currentTarget.getBoundingClientRect().top) / HOUR) * 2) * 30);
    d.onSlot(day, `${two(Math.floor(minutes / 60))}:${two(minutes % 60)}`);
  };
  return (
    <div className={styles.week} style={{ "--nd": days.length } as CSSProperties}>
      <div className={styles.weekRow}>
        <span />
        {days.map(day => (
          <div key={day} className={styles.dayHead} data-today={day === d.today} aria-label={dayName(day)}>
            <span className={styles.dn}>{NAMES[weekdayIndex(day)]}</span><span className={styles.dn2} aria-hidden="true">{NAMES[weekdayIndex(day)][0]}</span><b>{Number(day.slice(8))}</b>
          </div>
        ))}
      </div>
      {rota && <div className={styles.weekRow}><span /><div className={styles.rota}>On call: <b>{rota}</b></div></div>}
      <div className={`${styles.weekRow} ${styles.allDay}`}>
        <span className={styles.hint}>All day</span>
        {days.map((day, i) => <div key={day}><AllDayCell d={d} items={items[i]} grid /></div>)}
      </div>
      <div className={styles.weekScroll}>
        <div className={styles.hours}>
          <div className={styles.hourLabels}>{Array.from({ length: 24 }, (_, h) => <span key={h}>{h === 0 ? "" : `${two(h)}:00`}</span>)}</div>
          {days.map((day, i) => {
            const blocks: Block[] = [...items[i].timed.map(({ event, part }) => ({ event, part })), ...items[i].maint.map(({ w, part }) => ({ w, part }))];
            const lanes = layoutLanes(blocks.map(b => b.part));
            return (
              <div key={day} className={styles.col} role="group" aria-label={`Events on ${dayName(day)}`} onClick={e => slot(day, e)}>
                {blocks.map((b, k) => (
                  <div key={`${b.event?.key ?? b.w?.id}-${b.part.top}`} className={styles.lane}
                    style={{ top: (b.part.top / 60) * HOUR, height: (Math.max(b.part.height, MIN_BLOCK) / 60) * HOUR, left: `calc(${(lanes[k].lane / lanes[k].lanes) * 100}% + 2px)`, width: `calc(${100 / lanes[k].lanes}% - 4px)` }}>
                    {b.event ? <EventChip d={d} e={b.event} timed /> : <WindowChip d={d} w={b.w} at={b.part.top} />}
                  </div>
                ))}
                {day === d.today && <div className={styles.now} style={{ top: ((now.h * 60 + now.min) / 60) * HOUR }} aria-hidden="true" />}
              </div>
            );
          })}
        </div>
      </div>
    </div>
  );
}
