import styles from "../Calendar.module.css";
import { AllDayCell, dayItems, EventChip, RotaNote, type ViewData } from "./items";

const label = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", timeZone: "UTC" });

/** A plain list of the days that have something on them. */
export default function AgendaView({ d, days }: { d: ViewData; days: string[] }) {
  const filled = days.map(day => ({ day, it: dayItems(d, day) })).filter(({ it }) => it.allDay.length + it.timed.length + it.tasks.length + it.work.length + it.freezes.length + it.maint.length > 0);
  // A search that found nothing is said above the views.
  if (filled.length === 0) return d.query.trim() ? null : <p className={styles.hint}>Nothing on the calendar for these days.</p>;
  return (
    <div className={styles.stack}>
      {filled.map(({ day, it }) => (
        <section key={day} className={styles.agendaDay} aria-label={label(day)}>
          <h3>{label(day)}</h3>
          <RotaNote d={d} day={day} />
          <AllDayCell d={d} items={it} detail />
          {it.timed.map(({ event, part }) => <EventChip key={`${event.key}-${part.top}`} d={d} e={event} timed detail part={part} />)}
        </section>
      ))}
    </div>
  );
}
