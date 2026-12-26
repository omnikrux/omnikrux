import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { ChangedNotice } from "../../api/Changed";
import { failure, HttpError } from "../../api/http";
import { useNeeds } from "../../api/useNeeds";
import { checkTaskReminder, createTask, decideKeyDate, removeTask, setReminder, updateTask } from "../api/client";
import type { ChannelsOut, ChecklistOut, Column, ReminderIn, TaskOut, TasksOut } from "../api/types";
import styles from "../Calendar.module.css";
import { DateField } from "../picker/DateField";
import { fromZoned } from "../time";
import { OwnerPicker } from "../../features/people/OwnerPicker";
import Panel, { focusField, invalidProps, type FormError } from "../Panel";
import ReminderPicker, { reminderIn as asIn, reminderProblem } from "./ReminderPicker";
import { useColumns } from "../api/hooks";
import { useReread } from "../api/reread";

const sameReminder = (a: ReminderIn | null, b: ReminderIn | null) => JSON.stringify(a) === JSON.stringify(b);
const dayText = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
const stamp = (iso: string, zone: string) => new Date(iso).toLocaleString("en-GB", { timeZone: zone, day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" });

interface Props {
  task: TaskOut | null;
  column: Column;
  labels: string[];
  channels: ChannelsOut | undefined;
  checklists: ChecklistOut[];
  zone: string;
  /** A new task is due today unless the person changes it. */
  today: string;
  onOpenSettings(section: "channels"): void;
  onClose(): void;
  onChanged(): void;
}

export default function TaskPanel({ task, column, labels, channels, checklists, zone, today, onOpenSettings, onClose, onChanged }: Props) {
  const client = useQueryClient();
  const needs = useNeeds("calendar", "operator", "Calendar");
  const [id, setId] = useState(task?.id ?? null);
  // The version the form was filled from: the server refuses a save when the task has changed since.
  const [version, setVersion] = useState(task?.version);
  const [title, setTitle] = useState(task?.title ?? "");
  const [col, setCol] = useState<Column>(task?.column ?? column);
  const [due, setDue] = useState(task ? task.due_date ?? "" : today);
  const [label, setLabel] = useState(task?.label ?? "");
  const [notes, setNotes] = useState(task?.notes ?? "");
  const [steps, setSteps] = useState(task?.steps ?? []);
  const [ownerId, setOwnerId] = useState(task?.owner?.id ?? null);
  const [cancelling, setCancelling] = useState(false);
  const keyDate = task?.key_date;
  // Reminders start off; the person turns one on.
  const initial = task ? asIn(task.reminder) : null;
  const [reminder, setReminderValue] = useState<ReminderIn | null>(initial);
  const [touched, setTouched] = useState(false);
  // Counting back from a due date needs a due date; without one only a fixed time or no reminder makes sense.
  const columns = useColumns().data ?? [];
  const finished = col === columns.at(-1)?.key;
  // A finished task has nothing left to remind about.
  const shown = finished ? null : reminder && reminder.when !== "at" && !due ? null : reminder;
  // Answering moves the task, so typed changes would be lost.
  const edited = !!task && (JSON.stringify([title, col, due, label, notes, steps, ownerId]) !== JSON.stringify([task.title, task.column, task.due_date ?? "", task.label ?? "", task.notes, task.steps, task.owner?.id ?? null]) || !sameReminder(shown, asIn(task.reminder)));
  const [error, setError] = useState<FormError | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const from = checklists.find(c => c.id === task?.checklist?.id);
  const last = task?.reminder;

  // A refused save (409) keeps everything typed; the person chooses to load the stored task or save over it.
  const [refused, setRefused] = useState<unknown>(null);
  const reread = useReread();
  const freshTask = () => [["calendar", "tasks"], ["calendar", "tasks", "older"]].flatMap(k => client.getQueryData<TasksOut>(k)?.tasks ?? []).find(t => t.id === id);
  const load = () => {
    const fresh = freshTask();
    if (!fresh) return;
    setTitle(fresh.title); setCol(fresh.column); setDue(fresh.due_date ?? ""); setLabel(fresh.label ?? ""); setNotes(fresh.notes); setSteps(fresh.steps); setOwnerId(fresh.owner?.id ?? null); setVersion(fresh.version);
    setRefused(null); setError(null);
  };
  const save = async (over?: number) => {
    if (!title.trim()) { setError({ field: "tk-title", text: "Give the task a title." }); focusField("tk-title"); return; }
    const bad = sameReminder(shown, id ? asIn(task?.reminder ?? null) : null) ? null : reminderProblem(shown);
    if (bad) { setError(bad); focusField(bad.field!); return; }
    setBusy(true);
    setError(null);
    setRefused(null);
    // An untouched default for a task due very soon would already be in the past: leave it out rather than refuse the save.
    const [y, m, d] = (due || "2000-01-01").split("-").map(Number);
    const stale = !touched && !task && shown?.when === "day_before" && fromZoned(y, m, d - 1, 9, 0, zone) <= new Date();
    const reminderChanged = !sameReminder(shown, id ? asIn(task?.reminder ?? null) : null);
    const body = { title: title.trim(), column: col, due_date: due || null, label: label.trim() || null, notes, steps: steps.filter(s => s.text.trim()).map(s => ({ ...s, text: s.text.trim() })), ...(ownerId !== (task?.owner?.id ?? null) ? { owner_id: ownerId } : {}) };
    try {
      // The server says first whether the reminder would be refused, so a task is never saved without it.
      if (reminderChanged && shown && !stale) await checkTaskReminder(shown, due || null);
      const saved = id ? await updateTask(id, { ...body, version: over ?? version }) : await createTask(body);
      setId(saved.id);
      setVersion(saved.version);
      // The task is saved before its reminder, so a refused reminder never loses the task.
      if (!stale && reminderChanged) await setReminder("task", saved.id, shown);
      onChanged();
      onClose();
    } catch (err) {
      if (err instanceof HttpError && err.status === 409 && id) setRefused({ status: 409, code: "changed" }); // changed elsewhere: keep what was typed, never overwrite the stored copy
      else { setError({ text: failure(err) }); onChanged(); }
    } finally { setBusy(false); }
  };
  const remove = async () => {
    setBusy(true);
    try { await removeTask(id!); onChanged(); onClose(); } catch (err) { setError({ text: failure(err) }); setConfirm(false); } finally { setBusy(false); }
  };
  const decide = async (answer: "kept" | "cancelled") => {
    setBusy(true);
    try { await decideKeyDate(keyDate!.id, id!, answer); onChanged(); onClose(); } catch (err) { setError({ text: failure(err) }); setCancelling(false); onChanged(); } finally { setBusy(false); }
  };
  const setStep = (i: number, patch: Partial<{ text: string; done: boolean }>) => setSteps(s => s.map((x, j) => (j === i ? { ...x, ...patch } : x)));

  return (
    <Panel label={task ? "Task" : "New task"} title={id ? "Task" : "New task"} error={error} locked={!!needs} onClose={onClose} onSubmit={() => void save()} onEdit={() => setError(null)}
      footer={(
        <>
          <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy || !!needs} title={needs ?? undefined}>Save task</button>
          {id && !keyDate && <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={!!needs} title={needs ?? undefined} onClick={() => setConfirm(true)}>Delete task</button>}
        </>
      )}>
        <ChangedNotice error={refused} busy={busy} reread={reread} ready={!!freshTask()} onLoad={load} onKeep={() => { const v = freshTask()?.version; if (v !== undefined) void save(v); }} />
        {keyDate && (
          <div className={styles.dialog} role="group" aria-label="Keep or cancel">
            <span>Do you keep or cancel {keyDate.name}?</span>
            {cancelling ? (
              <div className={styles.dialog} role="alertdialog" aria-label="Cancel the key date">
                <span>Mark {keyDate.name} cancelled? It stops repeating.</span>
                <div className={styles.row}>
                  <button type="button" data-keep className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => void decide("cancelled")}>Yes, it is cancelled</button>
                  <button type="button" data-keep className={styles.btn} autoFocus onClick={() => setCancelling(false)}>Go back</button>
                </div>
              </div>
            ) : (
              <div className={styles.row}>
                <button type="button" data-keep className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy || edited} onClick={() => void decide("kept")}>Kept</button>
                <button type="button" data-keep className={styles.btn} disabled={busy || edited} onClick={() => setCancelling(true)}>Cancelled</button>
              </div>
            )}
            {edited && <span className={styles.hint}>Save your changes first.</span>}
          </div>
        )}
        <div className={styles.field}><label htmlFor="tk-title">Title</label><input id="tk-title" maxLength={200} {...invalidProps(error, "tk-title")} value={title} onChange={e => setTitle(e.target.value)} /></div>
        {task?.link && <p className={styles.hint}><a href={task.link}>From a mail</a></p>}
        <div className={styles.field}>
          <span id="tk-col">Board column</span>
          <div className={styles.segWrap} role="group" aria-labelledby="tk-col">
            {columns.map(({ key: k, name: l }) => <button key={k} type="button" aria-pressed={col === k} onClick={() => setCol(k)}>{l}</button>)}
          </div>
        </div>
        <div className={styles.field}>
          <label htmlFor="tk-due">Due date</label>
          <DateField id="tk-due" mode="date" zone={zone} value={due} onChange={setDue} />
          <span className={styles.hint}>{due ? `${due === today ? "Due today. " : ""}Shows on the calendar on ${dayText(due)}` : "No date, so it stays off the calendar"}</span>
        </div>
        <OwnerPicker name="owner_id" optional className={styles.field} id={ownerId} current={task?.owner?.name} onPick={setOwnerId} />
        <div className={styles.field}>
          <label htmlFor="tk-label">Label</label>
          <input id="tk-label" maxLength={40} list="tk-labels" value={label} onChange={e => setLabel(e.target.value)} />
          <datalist id="tk-labels">{labels.map(l => <option key={l} value={l} />)}</datalist>
        </div>
        {finished ? <p className={styles.hint} style={{ margin: 0 }}>Done tasks have no reminder.</p> : <ReminderPicker value={shown} channels={channels} anchor="task" hasDate={due !== ""} zone={zone} error={error} onChange={v => { setTouched(true); setReminderValue(v); }} onOpenChannels={() => onOpenSettings("channels")} />}
        {last && last.state === "sent" && last.sent_at && <p className={styles.hint} style={{ margin: 0 }}>Sent {stamp(last.sent_at, zone)}{last.late ? " (late)" : ""}</p>}
        {last && last.state === "failed" && <p className={styles.err}>{last.message ?? "The reminder could not be sent."}</p>}
        <div className={styles.field}><label htmlFor="tk-notes">Notes</label><textarea id="tk-notes" maxLength={20000} value={notes} onChange={e => setNotes(e.target.value)} /></div>
        <div className={styles.field}>
          <span>Steps <span className={styles.hint}>{steps.filter(s => s.done).length} of {steps.length} done</span></span>
          {steps.length > 0 && <progress className={styles.meter} aria-label="Steps done" max={steps.length} value={steps.filter(s => s.done).length} />}
          {steps.map((s, i) => (
            <div key={i} className={styles.row}>
              <input type="checkbox" checked={s.done} aria-label={`Step ${i + 1} done`} onChange={e => setStep(i, { done: e.target.checked })} />
              <input id={`tk-step-${i}`} style={{ flex: 1 }} value={s.text} aria-label={`Step ${i + 1}`} maxLength={300} onChange={e => setStep(i, { text: e.target.value })} />
              <button type="button" className={styles.btn} aria-label={`Remove step ${i + 1}`} onClick={() => setSteps(x => x.filter((_, j) => j !== i))}>Remove</button>
            </div>
          ))}
          <button type="button" className={styles.btn} onClick={() => { setSteps(x => [...x, { text: "", done: false }]); focusField(`tk-step-${steps.length}`); }}>Add a step</button>
        </div>
        {from && <p className={styles.hint} style={{ margin: 0 }}>Created by the recurring checklist "{from.title}".</p>}
        {confirm && (
          <div className={styles.dialog} role="alertdialog" aria-label="Delete task">
            <span>Delete this task? This cannot be undone.</span>
            <div className={styles.row}>
              <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => void remove()}>Yes, delete task</button>
              <button type="button" className={styles.btn} autoFocus onClick={() => setConfirm(false)}>Cancel</button>
            </div>
          </div>
        )}
    </Panel>
  );
}
