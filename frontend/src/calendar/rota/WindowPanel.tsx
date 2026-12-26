import { useEffect, useState } from "react";
import { ChangedNotice, GoneNotice, isChanged, isGone } from "../../api/Changed";
import { failure } from "../../api/http";
import { useNeeds } from "../../api/useNeeds";
import { createWindow, quietNames, removeWindow, setReminder, updateWindow } from "../api/client";
import { useReminder } from "../api/hooks";
import { useReread } from "../api/reread";
import { KIND_HINTS, KIND_NAMES, isFreeze, isFreezeWin } from "../api/kinds";
import type { ChannelsOut, ReminderIn, ShiftOut, TaskOut, WindowIn, WindowKind, WindowOut } from "../api/types";
import styles from "../Calendar.module.css";
import { DateField } from "../picker/DateField";
import { readValue, writeValue } from "../../design/when";
import ReminderPicker, { reminderIn, reminderProblem } from "../board/ReminderPicker";
import Panel, { focusField, invalidProps, type FormError } from "../Panel";
import { realDay } from "../route";
import { addDays, fromZoned, zonedParts } from "../time";
import { onCallAt } from "./oncall";

const two = (n: number) => String(n).padStart(2, "0");
const local = (iso: string, zone: string) => { const p = zonedParts(new Date(iso), zone); return `${p.y}-${two(p.m)}-${two(p.d)}T${two(p.h)}:${two(p.min)}`; };
const utc = (value: string, zone: string) => {
  const [y, m, d, h, min] = value.split(/[-T:]/).map(Number);
  return fromZoned(y, m, d, h, min, zone).toISOString().replace(/\.\d{3}Z$/, "Z");
};
// A time the person did not touch keeps the exact instant it had: the wall clock alone cannot tell the two hours of a clock change apart.
const instant = (value: string, original: string | undefined, zone: string) => (original && value === local(original, zone) ? original : utc(value, zone));

// A value the form hands over may be half typed or a day that does not exist (30 February): never throw on it, and never let it roll into March.
export const readable = (value: string, original: string | undefined, zone: string) => {
  try { return realDay(value.slice(0, 10)) && !Number.isNaN(Date.parse(instant(value, original, zone))); } catch { return false; }
};

interface Props {
  window: WindowOut | null;
  /** The saved copy now, from the lists the page keeps fresh; undefined when they do not hold it. */
  live?: WindowOut;
  kind: WindowKind;
  day: string;
  zone: string;
  rota: ShiftOut[];
  tasks: TaskOut[];
  channels: ChannelsOut | undefined;
  onOpenChannels(): void;
  onClose(): void;
  onChanged(): void;
}

export default function WindowPanel({ window: opened, live, kind, day, zone, rota, tasks, channels, onOpenChannels, onClose, onChanged }: Props) {
  const [made, setMade] = useState<WindowOut | null>(null);
  const w = opened ?? made;
  const freeze = isFreeze(kind);
  const kindName = KIND_NAMES[kind];
  const m = w?.kind === "maintenance" ? w : null;
  const seed = (x: WindowOut | null) => {
    const mm = x?.kind === "maintenance" ? x : null;
    const ff = x && isFreezeWin(x) ? x : null;
    return {
      title: x?.title ?? "",
      start: mm ? local(mm.starts_at, zone) : ff ? ff.start_date : freeze ? day : `${day}T22:00`,
      end: mm ? local(mm.ends_at, zone) : ff ? ff.end_date : freeze ? addDays(day, 6) : `${day}T23:00`,
      changeRef: mm?.change_ref ?? "", systems: mm?.systems ?? [], appliesTo: ff?.applies_to ?? "", exceptions: ff?.exceptions ?? "", notes: x?.notes ?? "", linked: mm?.linked_task_id ?? "", quiet: !!mm?.quiet,
    };
  };
  const first = seed(w);
  const [title, setTitle] = useState(first.title);
  const [start, setStart] = useState(first.start);
  const [end, setEnd] = useState(first.end);
  // The end keeps its distance from the start when the start moves.
  const moveStart = (v: string) => {
    const [a, b, c] = [readValue(start), readValue(end), readValue(v)];
    if (a && b && c && b >= a) setEnd(writeValue(new Date(c.getTime() + b.getTime() - a.getTime()), freeze ? "date" : "datetime"));
    setStart(v);
  };
  const [changeRef, setChangeRef] = useState(first.changeRef);
  const [systems, setSystems] = useState(first.systems);
  const [appliesTo, setAppliesTo] = useState(first.appliesTo);
  const [exceptions, setExceptions] = useState(first.exceptions);
  const [notes, setNotes] = useState(first.notes);
  const [linked, setLinked] = useState(first.linked);
  const [quiet, setQuiet] = useState(first.quiet);
  // Which of the typed names Monitoring knows: null while unknown (not asked yet, or Monitoring did not answer).
  const [known, setKnown] = useState<{ allowed: boolean; known: string[]; asked: string } | null>(null);
  const typed = systems.map(s => s.name.trim()).filter(Boolean).slice(0, 50);
  const typedKey = typed.join("\n");
  useEffect(() => {
    if (freeze || !quiet || !typed.length) { setKnown(null); return; }
    let live = true;
    const t = setTimeout(() => { quietNames(typed).then(a => { if (live) setKnown({ ...a, asked: typedKey }); }, () => { if (live) setKnown(null); }); }, 400);
    return () => { live = false; clearTimeout(t); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [freeze, quiet, typedKey]);
  const found = (name: string) => known?.known.some(k => k.trim().toLowerCase() === name.trim().toLowerCase());
  // The saved version this form started from: the opened copy never moves, so a refresh behind typed text changes nothing here.
  const [version, setVersion] = useState(w?.version);
  const [refused, setRefused] = useState<unknown>(null);
  // shortcut: found out when a save finds nothing (404), not from the lists, which cover only part of the calendar; upgrade with a read of the one window.
  const reread = useReread();
  const gone = isGone(refused);
  const load = (x: WindowOut) => {
    const v = seed(x);
    setTitle(v.title); setStart(v.start); setEnd(v.end); setChangeRef(v.changeRef); setSystems(v.systems); setAppliesTo(v.appliesTo); setExceptions(v.exceptions); setNotes(v.notes); setLinked(v.linked); setQuiet(v.quiet);
    setVersion(x.version); setRefused(null);
  };
  const [error, setError] = useState<FormError | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const stored = useReminder("window", w?.id ?? null);
  const [picked, setPicked] = useState<ReminderIn | null | undefined>(undefined);
  const reminder = picked !== undefined ? picked : reminderIn(stored.data);

  const startAt = freeze || !start || !readable(start, m?.starts_at, zone) ? null : utc(start, zone);
  // A freeze is a run of days: whoever is on call at noon of the first day typed in the form.
  const then = startAt ? onCallAt(rota, new Date(startAt)) : freeze && /^\d{4}-\d\d-\d\d$/.test(start) ? onCallAt(rota, fromZoned(...(start.split("-").map(Number) as [number, number, number]), 12, 0, zone)) : null;
  const setSystem = (i: number, patch: Partial<{ name: string; impact: string }>) => setSystems(s => s.map((x, j) => (j === i ? { ...x, ...patch } : x)));

  const run = async (work: () => Promise<WindowOut | void>, withReminder = false) => {
    setBusy(true);
    setError(null);
    setRefused(null);
    try {
      const saved = await work();
      if (saved && !w) { setMade(saved); setVersion(saved.version); } // a retry after a failed reminder is an update with a stamp
      if (saved && w) setVersion(saved.version); // a failed reminder below must not make the retry look like a conflict
      if (withReminder && saved && picked !== undefined) {
        try { await setReminder("window", saved.id, picked); } catch (err) { onChanged(); throw new Error(`Saved, but the reminder was not: ${failure(err)}`); }
      }
      onChanged();
      onClose();
    } catch (err) {
      setRefused(err);
      if (!isChanged(err) && !isGone(err)) setError({ text: failure(err) });
      setConfirm(false);
    } finally { setBusy(false); }
  };
  const save = (v = version) => {
    const problem = (field: string, text: string) => { setError({ field, text }); focusField(field); };
    if (!title.trim()) return problem("w-title", "Give it a title.");
    if (!start) return problem("w-start", "Pick when it starts.");
    if (!end) return problem("w-end", "Pick when it ends.");
    const [from, to] = freeze ? [realDay(start), realDay(end)] : [readable(start, m?.starts_at, zone), readable(end, m?.ends_at, zone)];
    if (!from) return problem("w-start", freeze ? "Start is not a real day. Pick the first day of the freeze." : "Start is not a valid time. Pick a date and a time.");
    if (!to) return problem("w-end", freeze ? "End is not a real day. Pick the last day of the freeze." : "End is not a valid time. Pick a date and a time.");
    if (freeze ? end < start : Date.parse(instant(end, m?.ends_at, zone)) <= Date.parse(instant(start, m?.starts_at, zone))) return problem("w-end", freeze ? "The freeze has to end on or after its first day." : "The window has to end after it starts.");
    const bad = picked !== undefined ? reminderProblem(reminder) : null;
    if (bad) { setError(bad); focusField(bad.field!); return; }
    const body: WindowIn = freeze
      ? { kind, title: title.trim(), start_date: start, end_date: end, applies_to: appliesTo.trim() || null, exceptions: exceptions.trim() || null, notes }
      : { kind, title: title.trim(), starts_at: instant(start, m?.starts_at, zone), ends_at: instant(end, m?.ends_at, zone), change_ref: changeRef.trim() || null,
          systems: systems.filter(s => s.name.trim()).map(s => ({ name: s.name.trim(), impact: s.impact.trim() })), linked_task_id: linked || null, quiet, notes };
    return run(() => (w ? updateWindow(w.id, { ...body, version: v }) : createWindow(body)), true);
  };
  // An error about the title or a date shows right under that field, not at the foot of the panel.
  const own = error?.field?.startsWith("w-") ? error : null;
  const near = (id: string) => own?.field === id ? <p id="panel-error" className={styles.err} role="alert">{own.text}</p> : null;
  const needs = useNeeds("calendar", "operator", "Calendar");
  const noun = freeze ? kindName.toLowerCase() : "maintenance window";

  return (
    <Panel label={`Freezes and maintenance: ${w ? "edit" : "new"} ${noun}`} title={`Freezes and maintenance: ${w ? "edit" : "new"} ${noun}`}
      error={own ? null : error} locked={!!needs} onClose={onClose} onSubmit={() => void save()} onEdit={() => setError(null)}
      footer={(
        <>
          <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy || !!needs || gone} title={needs ?? undefined}>Save {noun}</button>
          {w && <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={!!needs || gone} title={needs ?? undefined} onClick={() => setConfirm(true)}>Delete {noun}</button>}
        </>
      )}>
        {freeze && <p className={styles.hint} style={{ margin: 0 }}>{KIND_HINTS[kind as Exclude<WindowKind, "maintenance">]} It shows as an orange striped band on every calendar view and the rota keeps running.</p>}
        <div className={styles.field}><label htmlFor="w-title">Title</label><input id="w-title" maxLength={200} {...invalidProps(error, "w-title")} value={title} onChange={e => setTitle(e.target.value)} />{near("w-title")}</div>
        <div className={styles.field}><label htmlFor="w-start">{freeze ? "First day" : "Starts"}</label><DateField id="w-start" {...invalidProps(error, "w-start")} mode={freeze ? "date" : "datetime"} zone={zone} value={start} onChange={moveStart} />{near("w-start")}</div>
        <div className={styles.field}><label htmlFor="w-end">{freeze ? "Last day" : "Ends"}</label><DateField id="w-end" {...invalidProps(error, "w-end")} mode={freeze ? "date" : "datetime"} zone={zone} value={end} onChange={setEnd} partner={start} />{near("w-end")}</div>
        {freeze ? (
          <>
            <div className={styles.field}><label htmlFor="w-applies">Applies to</label><input id="w-applies" maxLength={300} placeholder="Production deploys" aria-describedby="w-applies-hint" value={appliesTo} onChange={e => setAppliesTo(e.target.value)} /><span id="w-applies-hint" className={styles.hint}>What is frozen, for example production deploys or the payments service.</span></div>
            <div className={styles.field}><label htmlFor="w-exc">Exceptions</label><input id="w-exc" maxLength={300} placeholder="Security fixes with approval" aria-describedby="w-exc-hint" value={exceptions} onChange={e => setExceptions(e.target.value)} /><span id="w-exc-hint" className={styles.hint}>What may still go ahead, and who approves it.</span></div>
          </>
        ) : (
          <>
            <div className={styles.field}><label htmlFor="w-ref">Change ref</label><input id="w-ref" maxLength={80} value={changeRef} onChange={e => setChangeRef(e.target.value)} /></div>
            <div className={styles.field}>
              <span>Affected systems</span>
              {systems.map((s, i) => (
                <div key={i} className={styles.row}>
                  <input style={{ flex: 1 }} aria-label={`System ${i + 1} name`} maxLength={120} value={s.name} onChange={e => setSystem(i, { name: e.target.value })} />
                  <input style={{ flex: 1 }} aria-label={`System ${i + 1} impact`} maxLength={500} value={s.impact} onChange={e => setSystem(i, { impact: e.target.value })} />
                  <button type="button" className={styles.btn} aria-label={`Remove system ${i + 1}`} onClick={() => setSystems(x => x.filter((_, j) => j !== i))}>Remove</button>
                </div>
              ))}
              <button type="button" className={styles.btn} onClick={() => setSystems(x => [...x, { name: "", impact: "" }])}>Add system</button>
            </div>
            <div className={styles.field}>
              <label><input type="checkbox" checked={quiet} onChange={e => setQuiet(e.target.checked)} /> Keep alerts quiet in Monitoring</label>
              <span className={styles.hint}>Only the projects and checks named above are kept quiet, and only while the window runs. Alerts sent straight from Prometheus or Grafana are not quieted. Needs the Operator role in Monitoring.</span>
              {quiet && known && !known.allowed && <span className={styles.hint} role="status">You do not have the Operator role in Monitoring, so this cannot be saved.</span>}
              {quiet && known?.allowed && systems.filter(s => s.name.trim() && known.asked.split("\n").includes(s.name.trim())).map((s, i) => (
                <span key={i} className={styles.hint} role="status">{s.name.trim()}: {found(s.name) ? "Found in Monitoring" : "Not found in Monitoring, nothing is kept quiet for it"}</span>
              ))}
            </div>
            <div className={styles.field}>
              <label htmlFor="w-task">Linked task</label>
              <select id="w-task" value={linked} onChange={e => setLinked(e.target.value)}>
                <option value="">None</option>
                {tasks.map(t => <option key={t.id} value={t.id}>{t.title}</option>)}
              </select>
            </div>
          </>
        )}
        <p className={styles.hint} style={{ margin: 0 }}>On call {freeze ? "at the start" : "then"}: {then ? then.name : "nobody on the rota"}</p>
        <ReminderPicker value={reminder} channels={channels} anchor="window" hasDate zone={zone} error={error} onChange={setPicked} onOpenChannels={onOpenChannels} />
        <div className={styles.field}><label htmlFor="w-notes">Notes</label><textarea id="w-notes" maxLength={20000} value={notes} onChange={e => setNotes(e.target.value)} /></div>
        <ChangedNotice error={refused} busy={busy} reread={reread} ready={!!live} onLoad={() => { if (live) load(live); }}
          onKeep={() => { if (live) void save(live.version); }} />
        <GoneNotice on={gone} onClose={onClose} />
        {confirm && w && (
          <div className={styles.dialog} role="alertdialog" aria-label={`Delete ${noun}`}>
            <span>Delete this {noun}? Its reminder goes with it.</span>
            <div className={styles.row}>
              <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => void run(() => removeWindow(w.id))}>Yes, delete {noun}</button>
              <button type="button" className={styles.btn} autoFocus onClick={() => setConfirm(false)}>Keep {noun}</button>
            </div>
          </div>
        )}
    </Panel>
  );
}
