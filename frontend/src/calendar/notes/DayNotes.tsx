import { useContext, useEffect, useRef, useState } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { SignedIn } from "../../api/session";
import { ChangedNotice, isChanged } from "../../api/Changed";
import { getNote, saveNote } from "../api/client";
import type { TaskOut } from "../api/types";
import styles from "../Calendar.module.css";

/** A private note, kept in OmniKrux only: it is never sent to a calendar provider. */
/** `onDirty` says whether the box holds text that is not saved yet, so a panel can ask before it closes. */
export function NoteBox(props: Parameters<typeof Box>[0]) {
  // A new day or event is a new box, so the last one's text never shows under the new heading.
  return <Box key={props.noteKey} {...props} />;
}

// A refused note outlives its box: leaving the day must not drop the words or the notice.
const held = new Map<string, { text: string; version: string | undefined; error: unknown }>();

function Box({ kind, noteKey, label, hint, onDirty }: { kind: "day" | "event"; noteKey: string; label: string; hint: string; onDirty?(dirty: boolean): void }) {
  const client = useQueryClient();
  const saved = useQuery({ queryKey: ["calendar", "note", kind, noteKey], queryFn: () => getNote(kind, noteKey) });
  // Null until the person types: the box shows the stored text itself, so an untouched box can never save over it.
  const id = `${useContext(SignedIn)?.id ?? ""}:${kind}:${noteKey}`; // the person is part of the key: the next one in this tab never sees these words
  const [draft, setDraft] = useState<string | null>(() => held.get(id)?.text ?? null);
  // The stamp of the note when typing began: a refresh behind the typed words must not move it.
  const base = useRef<string | undefined>(held.get(id)?.version);
  const [refused, setRefused] = useState<unknown>(() => { const e = held.get(id)?.error; return isChanged(e) ? e : null; });
  const text = draft ?? saved.data?.text ?? "";
  const [state, setState] = useState<"idle" | "saving" | "saved" | string>(() => { const e = held.get(id)?.error; return typeof e === "string" ? e : "idle"; });
  const save = async (version = base.current, words = text) => {
    setState("saving");
    setRefused(null);
    held.set(id, { text: words, version, error: null }); // kept until the server has it, so a failed save never loses the words
    try {
      const out = await saveNote(kind, noteKey, words, version);
      client.setQueryData(["calendar", "note", kind, noteKey], out);
      // Words typed during the save stay.
      setDraft(d => (d === words ? null : d));
      base.current = out.version; // words typed during the save are still unsaved: they start from this stamp
      const h = held.get(id);
      if (h?.text === words) held.delete(id); else if (h) held.set(id, { ...h, version: out.version });
      setState("saved");
    } catch (err) {
      if (isChanged(err)) { held.set(id, { text: words, version, error: err }); setRefused(err); setState("idle"); void client.invalidateQueries({ queryKey: ["calendar", "note", kind, noteKey] }); } else { const msg = failure(err); if (held.has(id)) held.set(id, { text: held.get(id)!.text, version, error: msg }); setState(msg); }
    }
  };
  const dirty = saved.data !== undefined && text !== saved.data.text;
  // Leaving the box saves it, so going to the next day never drops what was typed.
  useEffect(() => { onDirty?.(dirty); }, [dirty, onDirty]);
  useEffect(() => () => onDirty?.(false), [onDirty]);
  // Text typed back to what is stored is dropped, so a newer note from elsewhere is not saved over.
  const leave = () => { if (!dirty) setDraft(null); else if (state !== "saving" && !refused) void save(); };
  return (
    <div className={styles.field}>
      <label htmlFor={`note-${kind}`} className={styles.label}>{label}</label>
      <span className={styles.hint}>{hint}</span>
      <textarea id={`note-${kind}`} value={text} disabled={!saved.data} onBlur={leave} onChange={e => { e.stopPropagation(); if (draft === null) base.current = saved.data?.version; setDraft(e.target.value); setState("idle"); const h = held.get(id); if (h) held.set(id, { ...h, text: e.target.value, error: null }); }} />
      <ChangedNotice error={refused} busy={state === "saving"}
        reread={() => client.refetchQueries({ queryKey: ["calendar", "note", kind, noteKey] }, { throwOnError: true })}
        onLoad={() => { held.delete(id); setDraft(null); base.current = undefined; setRefused(null); }}
        onKeep={() => void save(saved.data?.version, text)} />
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
  const [open, setOpen] = useState(false);
  // The grid gets the room: the note is one line with its first words, and opens on a click.
  const saved = useQuery({ queryKey: ["calendar", "note", "day", day], queryFn: () => getNote("day", day) });
  const first = (saved.data?.text ?? "").trim().replace(/\s+/g, " ");
  return (
    <section className={styles.notes} aria-label="Day notes" data-open={open}>
      <button type="button" className={styles.noteLine} aria-expanded={open} onClick={() => setOpen(o => !o)}>
        <b>Notes for {long}</b>
        <span className={styles.noteFirst}>{first || "Add a note"}</span>
        <span className={styles.noteDue}>{due.length === 0 ? "No tasks due" : `${due.length} due`}</span>
      </button>
      {open && (
        <>
          <NoteBox kind="day" noteKey={day} label={`Notes for ${long}`} hint="Stays attached to this day. Only you see it." />
          <div className={styles.stack} style={{ gap: 6 }}>
            <span className={styles.label}>Due {long}</span>
            {due.length === 0 ? <span className={styles.hint}>No tasks due on {long}.</span> : due.map(t => <button key={t.id} type="button" className={styles.link} onClick={() => onTask(t)}>{t.title}</button>)}
          </div>
        </>
      )}
    </section>
  );
}
