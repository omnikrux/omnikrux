import { useState } from "react";
import { failure } from "../../api/http";
import { createWindow, removeWindow, setReminder, updateWindow } from "../api/client";
import { useReminder } from "../api/hooks";
import type { ChannelsOut, ReminderIn, RotaWeekOut, TaskOut, WindowIn, WindowOut } from "../api/types";
import styles from "../Calendar.module.css";
import ReminderPicker, { reminderIn } from "../board/ReminderPicker";
import { addDays, fromZoned, onCallAt, zonedParts } from "../time";

const two = (n: number) => String(n).padStart(2, "0");
const local = (iso: string, zone: string) => { const p = zonedParts(new Date(iso), zone); return `${p.y}-${two(p.m)}-${two(p.d)}T${two(p.h)}:${two(p.min)}`; };
const utc = (value: string, zone: string) => {
  const [y, m, d, h, min] = value.split(/[-T:]/).map(Number);
  return fromZoned(y, m, d, h, min, zone).toISOString().replace(/\.\d{3}Z$/, "Z");
};

interface Props {
  window: WindowOut | null;
  kind: "maintenance" | "freeze";
  day: string;
  zone: string;
  rota: RotaWeekOut[];
  tasks: TaskOut[];
  channels: ChannelsOut | undefined;
  onOpenChannels(): void;
  onClose(): void;
  onChanged(): void;
}

export default function WindowPanel({ window: w, kind, day, zone, rota, tasks, channels, onOpenChannels, onClose, onChanged }: Props) {
  const freeze = kind === "freeze";
  const m = w?.kind === "maintenance" ? w : null;
  const f = w?.kind === "freeze" ? w : null;
  const [title, setTitle] = useState(w?.title ?? "");
  const [start, setStart] = useState(m ? local(m.starts_at, zone) : f ? f.start_date : freeze ? day : `${day}T22:00`);
  const [end, setEnd] = useState(m ? local(m.ends_at, zone) : f ? f.end_date : freeze ? addDays(day, 6) : `${day}T23:00`);
  const [changeRef, setChangeRef] = useState(m?.change_ref ?? "");
  const [systems, setSystems] = useState(m?.systems ?? []);
  const [appliesTo, setAppliesTo] = useState(f?.applies_to ?? "");
  const [exceptions, setExceptions] = useState(f?.exceptions ?? "");
  const [notes, setNotes] = useState(w?.notes ?? "");
  const [linked, setLinked] = useState(m?.linked_task_id ?? "");
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const stored = useReminder("window", w?.id ?? null);
  const [picked, setPicked] = useState<ReminderIn | null | undefined>(undefined);
  const reminder = picked !== undefined ? picked : reminderIn(stored.data);

  const startAt = freeze ? null : start ? utc(start, zone) : null;
  const then = startAt ? onCallAt(rota, new Date(startAt), zone) : f ? onCallAt(rota, fromZoned(...(f.start_date.split("-").map(Number) as [number, number, number]), 12, 0, zone), zone) : null;
  const setSystem = (i: number, patch: Partial<{ name: string; impact: string }>) => setSystems(s => s.map((x, j) => (j === i ? { ...x, ...patch } : x)));

  const run = async (work: () => Promise<WindowOut | void>, withReminder = false) => {
    setBusy(true);
    setError(null);
    try {
      const saved = await work();
      if (withReminder && saved && picked !== undefined) await setReminder("window", saved.id, picked);
      onChanged();
      onClose();
    } catch (err) { setError(failure(err)); setConfirm(false); } finally { setBusy(false); }
  };
  const save = () => {
    if (!title.trim()) return setError("Give it a title.");
    if (freeze ? end < start : !start || !end || utc(end, zone) <= utc(start, zone)) return setError(freeze ? "The freeze has to end on or after its first day." : "The window has to end after it starts.");
    const body: WindowIn = freeze
      ? { kind, title: title.trim(), start_date: start, end_date: end, applies_to: appliesTo.trim() || null, exceptions: exceptions.trim() || null, notes }
      : { kind, title: title.trim(), starts_at: utc(start, zone), ends_at: utc(end, zone), change_ref: changeRef.trim() || null,
          systems: systems.filter(s => s.name.trim()).map(s => ({ name: s.name.trim(), impact: s.impact.trim() })), linked_task_id: linked || null, notes };
    return run(() => (w ? updateWindow(w.id, body) : createWindow(body)), true);
  };
  const noun = freeze ? "freeze" : "window";

  return (
    <aside className={styles.panel} role="dialog" aria-label={w ? (freeze ? "Freeze" : "Window") : freeze ? "New freeze" : "New window"}>
      <div className={styles.panelHead}>
        <h2>{w ? (freeze ? "Edit freeze" : "Edit window") : freeze ? "New freeze" : "New maintenance window"}</h2>
        <button type="button" className={styles.btn} onClick={onClose}>Close</button>
      </div>
      <div className={styles.panelBody}>
        {freeze && <p className={styles.hint} style={{ margin: 0 }}>No planned changes while this is on. It shows as a red band on every calendar view and the rota keeps running.</p>}
        <div className={styles.field}><label htmlFor="w-title">Title</label><input id="w-title" value={title} onChange={e => setTitle(e.target.value)} /></div>
        <div className={styles.field}><label htmlFor="w-start">{freeze ? "First day" : "Starts"}</label><input id="w-start" type={freeze ? "date" : "datetime-local"} value={start} onChange={e => setStart(e.target.value)} /></div>
        <div className={styles.field}><label htmlFor="w-end">{freeze ? "Last day" : "Ends"}</label><input id="w-end" type={freeze ? "date" : "datetime-local"} value={end} onChange={e => setEnd(e.target.value)} /></div>
        {freeze ? (
          <>
            <div className={styles.field}><label htmlFor="w-applies">Applies to</label><input id="w-applies" value={appliesTo} onChange={e => setAppliesTo(e.target.value)} /></div>
            <div className={styles.field}><label htmlFor="w-exc">Exceptions</label><input id="w-exc" value={exceptions} onChange={e => setExceptions(e.target.value)} /></div>
          </>
        ) : (
          <>
            <div className={styles.field}><label htmlFor="w-ref">Change ref</label><input id="w-ref" value={changeRef} onChange={e => setChangeRef(e.target.value)} /></div>
            <div className={styles.field}>
              <span>Affected systems</span>
              {systems.map((s, i) => (
                <div key={i} className={styles.row}>
                  <input style={{ flex: 1 }} aria-label={`System ${i + 1} name`} value={s.name} onChange={e => setSystem(i, { name: e.target.value })} />
                  <input style={{ flex: 1 }} aria-label={`System ${i + 1} impact`} value={s.impact} onChange={e => setSystem(i, { impact: e.target.value })} />
                  <button type="button" className={styles.btn} aria-label={`Remove system ${i + 1}`} onClick={() => setSystems(x => x.filter((_, j) => j !== i))}>Remove</button>
                </div>
              ))}
              <button type="button" className={styles.btn} onClick={() => setSystems(x => [...x, { name: "", impact: "" }])}>Add system</button>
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
        <ReminderPicker value={reminder} channels={channels} anchor="window" hasDate zone={zone} onChange={setPicked} onOpenChannels={onOpenChannels} />
        <div className={styles.field}><label htmlFor="w-notes">Notes</label><textarea id="w-notes" value={notes} onChange={e => setNotes(e.target.value)} /></div>
        {error && <p className={styles.err} role="alert">{error}</p>}
        {confirm && w && (
          <div className={styles.dialog} role="alertdialog" aria-label={freeze ? "Remove freeze" : "Cancel window"}>
            <span>{freeze ? "Remove this freeze? Its reminder goes with it." : "Cancel this window? Its reminder goes with it."}</span>
            <div className={styles.row}>
              <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => void run(() => removeWindow(w.id))}>{freeze ? "Remove freeze" : "Cancel window"}</button>
              <button type="button" className={styles.btn} autoFocus onClick={() => setConfirm(false)}>Keep {noun}</button>
            </div>
          </div>
        )}
      </div>
      <div className={styles.panelFoot}>
        <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy} onClick={() => void save()}>{freeze ? "Save freeze" : "Save window"}</button>
        {w && <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={() => setConfirm(true)}>{freeze ? "Remove freeze" : "Cancel window"}</button>}
      </div>
    </aside>
  );
}
