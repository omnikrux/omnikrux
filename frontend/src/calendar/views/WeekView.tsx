import type { CSSProperties } from "react";
import styles from "../Calendar.module.css";
import { zonedParts } from "../time";
import { AllDayCell, dayItems, EventChip, onCallLine, type ViewData } from "./items";

const HOUR = 40;
const NAMES = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const dayName = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });

/** A week (seven days) or a single day. */
export default function WeekView({ d, days }: { d: ViewData; days: string[] }) {
  const items = days.map(day => dayItems(d, day));
  const now = zonedParts(d.now, d.zone);
  const rota = onCallLine(d, days[0], days.includes(d.today));
  return (
    <div className={styles.week} style={{ "--nd": days.length } as CSSProperties}>
      <div className={styles.weekRow}>
        <span />
        {days.map(day => (
          <div key={day} className={styles.dayHead} data-today={day === d.today} aria-label={dayName(day)}>
            <span>{NAMES[(new Date(`${day}T00:00:00Z`).getUTCDay() + 6) % 7]}</span><b>{Number(day.slice(8))}</b>
          </div>
        ))}
      </div>
      {rota && <div className={styles.weekRow}><span /><div className={styles.rota}>On call: <b>{rota}</b></div></div>}
      <div className={`${styles.weekRow} ${styles.allDay}`}>
        <span className={styles.hint}>All day</span>
        {days.map((day, i) => <div key={day}><AllDayCell d={d} items={items[i]} /></div>)}
      </div>
      <div className={styles.weekScroll}>
        <div className={styles.hours}>
          <div className={styles.hourLabels}>{Array.from({ length: 24 }, (_, h) => <span key={h}>{h === 0 ? "" : `${String(h).padStart(2, "0")}:00`}</span>)}</div>
          {days.map((day, i) => (
            <div key={day} className={styles.col} role="group" aria-label={`Events on ${dayName(day)}`}>
              {items[i].timed.map(({ event, part }) => (
                <div key={`${event.key}-${part.top}`} style={{ position: "absolute", top: (part.top / 60) * HOUR, height: (part.height / 60) * HOUR, left: 2, right: 2 }}>
                  <EventChip d={d} e={event} timed />
                </div>
              ))}
              {day === d.today && <div className={styles.now} style={{ top: ((now.h * 60 + now.min) / 60) * HOUR }} aria-hidden="true" />}
            </div>
          ))}
        </div>
      </div>
    </div>
  );
}
