import { useEffect, useRef, useState, type CSSProperties } from "react";
import { failure } from "../../api/http";
import { useNeeds } from "../../api/useNeeds";
import { moveTask } from "../api/client";
import { useColumns, useOlderDone } from "../api/hooks";
import type { Column, TaskOut } from "../api/types";
import styles from "../Calendar.module.css";
import { APP_NAME, type WorkItem } from "../api/work";
import ColumnsEdit from "./ColumnsEdit";

const dueText = (day: string) => new Date(`${day}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });

interface Props { work?: WorkItem[]; onWork?(w: WorkItem): void; tasks: TaskOut[]; today: string; shifted?: boolean; onOpen(t: TaskOut): void; onNew(column?: Column): void; onMoved(): void }

export default function Board({ work = [], onWork, tasks: recent, today, shifted, onOpen, onNew, onMoved }: Props) {
  const needs = useNeeds("calendar", "operator", "Calendar");
  const [toast, setToast] = useState<string | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [over, setOver] = useState<Column | null>(null);
  const [editing, setEditing] = useState(false);
  const cols = useColumns();
  const COLUMNS: [Column, string][] = (cols.data ?? []).map(c => [c.key, c.name]);
  const name = (c: Column) => COLUMNS.find(([k]) => k === c)?.[1] ?? c;
  const lastKey = COLUMNS.at(-1)?.[0];
  // Tasks other apps gave to people: read-only cards, finished in their own app (X158).
  const [showWork, setShowWork] = useState(true);
  const [label, setLabel] = useState<string | null>(null);
  // The board keeps open tasks and done ones of the last 30 days; older done ones come only when asked for.
  const [older, setOlder] = useState(false);
  const olderTasks = useOlderDone(older);
  const olderList = olderTasks.data?.pages.flatMap(p => p.tasks) ?? [];
  const tasks = older ? [...recent, ...olderList] : recent;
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

  const labels = [...new Set(tasks.map(t => t.label).filter((l): l is string => !!l))].sort();
  // A label no task has any more (relabelled or deleted) must not keep the board empty.
  const active = label !== null && labels.includes(label) ? label : null;
  const shown = active ? tasks.filter(t => t.label === active) : tasks;

  return (
    <div ref={root} className={styles.week} data-shift={shifted ? "true" : undefined}>
      <div className={styles.toolbar}>
        {labels.length > 0 && (
          <div className={styles.chips} style={{ marginLeft: 0 }} role="group" aria-label="Filter by label">
            {labels.map(l => <button key={l} type="button" className={styles.chip} aria-pressed={active === l} onClick={() => setLabel(active === l ? null : l)}>{l}</button>)}
          </div>
        )}
        {work.length > 0 && <button type="button" className={styles.chip} aria-pressed={showWork} onClick={() => setShowWork(!showWork)}>{showWork ? "Hide" : "Show"} Compliance and Security tasks</button>}
        {!editing && <button type="button" className={`${styles.btn} ${styles.push}`} disabled={!cols.data || !!needs} title={needs ?? undefined} onClick={() => setEditing(true)}>Edit workflow</button>}
        {!editing && <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} disabled={!!needs} title={needs ?? undefined} onClick={() => onNew(COLUMNS[0]?.[0])}>New task</button>}
      </div>
      {(problem || olderTasks.isError) && <p className={styles.err} role="alert" style={{ padding: "0 18px" }}>{problem ?? failure(olderTasks.error)}</p>}
      {cols.isError && <p className={styles.err} role="alert" style={{ padding: "0 18px" }}>{failure(cols.error)}</p>}
      {editing && cols.data ? <ColumnsEdit columns={cols.data} tasks={tasks} onClose={() => setEditing(false)} /> : (
      <div className={styles.board} style={{ gridTemplateColumns: `repeat(${Math.max(1, COLUMNS.length)}, minmax(200px, 1fr))` }}>
        {COLUMNS.map(([key, title], index) => {
          const cards = shown.filter(t => t.column === key).sort((a, b) => a.position - b.position);
          return (
            <section key={key} className={styles.bcol} aria-label={title} data-over={over === key}
              onDragOver={e => { e.preventDefault(); setOver(key); }} onDragLeave={() => setOver(null)}
              onDrop={e => { e.preventDefault(); setOver(null); if (dragged.current) void move(dragged.current, key); dragged.current = null; }}>
              <header className={styles.bh}>
                <span>{title}</span> <span className="count">{cards.length + (showWork && !active ? work.filter(w => w.state === (index === 0 ? "open" : "done") && (index === 0 || index === COLUMNS.length - 1)).length : 0)}</span>
              </header>
              <div className={styles.bcards}>
                {showWork && !active && work.filter(w => (index === 0 && w.state === "open") || (index === COLUMNS.length - 1 && w.state === "done")).map(w => {
                  const app = APP_NAME[w.app];
                  const late = w.state === "open" && w.due !== null && w.due < today;
                  return (
                    <article key={w.id} data-work={w.id} className={`${styles.card} ${w.state === "done" ? styles.cardDone : ""}`} draggable onDragStart={e => { e.preventDefault(); setProblem(`Finish this in ${app}.`); }}>
                      <div className={styles.cardTitle}>
                        <button type="button" data-open className={styles.link} onClick={() => onWork?.(w)}>{w.title}</button>
                      </div>
                      <div className={styles.meta}>
                        <span className={styles.lbl}>{app}</span>
                        {!w.mine && <span>{w.owner.name}</span>}
                        {w.due && (late ? <span className="okx-badge okx-badge--danger">Overdue, {dueText(w.due)}</span> : <span>Due {dueText(w.due)}</span>)}
                      </div>
                    </article>
                  );
                })}
                {cards.length === 0 && !(showWork && !active && work.length > 0) && <span className={styles.hint} style={{ padding: "0 6px" }}>Nothing here.</span>}
                {cards.map(t => {
                  const late = !t.done && t.due_date !== null && t.due_date < today;
                  const dueToday = !t.done && t.due_date === today;
                  const done = t.steps.filter(s => s.done).length;
                  return (
                    <article key={t.id} data-task={t.id} className={`${styles.card} ${t.done ? styles.cardDone : ""}`} draggable={!needs} onDragStart={() => { dragged.current = t; }} onDragEnd={() => { dragged.current = null; setOver(null); }}>
                      <div className={styles.cardTitle}>
                        <button type="button" data-open className={styles.link} onClick={() => onOpen(t)}>{t.title}</button>
                      </div>
                      {(t.label || t.due_date || t.owner) && (
                        <div className={styles.meta}>
                          {t.label && <span className={styles.lbl}>{t.label}</span>}
                          {t.owner && <span>{t.owner.name}</span>}
                          {t.due_date && (late ? <span className="okx-badge okx-badge--danger">Overdue, {dueText(t.due_date)}</span>
                            : dueToday ? <span className="okx-badge okx-badge--warning">Due today</span>
                            : <span>Due {dueText(t.due_date)}</span>)}
                        </div>
                      )}
                      {t.steps.length > 0 && (
                        <div className={styles.prog}>
                          <i style={{ "--p": `${(done / t.steps.length) * 100}%` } as CSSProperties} />
                          <span>{done} of {t.steps.length} steps</span>
                        </div>
                      )}
                        <div className={styles.cardMoves}>
                          <button type="button" data-dir="back" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} disabled={index === 0 || !!needs} aria-label={`Move ${t.title} to ${index > 0 ? COLUMNS[index - 1][1] : title}`} onClick={() => void move(t, COLUMNS[index - 1][0], "back")}>‹</button>
                          <button type="button" data-dir="next" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} disabled={index === COLUMNS.length - 1 || !!needs} aria-label={`Move ${t.title} to ${index < COLUMNS.length - 1 ? COLUMNS[index + 1][1] : title}`} onClick={() => void move(t, COLUMNS[index + 1][0], "next")}>›</button>
                          {index < COLUMNS.length - 2 && lastKey && <button type="button" className={`${styles.btn} ${styles.btnGhost} ${styles.btnIcon}`} aria-label={`Move ${t.title} to ${name(lastKey)}`} title={needs ?? `Move to ${name(lastKey)}`} disabled={!!needs} onClick={() => void move(t, lastKey, "next")}>✓</button>}
                        </div>
                    </article>
                  );
                })}
              </div>
              {key === lastKey && (older
                ? olderTasks.isPending ? <span className={styles.hint} style={{ padding: "0 6px" }}>Loading older tasks...</span>
                  : olderList.length === 0 ? <span className={styles.hint} style={{ padding: "0 6px" }}>No older done tasks.</span>
                  : olderTasks.hasNextPage ? <button type="button" className={styles.addt} disabled={olderTasks.isFetchingNextPage} onClick={() => void olderTasks.fetchNextPage()}>Load more</button> : null
                : <button type="button" className={styles.addt} onClick={() => setOlder(true)}>Show older</button>)}
              <button type="button" className={styles.addt} disabled={!!needs} title={needs ?? undefined} aria-label={`Add task to ${title}`} onClick={() => onNew(key)}>+ Add task</button>
            </section>
          );
        })}
      </div>
      )}
      {/* Always in the page, so a screen reader announces the text when it changes. */}
      <div role="status" className={toast ? `${styles.notice} ${styles.noticeCorner}` : undefined}>{toast}</div>
    </div>
  );
}
