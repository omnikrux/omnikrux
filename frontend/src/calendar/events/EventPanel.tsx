import { useState } from "react";
import { failure } from "../../api/http";
import { createEvent, editEvent, removeEvent, setReminder } from "../api/client";
import { useReminder } from "../api/hooks";
import type { CalendarOut, ChannelsOut, EventIn, EventOut, ReminderIn, Repeat, Scope } from "../api/types";
import styles from "../Calendar.module.css";
import ReminderPicker, { reminderIn } from "../board/ReminderPicker";
import { NoteBox } from "../notes/DayNotes";
import { addDays, fromZoned, zonedParts } from "../time";

const two = (n: number) => String(n).padStart(2, "0");
const local = (iso: string, zone: string) => { const p = zonedParts(new Date(iso), zone); return `${p.y}-${two(p.m)}-${two(p.d)}T${two(p.h)}:${two(p.min)}`; };
const utc = (value: string, zone: string) => {
  const [y, m, d, h, min] = value.split(/[-T:]/).map(Number);
  return fromZoned(y, m, d, h, min, zone).toISOString().replace(/\.\d{3}Z$/, "Z");
};
const REPEATS: [Repeat | "", string][] = [["", "None"], ["daily", "Daily"], ["weekly", "Weekly"], ["monthly", "Monthly"], ["yearly", "Yearly"]];
const split = (key: string): [string, string] => { const i = key.indexOf("/"); return [key.slice(0, i), key.slice(i + 1)]; };

interface Props {
  calendars: CalendarOut[]; event: EventOut | null; day: string; zone: string; channels: ChannelsOut | undefined;
  onOpenChannels(): void; onClose(): void; onChanged(): void;
}

export default function EventPanel({ calendars, event, day, zone, channels, onOpenChannels, onClose, onChanged }: Props) {
  const writable = calendars.filter(c => c.state === "ok" && c.writable);
  const current = event ? calendars.find(c => c.key === event.calendar) : undefined;
  const editable = event === null ? writable.length > 0 : current?.writable === true;
  const [title, setTitle] = useState(event?.title ?? "");
  const [calendar, setCalendar] = useState(event?.calendar ?? writable[0]?.key ?? "");
  const [allDay, setAllDay] = useState(event?.all_day ?? false);
  const [start, setStart] = useState(event ? (event.all_day ? event.start : local(event.start, zone)) : `${day}T09:00`);
  const [end, setEnd] = useState(event ? (event.all_day ? addDays(event.end, -1) : local(event.end, zone)) : `${day}T10:00`);
  const [repeat, setRepeat] = useState<Repeat | "">("");
  const [description, setDescription] = useState(event?.description ?? "");
  const [error, setError] = useState<string | null>(null);
  const [ask, setAsk] = useState<"save" | "delete" | null>(null);
  const [busy, setBusy] = useState(false);
  const stored = useReminder("event", event?.key ?? null);
  const [picked, setPicked] = useState<ReminderIn | null | undefined>(undefined);
  const reminder = picked !== undefined ? picked : reminderIn(stored.data);

  const flip = (on: boolean) => {
    setAllDay(on);
    setStart(s => (on ? s.slice(0, 10) : `${s.slice(0, 10)}T09:00`));
    setEnd(s => (on ? s.slice(0, 10) : `${s.slice(0, 10)}T10:00`));
  };

  const body = (): EventIn => ({
    title: title.trim(),
    all_day: allDay,
    start: allDay ? start : utc(start, zone),
    end: allDay ? addDays(end, 1) : utc(end, zone),
    description: description.trim() || null,
    repeat: event ? null : repeat || null,
  });

  const run = async (work: () => Promise<EventOut | void>, withReminder = false) => {
    setBusy(true);
    setError(null);
    try {
      const saved = await work();
      // The event is saved first, so a refused reminder never loses the event.
      if (withReminder && saved && picked !== undefined) await setReminder("event", saved.key, picked);
      onChanged();
      onClose();
    } catch (err) { setError(failure(err)); setAsk(null); } finally { setBusy(false); }
  };
  const save = (scope: Scope) => {
    const [account, cal] = split(calendar);
    return run(() => (event ? editEvent(account, cal, event.id, body(), scope) : createEvent(account, cal, body())), true);
  };
  const remove = (scope: Scope) => {
    const [account, cal] = split(event!.calendar);
    return run(() => removeEvent(account, cal, event!.id, scope));
  };
  const onSave = () => {
    if (!title.trim()) return setError("Give the event a title.");
    if (start && end && (allDay ? end < start : utc(end, zone) <= utc(start, zone))) return setError("The event has to end after it starts.");
    if (event?.series_id) setAsk("save"); else void save("this");
  };

  return (
    <aside className={styles.panel} role="dialog" aria-label={event ? "Event" : "New event"}>
      <div className={styles.panelHead}>
        <h2>{event ? (editable ? "Edit event" : "Event") : "New event"}</h2>
        <button type="button" className={styles.btn} onClick={onClose}>Close</button>
      </div>
      <div className={styles.panelBody}>
        {event === null && writable.length === 0 && <p className={styles.err} role="alert">No connected calendar can take new events. Connect one in Settings.</p>}
        <div className={styles.field}><label htmlFor="ev-title">Title</label><input id="ev-title" value={title} disabled={!editable} onChange={e => setTitle(e.target.value)} /></div>
        {event === null ? (
          <div className={styles.field}>
            <label htmlFor="ev-cal">Calendar</label>
            <select id="ev-cal" value={calendar} onChange={e => setCalendar(e.target.value)}>
              {writable.map(c => <option key={c.key} value={c.key}>{c.name}</option>)}
            </select>
          </div>
        ) : <p className={styles.hint} style={{ margin: 0 }}>Calendar: {current?.name ?? "no longer connected"}{editable ? "" : ". This calendar is read only."}</p>}
        <label className={styles.switch}><input type="checkbox" checked={allDay} disabled={!editable} onChange={e => flip(e.target.checked)} />All day</label>
        <div className={styles.field}><label htmlFor="ev-start">{allDay ? "Starts on" : "Starts"}</label><input id="ev-start" type={allDay ? "date" : "datetime-local"} value={start} disabled={!editable} onChange={e => setStart(e.target.value)} /></div>
        <div className={styles.field}><label htmlFor="ev-end">{allDay ? "Ends on" : "Ends"}</label><input id="ev-end" type={allDay ? "date" : "datetime-local"} value={end} disabled={!editable} onChange={e => setEnd(e.target.value)} /></div>
        {event === null && (
          <div className={styles.field}>
            <label htmlFor="ev-repeat">Repeat</label>
            <select id="ev-repeat" value={repeat} onChange={e => setRepeat(e.target.value as Repeat | "")}>{REPEATS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
          </div>
        )}
        <div className={styles.field}><label htmlFor="ev-desc">Description</label><textarea id="ev-desc" value={description} disabled={!editable} onChange={e => setDescription(e.target.value)} /></div>
        {editable && <ReminderPicker value={reminder} channels={channels} anchor="event" hasDate zone={zone} onChange={setPicked} onOpenChannels={onOpenChannels} />}
        {event && <NoteBox kind="event" noteKey={event.key} label="OmniKrux note" hint="Stays in OmniKrux. It is not sent to the calendar." />}
        {error && <p className={styles.err} role="alert">{error}</p>}
        {ask && (
          <div className={styles.dialog} role="alertdialog" aria-label="Which events?">
            <span>Change only this event, or all events in the series?</span>
            <div className={styles.row}>
              <button type="button" className={styles.btn} disabled={busy} onClick={() => void (ask === "save" ? save("this") : remove("this"))}>This event</button>
              <button type="button" className={styles.btn} disabled={busy} onClick={() => void (ask === "save" ? save("all") : remove("all"))}>All events</button>
              <button type="button" className={styles.btn} autoFocus onClick={() => setAsk(null)}>Cancel</button>
            </div>
          </div>
        )}
      </div>
      {editable && (
        <div className={styles.panelFoot}>
          <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy} onClick={onSave}>{event ? "Save changes" : "Create event"}</button>
          {event && <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => (event.series_id ? setAsk("delete") : void remove("this"))}>Delete</button>}
        </div>
      )}
    </aside>
  );
}
