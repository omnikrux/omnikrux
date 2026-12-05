import { useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { getNote, saveNote } from "../api/client";
import type { TaskOut } from "../api/types";
import styles from "../Calendar.module.css";

/** A private note, kept in OmniKrux only: it is never sent to a calendar provider. */
/** `onDirty` says whether the box holds text that is not saved yet, so a panel can ask before it closes. */
export function NoteBox({ kind, noteKey, label, hint, onDirty }: { kind: "day" | "event"; noteKey: string; label: string; hint: string; onDirty?(dirty: boolean): void }) {
  const client = useQueryClient();
  const saved = useQuery({ queryKey: ["calendar", "note", kind, noteKey], queryFn: () => getNote(kind, noteKey) });
  const [text, setText] = useState("");
  const [state, setState] = useState<"idle" | "saving" | "saved" | string>("idle");
  // A new day or event starts empty, so the last one's text never shows under the new heading.
  const last = useRef("");
  useEffect(() => { setText(""); setState("idle"); last.current = ""; }, [noteKey]);
  // Take in the stored text only while the box still holds the stored text before it: words typed during a save stay.
  useEffect(() => { if (!saved.data) return; const next = saved.data.text; setText(t => (t === last.current ? next : t)); last.current = next; }, [saved.data]);
  const save = async () => {
    setState("saving");
    try {
      const out = await saveNote(kind, noteKey, text);
      client.setQueryData(["calendar", "note", kind, noteKey], out);
      setState("saved");
    } catch (err) { setState(failure(err)); }
  };
  const dirty = saved.data !== undefined && text !== saved.data.text;
  // Leaving the box saves it, so going to the next day never drops what was typed.
  useEffect(() => { onDirty?.(dirty); }, [dirty, onDirty]);
  useEffect(() => () => onDirty?.(false), [onDirty]);
  const leave = () => { if (dirty && state !== "saving") void save(); };
  return (
    <div className={styles.field}>
      <label htmlFor={`note-${kind}`} className={styles.label}>{label}</label>
      <span className={styles.hint}>{hint}</span>
      <textarea id={`note-${kind}`} value={text} disabled={!saved.data} onBlur={leave} onChange={e => { e.stopPropagation(); setText(e.target.value); setState("idle"); }} />
      <div className={styles.row}>
        <button type="button" className={styles.btn} disabled={!dirty || state === "saving"} onClick={() => void save()}>Save note</button>
        <span className={styles.hint} role="status">{state === "saved" && !dirty ? "Saved" : ""}</span>
        {state !== "idle" && state !== "saving" && state !== "saved" && <p className={styles.err} role="alert">{state}</p>}
      </div>
    </div>
  );
}

export default function DayNotes({ day, tasks, onTask }: { day: string; tasks: TaskOut[]; onTask(t: TaskOut): void }) {
  const long = new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { weekday: "short", day: "numeric", month: "short", timeZone: "UTC" });
  const due = tasks.filter(t => t.due_date === day);
  return (
    <section className={styles.notes} aria-label="Day notes">
      <NoteBox kind="day" noteKey={day} label={`Notes for ${long}`} hint="Stays attached to this day. Only you see it." />
      <div className={styles.stack} style={{ gap: 6 }}>
        <span className={styles.label}>Due {long}</span>
        {due.length === 0 ? <span className={styles.hint}>No tasks due on {long}.</span> : due.map(t => <button key={t.id} type="button" className={styles.link} onClick={() => onTask(t)}>{t.title}</button>)}
      </div>
    </section>
  );
}
