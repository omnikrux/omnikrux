import styles from "../Calendar.module.css";
import { AllDayCell, dayItems, EventChip, RotaNote, type ViewData } from "./items";

const label = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });

/** A plain list of the days that have something on them. */
export default function AgendaView({ d, days, wide, onWiden }: { d: ViewData; days: string[]; wide?: boolean; onWiden?(): void }) {
  const filled = days.map(day => ({ day, it: dayItems(d, day) })).filter(({ it }) => it.allDay.length + it.timed.length + it.tasks.length + it.freezes.length + it.maint.length > 0);
  if (filled.length === 0 && d.query.trim()) {
    return (
      <p className={styles.hint}>
        Nothing matches "{d.query.trim()}" in the {days.length} days shown.{" "}
        {!wide && onWiden && <button type="button" className={styles.linkBtn} onClick={onWiden}>Search the next 2 months</button>}
      </p>
    );
  }
  if (filled.length === 0) return <p className={styles.hint}>Nothing on the calendar for these days.</p>;
  return (
    <div className={styles.stack}>
      {filled.map(({ day, it }) => (
        <section key={day} className={styles.agendaDay} aria-label={label(day)}>
          <h3>{label(day)}</h3>
          <RotaNote d={d} day={day} />
          <AllDayCell d={d} items={it} detail />
          {it.timed.map(({ event, part }) => <EventChip key={`${event.key}-${part.top}`} d={d} e={event} timed detail />)}
        </section>
      ))}
    </div>
  );
}
