import { useEffect, useRef, useState } from "react";
import { failure } from "../../api/http";
import { moveTask } from "../api/client";
import type { Column, TaskOut } from "../api/types";
import styles from "../Calendar.module.css";

export const COLUMNS: [Column, string][] = [["todo", "To do"], ["doing", "Doing"], ["waiting", "Waiting"], ["done", "Done"]];
const name = (c: Column) => COLUMNS.find(([k]) => k === c)![1];
const dueText = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

interface Props { tasks: TaskOut[]; today: string; shifted?: boolean; onOpen(t: TaskOut): void; onNew(column?: Column): void; onMoved(): void }

export default function Board({ tasks, today, shifted, onOpen, onNew, onMoved }: Props) {
  const [toast, setToast] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [over, setOver] = useState<Column | null>(null);
  const dragged = useRef<TaskOut | null>(null);
  const root = useRef<HTMLDivElement>(null);
  // A moved card is a new element in another column: give the focus to the same arrow on it, so keyboard moves can go on.
  const refocus = useRef<{ id: string; dir: string } | null>(null);
  useEffect(() => {
    const want = refocus.current;
    if (!want) return;
    const card = root.current?.querySelector<HTMLElement>(`[data-task="${want.id}"]`);
    if (!card) return;
    refocus.current = null;
    const arrow = card.querySelector<HTMLButtonElement>(`[data-dir="${want.dir}"]:not(:disabled)`);
    (arrow ?? card.querySelector<HTMLElement>("[data-open]"))?.focus();
  }, [tasks]);
  const timer = useRef<ReturnType<typeof setTimeout>>(undefined);

  const move = async (t: TaskOut, column: Column, dir = "") => {
    if (t.column === column) return;
    setProblem(null);
    try {
      await moveTask(t.id, column);
      if (dir) refocus.current = { id: t.id, dir };
      setToast(`Moved "${t.title}" to ${name(column)}`);
      clearTimeout(timer.current);
      timer.current = setTimeout(() => setToast(null), 4000);
      onMoved();
    } catch (err) { setProblem(failure(err)); }
  };

  return (
    <div ref={root} className={styles.scroll} data-shift={shifted ? "true" : undefined}>
      <div className={styles.stack}>
        <div className={styles.row}>
          <div style={{ flex: 1 }}>
            <h2 style={{ margin: 0, fontSize: 16 }}>One list of tasks, four columns</h2>
            <span className={styles.hint}>Tasks with a due date also show on the calendar</span>
          </div>
          <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} onClick={() => onNew()}>New task</button>
        </div>
        {problem && <p className={styles.err} role="alert">{problem}</p>}
        <div className={styles.board}>
          {COLUMNS.map(([key, label], index) => {
            const cards = tasks.filter(t => t.column === key).sort((a, b) => a.position - b.position);
            return (
              <section key={key} className={styles.col2} aria-label={label} data-over={over === key}
                onDragOver={e => { e.preventDefault(); setOver(key); }} onDragLeave={() => setOver(null)}
                onDrop={e => { e.preventDefault(); setOver(null); if (dragged.current) void move(dragged.current, key); dragged.current = null; }}>
                <header className={styles.row}>
                  <b style={{ flex: 1 }}>{label} <span className={styles.hint}>{cards.length}</span>{key === "doing" && <span className={styles.hint}> (keep it to 3)</span>}</b>
                  <button type="button" className={styles.btn} aria-label={`Add task to ${label}`} onClick={() => onNew(key)}>+</button>
                </header>
                {cards.length === 0 && <span className={styles.hint}>Nothing here.</span>}
                {cards.map(t => {
                  const late = t.column !== "done" && t.due_date !== null && t.due_date < today;
                  const done = t.steps.filter(s => s.done).length;
                  return (
                    <article key={t.id} data-task={t.id} className={styles.card} draggable onDragStart={() => { dragged.current = t; }} onDragEnd={() => { dragged.current = null; setOver(null); }}>
                      <button type="button" data-open className={styles.link} style={{ textDecoration: "none", color: "var(--ink)", fontWeight: 600, overflowWrap: "anywhere", minWidth: 0 }} onClick={() => onOpen(t)}>{t.title}</button>
                      <div className={styles.hint}>
                        {t.label && <span>{t.label} </span>}
                        {t.due_date && <span>Due {dueText(t.due_date)} </span>}
                        {t.steps.length > 0 && <span>{done} of {t.steps.length} steps </span>}
                        {late && <span className={styles.badge}>Overdue</span>}
                      </div>
                      <div className={styles.row}>
                        <button type="button" data-dir="back" className={styles.btn} disabled={index === 0} aria-label={`Move ${t.title} to ${index > 0 ? COLUMNS[index - 1][1] : label}`} onClick={() => void move(t, COLUMNS[index - 1][0], "back")}>‹</button>
                        <button type="button" data-dir="next" className={styles.btn} disabled={index === COLUMNS.length - 1} aria-label={`Move ${t.title} to ${index < COLUMNS.length - 1 ? COLUMNS[index + 1][1] : label}`} onClick={() => void move(t, COLUMNS[index + 1][0], "next")}>›</button>
                      </div>
                    </article>
                  );
                })}
              </section>
            );
          })}
        </div>
        {toast && <div role="status" className={styles.alert}>{toast}</div>}
      </div>
    </div>
  );
}
