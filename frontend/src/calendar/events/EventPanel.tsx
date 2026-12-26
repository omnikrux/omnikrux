import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { failure, HttpError } from "../../api/http";
import { answerEvent, createEvent, editEvent, getEvent, removeEvent, setReminder } from "../api/client";
import { useReminder } from "../api/hooks";
import { useNeeds } from "../../api/useNeeds";
import type { Answer, CalendarOut, ChannelsOut, EventIn, EventOut, EventsOut, ReminderIn, Repeat, Scope } from "../api/types";
import styles from "../Calendar.module.css";
import { DateField } from "../picker/DateField";
import { addMinutes, readValue, writeValue } from "../../design/when";
import ReminderPicker, { reminderIn, reminderProblem } from "../board/ReminderPicker";
import Panel, { focusField, invalidProps, type FormError } from "../Panel";
import { NoteBox } from "../notes/DayNotes";
import { addDays, fromZoned, plusMinutes, zonedParts } from "../time";
import { defaultReminder } from "../board/ReminderPicker";
import DayPreview from "./DayPreview";
import { TEAM_LINE } from "../side/CalendarList";
import { addGuests, AnswerBar, GuestField, GuestList } from "./Guests";

const two = (n: number) => String(n).padStart(2, "0");
const local = (iso: string, zone: string) => { const p = zonedParts(new Date(iso), zone); return `${p.y}-${two(p.m)}-${two(p.d)}T${two(p.h)}:${two(p.min)}`; };
const utc = (value: string, zone: string) => {
  const [y, m, d, h, min] = value.split(/[-T:]/).map(Number);
  return fromZoned(y, m, d, h, min, zone).toISOString().replace(/\.\d{3}Z$/, "Z");
};
const REPEATS: [Repeat | "", string][] = [["", "None"], ["daily", "Daily"], ["weekly", "Weekly"], ["monthly", "Monthly"], ["yearly", "Yearly"]];
type EndKind = "never" | "date" | "count";
interface Ends { kind: EndKind; until: string; count: string }
const whenText = (value: string, allDay: boolean, zone: string) => (allDay
  ? new Date(`${value.slice(0, 10)}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC" })
  : new Date(value).toLocaleString("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric", hour: "2-digit", minute: "2-digit", timeZone: zone }));
const split = (key: string): [string, string] => { const i = key.indexOf("/"); return [key.slice(0, i), key.slice(i + 1)]; };

interface Props {
  calendars: CalendarOut[]; /** The server answered and no calendar is connected. */ none?: boolean; event: EventOut | null; day: string; time?: string; /** How long a new event lasts; 60 when not given. */ minutes?: number; zone: string; channels: ChannelsOut | undefined;
  onOpenChannels(): void; onOpenSettings(): void; onClose(): void; onChanged(): void; onDeleted?(event: EventOut, scope: Scope): void;
}

export default function EventPanel({ calendars, none, event: opened, day, time, minutes, zone, channels, onOpenChannels, onOpenSettings, onClose, onChanged, onDeleted }: Props) {
  // A new event that was saved but whose reminder was refused turns into an edit of the saved one.
  const [made, setMade] = useState<EventOut | null>(null);
  const event = opened ?? made;
  const client = useQueryClient();
  const writable = calendars.filter(c => c.state === "ok" && c.writable);
  const needs = useNeeds("calendar", "operator", "Calendar");
  const down = calendars.filter(c => c.state === "unreachable");
  const current = event ? calendars.find(c => c.key === event.calendar) : undefined;
  // A person who may not change events reads this one: the role, not only the calendar, decides.
  const locked = event !== null && !!needs;
  const writes = event === null ? writable.length > 0 : current?.writable === true && !locked;
  // Only the organizer changes an event; a guest reads it and answers.
  const invited = !!event?.invited;
  const editable = writes && !invited;
  const [title, setTitle] = useState(event?.title ?? "");
  // Empty until picked: the calendars may still be loading when the panel opens, so the first one is read at save time.
  const [chosen, setCalendar] = useState(event?.calendar ?? "");
  const calendar = chosen || writable[0]?.key || "";
  const [allDay, setAllDay] = useState(event?.all_day ?? false);
  const [start, setStart] = useState(event ? (event.all_day ? event.start : local(event.start, zone)) : `${day}T${time ?? "09:00"}`);
  const [end, setEnd] = useState(event ? (event.all_day ? addDays(event.end, -1) : local(event.end, zone)) : (() => { const e = plusMinutes(day, time ?? "09:00", minutes ?? 60); return `${e.day}T${e.time}`; })());
  const [location, setLocation] = useState(event?.location ?? "");
  // A series made elsewhere has its rule read from the calendar; what the person did not touch is never sent, so a rule this app cannot draw is kept as it is.
  const series = !!event?.series_id;
  const loaded = useQuery({ queryKey: ["calendar", "event-rule", event?.key], enabled: series, queryFn: () => { const [a, c] = split(event!.calendar); return getEvent(a, c, event!.id); } }).data;
  const [repeatEdit, setRepeatEdit] = useState<Repeat | "" | undefined>(undefined);
  const [endsEdit, setEndsEdit] = useState<Ends | undefined>(undefined);
  const repeat: Repeat | "" | "custom" = repeatEdit ?? loaded?.repeat ?? "";
  const ends: Ends = endsEdit ?? { kind: loaded?.until ? "date" : loaded?.count ? "count" : "never", until: loaded?.until ?? "", count: String(loaded?.count ?? 5) };
  const ruleChanged = repeatEdit !== undefined || endsEdit !== undefined;
  const ruleSent = !!repeat && repeat !== "custom" && (!event || ruleChanged);
  const [description, setDescription] = useState(event?.description ?? "");
  const own = (current ?? calendars.find(c => c.key === calendar))?.address;
  const invites = (current ?? calendars.find(c => c.key === calendar))?.invites === true;
  const team = (current ?? calendars.find(c => c.key === calendar))?.provider === "team";
  const before = (event?.guests ?? []).filter(g => !g.organizer).map(g => g.address);
  const [guests, setGuests] = useState(before);
  const [draft, setDraft] = useState("");
  const guestsChanged = invites && (guests.join() !== before.join() || !!draft.trim());
  const hasGuests = before.length > 0 || (invites && guests.length > 0);
  // The answer sent from this panel, over what the event had when it opened.
  const [answered, setAnswered] = useState<EventOut | null>(null);
  const [choice, setChoice] = useState<Answer>("accepted");
  const people = answered?.guests?.length ? answered.guests : event?.guests ?? [];
  const [error, setError] = useState<FormError | null>(null);
  const [ask, setAsk] = useState<"save" | "delete" | "confirm" | "answer" | null>(null);
  const [busy, setBusy] = useState(false);
  // The event changed in the calendar since the panel opened: saving again would overwrite it.
  const [stale, setStale] = useState(false);
  const [noteDirty, setNoteDirty] = useState(false);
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

  const body = (list: string[] | null): EventIn => ({
    ...(list ? { guests: list } : {}),
    title: title.trim(),
    all_day: allDay,
    start: allDay ? start : instant(start, event?.start),
    end: allDay ? addDays(end, 1) : instant(end, event?.end),
    description: description.trim() || null,
    location: location.trim() || null,
    repeat: ruleSent ? (repeat as Repeat) : null,
    until: ruleSent && ends.kind === "date" ? ends.until : null,
    count: ruleSent && ends.kind === "count" ? Number(ends.count) : null,
    zone: ruleSent ? zone : undefined,
  });

  // Moving the start moves the end by the same length, so the event keeps its duration.
  const onStart = (value: string) => {
    const [from, to, next] = [readValue(start), readValue(end), readValue(value)];
    if (next && from && to) {
      const minutes = (to.getTime() - from.getTime()) / 60_000;
      setEnd(writeValue(addMinutes(next, minutes >= 0 ? minutes : allDay ? 0 : 60), allDay ? "date" : "datetime"));
    }
    setStart(value);
  };
  const setEnds = (change: Partial<Ends>) => setEndsEdit({ ...ends, ...change });

  const run = async (work: () => Promise<EventOut | void>, withReminder = false) => {
    setBusy(true);
    setError(null);
    try {
      const saved = await work();
      if (saved && !event) setMade(saved);
      // The grid shows the saved event at once; the reload that follows confirms it. A series is left to the reload.
      if (saved && event && !saved.series_id) client.setQueriesData<EventsOut>({ queryKey: ["calendar", "events"] }, old => old && { ...old, events: old.events.map(x => (x.key === saved.key ? saved : x)) });
      // The event is saved first, so a refused reminder never loses the event.
      if (withReminder && saved && picked !== undefined) {
        try { await setReminder("event", saved.key, picked); } catch (err) { onChanged(); throw new Error(`The event was saved, but its reminder was not: ${failure(err)}`); }
      }
      onChanged();
      onClose();
    } catch (err) {
      setStale(err instanceof HttpError && err.status === 409);
      // A server that does not answer is named, so a person with two accounts knows which one.
      const which = err instanceof HttpError && err.status === 502 ? calendars.find(c => c.key === (event?.calendar ?? calendar))?.name : undefined;
      setError({ text: which ? `${which}: ${failure(err)}` : failure(err) });
      setAsk(null);
    } finally { setBusy(false); }
  };
  // Null leaves the guests as they are; an address still being typed counts.
  const guestList = (): string[] | string | null => {
    if (!guestsChanged) return null;
    return addGuests(guests, draft, own);
  };
  const save = (scope: Scope) => {
    const [account, cal] = split(calendar);
    const list = guestList() as string[] | null;
    return run(() => (event ? editEvent(account, cal, event.id, body(list), scope, { start: event.start, end: event.end }, event.etag) : createEvent(account, cal, body(list))), true);
  };
  const answer = async (value: Answer, scope: Scope) => {
    const [account, cal] = split(event!.calendar);
    setBusy(true);
    setError(null);
    setAsk(null);
    try {
      setAnswered(await answerEvent(account, cal, event!.id, value, scope));
      onChanged();
    } catch (err) { setError({ text: failure(err) }); } finally { setBusy(false); }
  };
  const remove = (scope: Scope) => {
    const [account, cal] = split(event!.calendar);
    return run(async () => { await removeEvent(account, cal, event!.id, scope); onDeleted?.(event!, scope); });
  };
  const problem = (field: string, text: string) => { setError({ field, text }); focusField(field); };
  const onSave = () => {
    // A guest's only change to save is their own reminder.
    if (invited && writes) {
      const bad = picked !== undefined ? reminderProblem(reminder) : null;
      if (bad) { setError(bad); focusField(bad.field!); }
      else if (picked !== undefined) void run(async () => { await setReminder("event", event!.key, picked); });
      return;
    }
    if (!editable) return;
    if (!title.trim()) return problem("ev-title", "Give the event a title.");
    if (!start) return problem("ev-start", "Pick when the event starts.");
    if (!end) return problem("ev-end", "Pick when the event ends.");
    if (allDay ? end < start : Date.parse(instant(end, event?.end)) <= Date.parse(instant(start, event?.start))) return problem("ev-end", "The event has to end after it starts.");
    const bad = picked !== undefined ? reminderProblem(reminder) : null;
    if (bad) { setError(bad); focusField(bad.field!); return; }
    if (ruleSent && ends.kind === "date" && (!ends.until || ends.until < start.slice(0, 10))) return problem("ev-until", "Pick a last day on or after the start.");
    if (ruleSent && ends.kind === "count" && !(Number.isInteger(Number(ends.count)) && Number(ends.count) >= 1 && Number(ends.count) <= 999)) return problem("ev-count", "Give a number of times from 1 to 999.");
    const list = guestList();
    if (typeof list === "string") return problem("ev-guests", list);
    if (series) setAsk("save"); else void save(event && ruleChanged ? "all" : "this");
  };

  // The draft in the day preview: an all-day event covers its whole days, a timed one its clock times; null while a date is missing.
  const draftDay = start.slice(0, 10);
  const stamp = (value: string, edge: "start" | "end") => {
    if (!value) return null;
    const [y, m, d, h, min] = (allDay ? `${edge === "end" ? addDays(value.slice(0, 10), 1) : value.slice(0, 10)}T00:00` : value).split(/[-T:]/).map(Number);
    const at = fromZoned(y, m, d, h, min, zone).getTime();
    return Number.isNaN(at) ? null : at;
  };
  const typed = addGuests(guests, draft, own);
  const told = !invites ? 0 : !guestsChanged ? before.length : typeof typed === "string" ? guests.length : typed.length;
  const count = `${told} ${told === 1 ? "guest" : "guests"}`;
  const notice = !editable || !invites ? null : told ? `${count} will get ${before.length ? "the update" : "an invite"}.` : guestsChanged && before.length ? "The guests you removed will be told." : null;
  const organizer = people.find(g => g.organizer);
  // What deleting sends: a cancellation from the organizer, possibly a "declined" from a guest.
  const farewell = !invites ? "" : invited ? " The organizer may be told you declined." : before.length ? ` ${before.length} ${before.length === 1 ? "guest" : "guests"} will get a cancellation.` : "";
  const dropped = answered?.my_answer === "declined" && current?.provider === "microsoft";

  const question = ask && (
    <div className={styles.dialog} role="alertdialog" aria-label={ask === "confirm" ? "Delete event" : "Which events?"}>
      <span>{ask === "confirm" ? `Delete this event?${farewell}`
        : ask === "answer" ? "Answer only this event, or all events in the series?"
        : ask === "delete" ? `${invited ? "Delete only this event, or all events in the series?" : "Delete only this event, this and the events after it, or all events in the series?"}${farewell}`
        : hasGuests ? (ruleChanged ? "The repeat changed. It applies to all events in the series." : "Change only this event, or all events in the series?")
        : ruleChanged ? "The repeat changed. Apply it from this event on, or to all events in the series?" : "Change only this event, this and the events after it, or all events in the series?"}</span>
      {event && !writes && ask !== "answer" && <p className={styles.err} role="alert">{ask === "save" ? "Could not save" : "Could not delete"}: {current?.state === "unreachable" ? "the calendar server is not reachable. Try again once it answers." : "this calendar cannot be changed right now."}</p>}
      {busy && <span role="status">{ask === "answer" ? "Sending..." : ask === "save" ? "Saving..." : "Deleting..."}</span>}
      <div className={styles.row}>
        {ask === "answer" ? (
          <>
            <button type="button" className={styles.btn} disabled={busy} onClick={() => void answer(choice, "this")}>This event</button>
            <button type="button" className={styles.btn} disabled={busy} onClick={() => void answer(choice, "all")}>All events</button>
          </>
        ) : ask === "confirm" ? <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy || !writes} onClick={() => void remove("this")}>Yes, delete event</button> : (
          <>
            {!(ask === "save" && ruleChanged) && <button type="button" className={styles.btn} disabled={busy || !writes} onClick={() => void (ask === "save" ? save("this") : remove("this"))}>{ask === "delete" ? "Delete this event" : "This event"}</button>}
            {!(ask === "save" ? hasGuests : invited) && <button type="button" className={styles.btn} disabled={busy || !writes} onClick={() => void (ask === "save" ? save("following") : remove("following"))}>{ask === "delete" ? "Delete this and following" : "This and following"}</button>}
            <button type="button" className={styles.btn} disabled={busy || !writes} onClick={() => void (ask === "save" ? save("all") : remove("all"))}>{ask === "delete" ? "Delete all events" : "All events"}</button>
          </>
        )}
        <button type="button" className={styles.btn} autoFocus onClick={() => setAsk(null)}>Cancel</button>
      </div>
    </div>
  );

  if (event === null && writable.length === 0) {
    const reason = needs ?? (down.length > 0 ? `${down.map(c => c.name).join(" and ")} can't be reached right now, so nothing can be added to ${down.length === 1 ? "it" : "them"} yet.` : none ? "Connect one in Settings to add events. Tasks work without one." : "Your connected calendars are read only, or their servers cannot be reached. Connect one you can write to, or ask for Operator access on Calendar.");
    return (
      <Panel label="New event" title="New event" busy={false} onClose={onClose} onSubmit={onClose}
        footer={<>
          {!needs && (down.length > 0 ? <button type="button" data-focus className={`${styles.btn} ${styles.btnPrimary}`} onClick={onChanged}>Try again</button> : <button type="button" data-focus className={`${styles.btn} ${styles.btnPrimary}`} onClick={onOpenSettings}>Connect a calendar</button>)}
          <button type="button" className={styles.btn} data-focus={needs ? true : undefined} onClick={onClose}>Close</button>
        </>}>
        <div className={styles.calm} role="note"><b>{none ? "No calendar is connected yet" : "No calendar can take new events yet"}</b><span>{reason}</span></div>
      </Panel>
    );
  }
  // What a person sees when the event can be read but not changed: values as plain text, nothing greyed out.
  const plain = !editable;
  const kindOf = REPEATS.find(([v]) => v === repeat)?.[1];
  const row = (label: string, value: string | null | undefined) => (value ? <div className={styles.plainRow}><dt>{label}</dt><dd>{value}</dd></div> : null);
  const reminderText = locked ? (stored.data?.fire_at ? whenText(stored.data.fire_at, false, zone) : "None") : null;
  const reasonLine = locked ? <p className={styles.calm} role="note" data-focus tabIndex={-1}><span>{needs} You can read this event, not change it.</span></p> : null;

  return (
    <Panel label={event ? "Event" : "New event"} title={event ? (editable ? "Edit event" : "Event") : "New event"} error={error} busy={busy} dirty={noteDirty || guestsChanged} onClose={onClose} onSubmit={onSave} onEdit={() => setError(null)}
      side={<DayPreview day={draftDay} from={stamp(start, "start")} to={stamp(end, "end")} title={title} allDay={allDay} zone={zone} selfKey={event?.key} draft={writes} calendars={calendars} />}
      footer={writes && (
        <>
          {notice && <span className={styles.footNote} role="status">{notice}</span>}
          {(editable || picked !== undefined) && <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy}>{invited ? "Save reminder" : event ? "Save changes" : "Create event"}</button>}
          {stale && event && <button type="button" className={styles.btn} onClick={() => { onChanged(); onClose(); }}>Discard my changes and reload</button>}
          {event && <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => setAsk(series ? "delete" : "confirm")}>Delete</button>}
        </>
      )}>
        {reasonLine}
        {plain && event && <h3 className={styles.plainTitle}>{event.title}</h3>}
        {!plain && <div className={`${styles.field} ${styles.titleField}`}><label htmlFor="ev-title" className={styles.sr}>Title</label><input id="ev-title" placeholder="Add a title" maxLength={300} {...invalidProps(error, "ev-title")} value={title} disabled={!editable} onChange={e => setTitle(e.target.value)} /></div>}
        {invited && (
          <AnswerBar organizer={organizer?.name || organizer?.address || "someone else"} mine={answered?.my_answer ?? event!.my_answer} sent={!!answered} busy={busy}
            blocked={dropped ? "Your answer: Declined. Outlook usually takes a declined meeting off the calendar; if it is still there later, you can answer again." : current?.state === "unreachable" ? "The calendar server is not reachable, so you cannot answer now" : !current?.writable ? "This calendar is read only, so you cannot answer here" : !current.invites ? "This calendar's server does not send invites, so you cannot answer here" : null}
            onAnswer={value => { if (series) { setChoice(value); setAsk("answer"); } else void answer(value, "this"); }} />
        )}
        {ask === "answer" && question}
        {event === null ? (
          <div className={styles.field}>
            <label htmlFor="ev-cal">Calendar</label>
            <select id="ev-cal" value={calendar} onChange={e => setCalendar(e.target.value)}>
              {writable.map(c => <option key={c.key} value={c.key}>{c.name}</option>)}
            </select>
            {team && <p className={styles.hint} style={{ margin: 0 }}>{TEAM_LINE}</p>}
          </div>
        ) : <p className={styles.hint} style={{ margin: 0 }}>Calendar: {current?.name ?? "no longer connected"}{writes || locked ? "" : current?.state === "unreachable" ? ". Its server is not reachable, so it can't be changed now." : ". This calendar is read only."}</p>}
        {event !== null && team && <p className={styles.hint} style={{ margin: 0 }}>{TEAM_LINE}</p>}
        {plain && event && (
          <dl className={styles.plain}>
            {row("Starts", whenText(event.start, event.all_day, zone))}
            {row("Ends", whenText(event.all_day ? end : event.end, event.all_day, zone))}
            {row("Location", event.location)}
            {series && row("Repeat", kindOf && kindOf !== "None" ? kindOf : "Repeats")}
            {row("Description", event.description)}
            {row("Reminder", reminderText)}
          </dl>
        )}
        {!plain && <>
        <label className={styles.switch}><input type="checkbox" checked={allDay} disabled={!editable} onChange={e => flip(e.target.checked)} />All day</label>
        <div className={styles.field}><label htmlFor="ev-start">{allDay ? "Starts on" : "Starts"}</label><DateField id="ev-start" {...invalidProps(error, "ev-start")} mode={allDay ? "date" : "datetime"} zone={zone} value={start} disabled={!editable} onChange={onStart} /></div>
        <div className={styles.field}><label htmlFor="ev-end">{allDay ? "Ends on" : "Ends"}</label><DateField id="ev-end" {...invalidProps(error, "ev-end")} mode={allDay ? "date" : "datetime"} zone={zone} value={end} disabled={!editable} onChange={setEnd} partner={start} /></div>
        <div className={styles.field}><label htmlFor="ev-loc">Location</label><input id="ev-loc" maxLength={500} value={location} disabled={!editable} onChange={e => setLocation(e.target.value)} /></div>
        </>}
        {editable && team && <p className={styles.note}>No invitations here: guests need a connected account.</p>}
        {editable && !team && (
          <GuestField guests={guests} draft={draft} own={own} error={error} available={invites} onGuests={list => { setGuests(list); setError(null); }} onDraft={setDraft} onProblem={text => problem("ev-guests", text)}
            hint={event ? "Press Enter or comma to add. Guests are told about changes by email." : "Press Enter or comma to add. Guests get an invite by email when you create the event."} />
        )}
        {people.length > 0 && <GuestList guests={people} />}
        {!plain && <>
        <div className={styles.field}>
          <label htmlFor="ev-repeat">Repeat</label>
          <select id="ev-repeat" value={repeat} disabled={!editable || (series && !loaded)} onChange={e => setRepeatEdit(e.target.value as Repeat | "")}>
            {repeat === "custom" && <option value="custom" disabled>Custom (set elsewhere, kept)</option>}
            {(series ? REPEATS.slice(1) : REPEATS).map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select>
        </div>
        {ruleSent || (repeat && repeat !== "custom") ? (
          <div className={styles.field}>
            <label htmlFor="ev-ends">Ends</label>
            <select id="ev-ends" value={ends.kind} disabled={!editable} onChange={e => { const kind = e.target.value as EndKind; setEnds({ kind, until: ends.until || addDays(start.slice(0, 10), 30) }); }}>
              <option value="never">Never</option><option value="date">On a date</option><option value="count">After a number of times in total</option>
            </select>
            {ends.kind === "date" && <DateField id="ev-until" {...invalidProps(error, "ev-until")} mode="date" zone={zone} value={ends.until} disabled={!editable} onChange={v => setEnds({ until: v })} />}
            {ends.kind === "count" && <input id="ev-count" aria-label="Number of times" type="number" min={1} max={999} {...invalidProps(error, "ev-count")} value={ends.count} disabled={!editable} onChange={e => setEnds({ count: e.target.value })} />}
            {ends.kind === "count" && <span className={styles.hint}>Counts every event in the whole series, past ones too.</span>}
          </div>
        ) : null}
        <div className={styles.field}><label htmlFor="ev-desc">Description</label><textarea id="ev-desc" maxLength={20000} value={description} disabled={!editable} onChange={e => setDescription(e.target.value)} /></div>
        </>}
        {writes && <ReminderPicker value={reminder} channels={channels} anchor="event" hasDate zone={zone} allDay={allDay} error={error} onChange={setPicked} onOpenChannels={onOpenChannels} />}
        {event && <NoteBox kind="event" noteKey={event.key} label="OmniKrux note" hint="Stays in OmniKrux. It is not sent to the calendar." onDirty={setNoteDirty} />}
        {ask !== "answer" && question}
    </Panel>
  );
}
