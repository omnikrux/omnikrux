import { useState } from "react";
import { failure, HttpError } from "../../api/http";
import { createEvent, editEvent, removeEvent, setReminder } from "../api/client";
import { useReminder } from "../api/hooks";
import type { CalendarOut, ChannelsOut, EventIn, EventOut, ReminderIn, Repeat, Scope } from "../api/types";
import styles from "../Calendar.module.css";
import { DateField } from "../picker/DateField";
import ReminderPicker, { reminderIn, reminderProblem } from "../board/ReminderPicker";
import Panel, { focusField, invalidProps, type FormError } from "../Panel";
import { NoteBox } from "../notes/DayNotes";
import { addDays, fromZoned, plusMinutes, zonedParts } from "../time";
import { defaultReminder } from "../board/ReminderPicker";

const two = (n: number) => String(n).padStart(2, "0");
const local = (iso: string, zone: string) => { const p = zonedParts(new Date(iso), zone); return `${p.y}-${two(p.m)}-${two(p.d)}T${two(p.h)}:${two(p.min)}`; };
const utc = (value: string, zone: string) => {
  const [y, m, d, h, min] = value.split(/[-T:]/).map(Number);
  return fromZoned(y, m, d, h, min, zone).toISOString().replace(/\.\d{3}Z$/, "Z");
};
const REPEATS: [Repeat | "", string][] = [["", "None"], ["daily", "Daily"], ["weekly", "Weekly"], ["monthly", "Monthly"], ["yearly", "Yearly"]];
const split = (key: string): [string, string] => { const i = key.indexOf("/"); return [key.slice(0, i), key.slice(i + 1)]; };

interface Props {
  calendars: CalendarOut[]; event: EventOut | null; day: string; time?: string; zone: string; channels: ChannelsOut | undefined;
  onOpenChannels(): void; onClose(): void; onChanged(): void;
}

export default function EventPanel({ calendars, event: opened, day, time, zone, channels, onOpenChannels, onClose, onChanged }: Props) {
  // A new event that was saved but whose reminder was refused turns into an edit of the saved one.
  const [made, setMade] = useState<EventOut | null>(null);
  const event = opened ?? made;
  const writable = calendars.filter(c => c.state === "ok" && c.writable);
  const current = event ? calendars.find(c => c.key === event.calendar) : undefined;
  const editable = event === null ? writable.length > 0 : current?.writable === true;
  const [title, setTitle] = useState(event?.title ?? "");
  // Empty until picked: the calendars may still be loading when the panel opens, so the first one is read at save time.
  const [chosen, setCalendar] = useState(event?.calendar ?? "");
  const calendar = chosen || writable[0]?.key || "";
  const [allDay, setAllDay] = useState(event?.all_day ?? false);
  const [start, setStart] = useState(event ? (event.all_day ? event.start : local(event.start, zone)) : `${day}T${time ?? "09:00"}`);
  const [end, setEnd] = useState(event ? (event.all_day ? addDays(event.end, -1) : local(event.end, zone)) : (() => { const e = plusMinutes(day, time ?? "09:00", 60); return `${e.day}T${e.time}`; })());
  const [repeat, setRepeat] = useState<Repeat | "">("");
  const [description, setDescription] = useState(event?.description ?? "");
  const [error, setError] = useState<FormError | null>(null);
  const [ask, setAsk] = useState<"save" | "delete" | "confirm" | null>(null);
  const [busy, setBusy] = useState(false);
  // The event changed in the calendar since the panel opened: saving again would overwrite it.
  const [stale, setStale] = useState(false);
  const stored = useReminder("event", event?.key ?? null);
  const [picked, setPicked] = useState<ReminderIn | null | undefined>(undefined);
  const reminder = picked !== undefined ? picked : reminderIn(stored.data);

  const flip = (on: boolean) => {
    setAllDay(on);
    // "1 hour before" means nothing for an event with no hour.
    if (on && (reminder?.when === "hour_before" || reminder?.when === "15_min_before")) setPicked(defaultReminder(channels));
    setStart(s => (on ? s.slice(0, 10) : `${s.slice(0, 10)}T09:00`));
    setEnd(s => (on ? s.slice(0, 10) : `${s.slice(0, 10)}T10:00`));
  };

  // A time the person did not touch keeps the exact instant it had: the wall clock alone cannot tell the two hours of a clock change apart.
  const instant = (value: string, original: string | undefined) => (event && !event.all_day && original && value === local(original, zone) ? original : utc(value, zone));

  const body = (): EventIn => ({
    title: title.trim(),
    all_day: allDay,
    start: allDay ? start : instant(start, event?.start),
    end: allDay ? addDays(end, 1) : instant(end, event?.end),
    description: description.trim() || null,
    repeat: event ? null : repeat || null,
    zone: event ? undefined : zone,
  });

  const run = async (work: () => Promise<EventOut | void>, withReminder = false) => {
    setBusy(true);
    setError(null);
    try {
      const saved = await work();
      if (saved && !event) setMade(saved);
      // The event is saved first, so a refused reminder never loses the event.
      if (withReminder && saved && picked !== undefined) {
        try { await setReminder("event", saved.key, picked); } catch (err) { onChanged(); throw new Error(`The event was saved, but its reminder was not: ${failure(err)}`); }
      }
      onChanged();
      onClose();
    } catch (err) { setStale(err instanceof HttpError && err.status === 409); setError({ text: failure(err) }); setAsk(null); } finally { setBusy(false); }
  };
  const save = (scope: Scope) => {
    const [account, cal] = split(calendar);
    return run(() => (event ? editEvent(account, cal, event.id, body(), scope, { start: event.start, end: event.end }, event.etag) : createEvent(account, cal, body())), true);
  };
  const remove = (scope: Scope) => {
    const [account, cal] = split(event!.calendar);
    return run(() => removeEvent(account, cal, event!.id, scope));
  };
  const problem = (field: string, text: string) => { setError({ field, text }); focusField(field); };
  const onSave = () => {
    if (!editable) return;
    if (!title.trim()) return problem("ev-title", "Give the event a title.");
    if (!start) return problem("ev-start", "Pick when the event starts.");
    if (!end) return problem("ev-end", "Pick when the event ends.");
    if (allDay ? end < start : Date.parse(instant(end, event?.end)) <= Date.parse(instant(start, event?.start))) return problem("ev-end", "The event has to end after it starts.");
    const bad = picked !== undefined ? reminderProblem(reminder) : null;
    if (bad) { setError(bad); focusField(bad.field!); return; }
    if (event?.series_id) setAsk("save"); else void save("this");
  };

  return (
    <Panel label={event ? "Event" : "New event"} title={event ? (editable ? "Edit event" : "Event") : "New event"} error={error} busy={busy} onClose={onClose} onSubmit={onSave} onEdit={() => setError(null)}
      footer={editable && (
        <>
          <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy}>{event ? "Save changes" : "Create event"}</button>
          {stale && <button type="button" className={styles.btn} onClick={() => { onChanged(); onClose(); }}>Reload event</button>}
          {event && <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => setAsk(event.series_id ? "delete" : "confirm")}>Delete</button>}
        </>
      )}>
        {event === null && writable.length === 0 && <p className={styles.err} role="alert">No connected calendar can take new events. Connect one in Settings.</p>}
        <div className={styles.field}><label htmlFor="ev-title">Title</label><input id="ev-title" maxLength={300} {...invalidProps(error, "ev-title")} value={title} disabled={!editable} onChange={e => setTitle(e.target.value)} /></div>
        {event === null ? (
          <div className={styles.field}>
            <label htmlFor="ev-cal">Calendar</label>
            <select id="ev-cal" value={calendar} onChange={e => setCalendar(e.target.value)}>
              {writable.map(c => <option key={c.key} value={c.key}>{c.name}</option>)}
            </select>
          </div>
        ) : <p className={styles.hint} style={{ margin: 0 }}>Calendar: {current?.name ?? "no longer connected"}{editable ? "" : ". This calendar is read only."}</p>}
        <label className={styles.switch}><input type="checkbox" checked={allDay} disabled={!editable} onChange={e => flip(e.target.checked)} />All day</label>
        <div className={styles.field}><label htmlFor="ev-start">{allDay ? "Starts on" : "Starts"}</label><DateField id="ev-start" {...invalidProps(error, "ev-start")} mode={allDay ? "date" : "datetime"} zone={zone} value={start} disabled={!editable} onChange={setStart} /></div>
        <div className={styles.field}><label htmlFor="ev-end">{allDay ? "Ends on" : "Ends"}</label><DateField id="ev-end" {...invalidProps(error, "ev-end")} mode={allDay ? "date" : "datetime"} zone={zone} value={end} disabled={!editable} onChange={setEnd} partner={start} /></div>
        {event === null && (
          <div className={styles.field}>
            <label htmlFor="ev-repeat">Repeat</label>
            <select id="ev-repeat" value={repeat} onChange={e => setRepeat(e.target.value as Repeat | "")}>{REPEATS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}</select>
          </div>
        )}
        <div className={styles.field}><label htmlFor="ev-desc">Description</label><textarea id="ev-desc" maxLength={20000} value={description} disabled={!editable} onChange={e => setDescription(e.target.value)} /></div>
        {editable && <ReminderPicker value={reminder} channels={channels} anchor="event" hasDate zone={zone} allDay={allDay} error={error} onChange={setPicked} onOpenChannels={onOpenChannels} />}
        {event && <NoteBox kind="event" noteKey={event.key} label="OmniKrux note" hint="Stays in OmniKrux. It is not sent to the calendar." />}
        {ask && (
          <div className={styles.dialog} role="alertdialog" aria-label={ask === "confirm" ? "Delete event" : "Which events?"}>
            <span>{ask === "confirm" ? "Delete this event? This cannot be undone." : ask === "delete" ? "Delete only this event, or all events in the series?" : "Change only this event, or all events in the series?"}</span>
            <div className={styles.row}>
              {ask === "confirm" ? <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => void remove("this")}>Yes, delete event</button> : (
                <>
                  <button type="button" className={styles.btn} disabled={busy} onClick={() => void (ask === "save" ? save("this") : remove("this"))}>{ask === "delete" ? "Delete this event" : "This event"}</button>
                  <button type="button" className={styles.btn} disabled={busy} onClick={() => void (ask === "save" ? save("all") : remove("all"))}>{ask === "delete" ? "Delete all events" : "All events"}</button>
                </>
              )}
              <button type="button" className={styles.btn} autoFocus onClick={() => setAsk(null)}>Cancel</button>
            </div>
          </div>
        )}
    </Panel>
  );
}
