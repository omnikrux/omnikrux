import { useEffect, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { ChangedNotice, isChanged } from "../../api/Changed";
import { saveColumns } from "../api/client";
import { useReread } from "../api/reread";
import type { BoardColumn, TaskOut } from "../api/types";
import styles from "../Calendar.module.css";
import { useDiscardGuard } from "../Panel";
import w from "./Workflow.module.css";

interface Draft { id: string; key: string | null; name: string }
interface Props { columns: BoardColumn[]; tasks: TaskOut[]; onClose(): void }
let counter = 0;

/** The board's columns as editable ones: rename, reorder (drag, or the arrow keys on the grip), add, remove. */
export default function ColumnsEdit({ columns, tasks, onClose }: Props) {
  const client = useQueryClient();
  const reread = useReread();
  const [draft, setDraft] = useState<Draft[]>(() => columns.map(c => ({ id: c.key, key: c.key, name: c.name })));
  const [move, setMove] = useState<Record<string, string>>({});
  const [asking, setAsking] = useState<string | null>(null); // the draft id being removed, waiting for where its tasks go
  const [error, setError] = useState<string | null>(null);
  const [refused, setRefused] = useState<unknown>(null);
  const [version, setVersion] = useState(columns[0]?.version); // from when this opened; a refresh behind the edits never moves it
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState("");
  const dragged = useRef<string | null>(null);
  const root = useRef<HTMLDivElement>(null);
  const last = columns[columns.length - 1]?.key;
  const count = (key: string | null) => (key ? tasks.filter(t => t.column === key).length : 0);
  const nameOf = (key: string) => draft.find(c => c.key === key)?.name.trim() || columns.find(c => c.key === key)?.name || key;

  const focus = (id: string, what: "grip" | "name") => requestAnimationFrame(() => root.current?.querySelector<HTMLElement>(`[data-col="${id}"] [data-${what}]`)?.focus());
  const shift = (id: string, by: number) => setDraft(d => {
    const i = d.findIndex(c => c.id === id), j = i + by;
    if (i < 0 || j < 0 || j >= d.length) return d;
    const next = [...d];
    [next[i], next[j]] = [next[j], next[i]];
    setSaid(`${next[j].name || "Column"} is now ${j + 1} of ${d.length}`);
    return next;
  });
  const rename = (id: string, name: string) => setDraft(d => d.map(c => (c.id === id ? { ...c, name } : c)));
  const add = () => { const id = `new-${++counter}`; setDraft(d => [...d.slice(0, -1), { id, key: null, name: "" }, ...d.slice(-1)]); focus(id, "name"); }; // a new column goes before Done, which keeps the done role
  const remove = (c: Draft) => {
    if (draft.length < 2) return;
    // Only a column that exists can hold tasks. The last one may hold older done tasks the board does not show, so it always asks.
    if (c.key && (count(c.key) > 0 || c.key === last)) { setAsking(c.id); return; }
    drop(c, "");
  };
  const drop = (c: Draft, target: string) => {
    setDraft(d => d.filter(x => x.id !== c.id));
    if (c.key) setMove(m => ({ ...m, [c.key as string]: target }));
    setAsking(null);
    setSaid(`${c.name || "Column"} removed`);
  };

  const names = draft.map(c => c.name.trim());
  const problem = names.some(n => !n) ? "Every column needs a name." : new Set(names.map(n => n.toLowerCase())).size !== names.length ? "Every column needs its own name." : null;
  // The last column is the done role. Another column taking it reopens the tasks now in it.
  // shortcut: counts the tasks the board has loaded (older done ones only when "Show older" was used), when the server can count them.
  const reopen = last && draft.at(-1)?.key !== last && draft.some(c => c.key === last) ? count(last) : 0;
  async function save(sure = false, v = version) {
    if (problem) return setError(problem);
    if (reopen > 0 && !sure) return setConfirming(true);
    setConfirming(false);
    setBusy(true);
    setError(null);
    // A removed column with nothing in it needs no target; the others were asked.
    // A column the other person removed no longer exists: send it as a new one, not under its old key.
    const fresh = new Set(columns.map(c => c.key));
    const mine = draft.map(c => (c.key && fresh.has(c.key) ? c : { ...c, key: null }));
    const keep = new Set(mine.map(c => c.key));
    const fallback = mine.find(c => c.key)?.key ?? "";
    const moves: Record<string, string> = {};
    for (const c of columns) if (!keep.has(c.key)) moves[c.key] = keep.has(move[c.key]) ? move[c.key] : fallback;
    await send({ columns: mine.map((c, i) => ({ key: c.key, name: names[i] })), move: moves }, v);
  }
  async function send(body: { columns: { key: string | null; name: string }[]; move: Record<string, string> }, v: string | undefined) {
    setBusy(true);
    setRefused(null);
    try {
      await saveColumns({ ...body, version: v });
      await client.invalidateQueries({ queryKey: ["calendar"] });
      onClose();
    } catch (err) {
      if (isChanged(err)) { setRefused(err); void client.invalidateQueries({ queryKey: ["calendar"] }); } else setError(failure(err));
      setBusy(false);
    }
  }

  const remaining = (c: Draft) => draft.filter(x => x.key && x.id !== c.id);

  const changed = draft.length !== columns.length || draft.some((c, i) => c.key !== columns[i]?.key || c.name !== columns[i]?.name);
  const guard = useDiscardGuard(changed, onClose);
  const discarding = guard.asking;
  useEffect(() => { root.current?.querySelector<HTMLElement>("[data-name]")?.focus(); }, []); // so Escape works at once
  const cancel = guard.close;

  return (
    <div className={w.edit} ref={root} onKeyDown={e => { if (e.key === "Escape" && !busy && !confirming) { e.stopPropagation(); if (discarding) guard.keep(); else cancel(); } }}>
      <div className={w.bar}>
        <button type="button" className={styles.btn} onClick={add} disabled={draft.length >= 12}>+ Add column</button>
        {(error ?? problem) && <p role="alert" className={styles.err}>{error ?? problem}</p>}
        <span className={w.spacer} />
        <button type="button" className={styles.btn} onClick={cancel} disabled={busy}>Cancel</button>
        <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} onClick={() => void save()} disabled={busy || !!problem}>Save workflow</button>
      </div>
      <ChangedNotice error={refused} busy={busy} reread={reread}
        onLoad={() => { setDraft(columns.map(c => ({ id: c.key, key: c.key, name: c.name }))); setMove({}); setVersion(columns[0]?.version); setRefused(null); }}
        onKeep={() => void save(true, columns[0]?.version)} />
      {discarding && (
        <div className={styles.dialog} role="alertdialog" aria-label="Unsaved changes">
          <span>Close without saving? Your changes to the workflow will be lost.</span>
          <div className={styles.row}>
            <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={guard.discard}>Close without saving</button>
            <button type="button" className={styles.btn} autoFocus onClick={() => { guard.keep(); root.current?.querySelector<HTMLElement>("[data-name]")?.focus(); }}>Keep editing</button>
          </div>
        </div>
      )}
      <p className={w.note}>The last column is the done column. Escape cancels.</p>
      <div className={w.cols} style={{ gridTemplateColumns: `repeat(${draft.length}, minmax(190px, 1fr))` }}>
        {draft.map((c, i) => (
          <section key={c.id} data-col={c.id} className={w.col} aria-label={c.name || "New column"}
            onDragOver={e => { if (dragged.current) e.preventDefault(); }}
            onDrop={e => { e.preventDefault(); const from = dragged.current; dragged.current = null; if (!from || from === c.id) return; setDraft(d => { const a = d.findIndex(x => x.id === from), b = d.findIndex(x => x.id === c.id); const next = [...d]; next.splice(b, 0, next.splice(a, 1)[0]); return next; }); }}>
            <header className={w.head}>
              <button type="button" data-grip className={w.grip} draggable aria-label={`Move ${c.name || "new column"}, column ${i + 1} of ${draft.length}. Arrow keys move it.`}
                onDragStart={() => { dragged.current = c.id; }} onDragEnd={() => { dragged.current = null; }}
                onKeyDown={e => {
                  if (e.key === "ArrowLeft" || e.key === "ArrowUp") { e.preventDefault(); shift(c.id, -1); focus(c.id, "grip"); }
                  else if (e.key === "ArrowRight" || e.key === "ArrowDown") { e.preventDefault(); shift(c.id, 1); focus(c.id, "grip"); }
                }}>
                <svg viewBox="0 0 10 16" width="10" height="16" aria-hidden="true">{[3, 8, 13].flatMap(y => [2.5, 7.5].map(x => <circle key={`${x}${y}`} cx={x} cy={y} r="1.3" fill="currentColor" />))}</svg>
              </button>
              <input data-name className={w.name} aria-label={`Name of column ${i + 1}`} maxLength={40} value={c.name} placeholder="Column name" onChange={e => rename(c.id, e.target.value)} />
              <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Remove ${c.name || "new column"}`} disabled={draft.length < 2} onClick={() => remove(c)}>×</button>
            </header>
            {i === draft.length - 1 && <p className={w.note}>Tasks here count as done.</p>}
            {c.key && count(c.key) > 0 && <p className={w.note}>{count(c.key)} {count(c.key) === 1 ? "task" : "tasks"}</p>}
            {asking === c.id && c.key && (
              <div className={w.ask} role="group" aria-label={`Where do the tasks of ${c.name || "this column"} go?`}>
                <label htmlFor={`mv-${c.id}`}>{count(c.key) > 0 ? `Its ${count(c.key)} ${count(c.key) === 1 ? "task goes" : "tasks go"} to` : "Any older tasks go to"}</label>
                <select id={`mv-${c.id}`} defaultValue={remaining(c)[Math.max(0, i - 1)]?.key ?? remaining(c)[0]?.key ?? ""} data-target>
                  {remaining(c).map(x => <option key={x.id} value={x.key as string}>{nameOf(x.key as string)}</option>)}
                </select>
                <div className={w.askBtns}>
                  <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={() => drop(c, (root.current?.querySelector<HTMLSelectElement>(`#mv-${c.id}`)?.value) ?? "")}>Remove column</button>
                  <button type="button" className={styles.btn} onClick={() => setAsking(null)}>Keep it</button>
                </div>
              </div>
            )}
          </section>
        ))}
      </div>
      {confirming && (
        <div className={styles.dialog} role="alertdialog" aria-label="Reopen done tasks">
          <span>Moving the done role to {draft.at(-1)!.name.trim()} reopens {reopen} done {reopen === 1 ? "task" : "tasks"}. Save anyway?</span>
          <div className={styles.row}>
            <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => void save(true)}>Yes, reopen them and save</button>
            <button type="button" className={styles.btn} autoFocus onClick={() => setConfirming(false)}>Cancel</button>
          </div>
        </div>
      )}
      <div role="status" className={w.sr}>{said}</div>
    </div>
  );
}
