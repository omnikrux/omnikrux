import { useState } from "react";
import { failure } from "../../api/http";
import { createChecklist, removeChecklist, updateChecklist } from "../api/client";
import type { ChecklistIn, ChecklistOut } from "../api/types";
import styles from "../Calendar.module.css";
import { longDay } from "../time";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const EVERY: ChecklistIn["schedule"]["every"][] = ["week", "month", "quarter"];
const blank = (): ChecklistIn => ({ title: "", label: null, steps: [], schedule: { every: "week", day: 0, due_after_days: 0 }, during_freeze: false });
const repeatText = (s: ChecklistIn["schedule"]) =>
  s.every === "week" ? `Weekly on ${DAYS[s.day] ?? DAYS[0]}` : s.every === "month" ? `Monthly on day ${s.day}` : `Every 3 months on day ${s.day}`;

interface Props { checklists: ChecklistOut[]; onChanged(): void }

export default function Checklists({ checklists, onChanged }: Props) {
  const [selected, setSelected] = useState<string | null>(null);
  const current = checklists.find(c => c.id === selected) ?? null;
  return (
    <div className={styles.scroll}>
      <p className={styles.hint} style={{ marginTop: 0 }}>A recurring checklist creates a task on the board each time it comes due, with its steps already filled in.</p>
      <div style={{ display: "grid", gridTemplateColumns: "280px minmax(0, 1fr)", gap: 16, alignItems: "start" }}>
        <div className={styles.stack}>
          <div className={styles.row}><h2 style={{ margin: 0, fontSize: 15, flex: 1 }}>Checklists</h2><button type="button" className={styles.btn} onClick={() => setSelected("")}>New</button></div>
          {checklists.map(c => (
            <button key={c.id} type="button" className={styles.btn} style={{ textAlign: "left", height: "auto", padding: "8px 10px" }} aria-current={selected === c.id} onClick={() => setSelected(c.id)}>
              <b>{c.title}</b><br /><span className={styles.hint}>{repeatText(c.schedule)}</span>
            </button>
          ))}
          {checklists.length === 0 && <span className={styles.hint}>No checklists yet.</span>}
        </div>
        {selected !== null && <Editor key={selected} existing={current} onChanged={onChanged} onDone={() => setSelected(null)} />}
      </div>
    </div>
  );
}

function Editor({ existing, onChanged, onDone }: { existing: ChecklistOut | null; onChanged(): void; onDone(): void }) {
  const [form, setForm] = useState<ChecklistIn>(existing ? { title: existing.title, label: existing.label, steps: existing.steps, schedule: existing.schedule, during_freeze: existing.during_freeze } : blank());
  const [error, setError] = useState<string | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const { schedule: s } = form;
  const patch = (p: Partial<ChecklistIn>) => setForm(f => ({ ...f, ...p }));
  const sched = (p: Partial<ChecklistIn["schedule"]>) => setForm(f => ({ ...f, schedule: { ...f.schedule, ...p } }));
  const setStep = (i: number, text: string) => patch({ steps: form.steps.map((x, j) => (j === i ? { ...x, text } : x)) });
  const swap = (i: number, by: number) => { const n = [...form.steps]; [n[i], n[i + by]] = [n[i + by], n[i]]; patch({ steps: n }); };

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    try { await work(); onChanged(); onDone(); } catch (err) { setError(failure(err)); setConfirm(false); } finally { setBusy(false); }
  };
  const save = () => {
    if (!form.title.trim()) return setError("Give the checklist a name.");
    const body = { ...form, title: form.title.trim(), label: form.label?.trim() || null, steps: form.steps.filter(x => x.text.trim()).map(x => ({ text: x.text.trim(), done: false })) };
    return run(() => (existing ? updateChecklist(existing.id, body) : createChecklist(body)));
  };

  return (
    <section className={styles.dialog} aria-label="Checklist">
      <div className={styles.field}><label htmlFor="cl-title">Checklist name</label><input id="cl-title" value={form.title} onChange={e => patch({ title: e.target.value })} /></div>
      <div className={styles.field}>
        <label htmlFor="cl-every">Repeats</label>
        <div className={styles.row}>
          <select id="cl-every" value={s.every} onChange={e => sched({ every: e.target.value as typeof s.every, day: e.target.value === "week" ? 0 : 1 })}>
            {EVERY.map(v => <option key={v} value={v}>{v === "week" ? "Weekly" : v === "month" ? "Monthly" : "Every 3 months"}</option>)}
          </select>
          {s.every === "week" ? (
            <select aria-label="Day of the week" value={s.day} onChange={e => sched({ day: +e.target.value })}>{DAYS.map((d, i) => <option key={d} value={i}>on {d}</option>)}</select>
          ) : (
            <input aria-label="Day of the month" type="number" min={1} max={31} value={s.day} onChange={e => sched({ day: Math.min(31, Math.max(1, +e.target.value || 1)) })} />
          )}
        </div>
      </div>
      <div className={styles.field}><label htmlFor="cl-due">Due after (days)</label><input id="cl-due" type="number" min={0} max={90} value={s.due_after_days} onChange={e => sched({ due_after_days: Math.min(90, Math.max(0, +e.target.value || 0)) })} /></div>
      <div className={styles.field}><label htmlFor="cl-label">Label</label><input id="cl-label" value={form.label ?? ""} onChange={e => patch({ label: e.target.value })} /></div>
      <div className={styles.field}>
        <span>Steps, copied into every new task</span>
        {form.steps.map((st, i) => (
          <div key={i} className={styles.row}>
            <input style={{ flex: 1 }} aria-label={`Step ${i + 1}`} value={st.text} onChange={e => setStep(i, e.target.value)} />
            <button type="button" className={styles.btn} disabled={i === 0} aria-label={`Move step ${i + 1} up`} onClick={() => swap(i, -1)}>Up</button>
            <button type="button" className={styles.btn} disabled={i === form.steps.length - 1} aria-label={`Move step ${i + 1} down`} onClick={() => swap(i, 1)}>Down</button>
            <button type="button" className={styles.btn} aria-label={`Remove step ${i + 1}`} onClick={() => patch({ steps: form.steps.filter((_, j) => j !== i) })}>Remove</button>
          </div>
        ))}
        <button type="button" className={styles.btn} onClick={() => patch({ steps: [...form.steps, { text: "", done: false }] })}>Add step</button>
      </div>
      <label className={styles.switch}><input type="checkbox" checked={form.during_freeze} onChange={e => patch({ during_freeze: e.target.checked })} />Also create the task during a change freeze</label>
      {existing && (
        <div className={styles.hint}>
          <div>Next: {longDay(existing.next)}</div>
          <div>Last: {existing.last ? `${longDay(existing.last.occurrence)} (${existing.last.state === "created" ? "task created" : existing.last.state})` : "Never"}</div>
        </div>
      )}
      <p className={styles.hint} style={{ margin: 0 }}>New tasks start in To do, reminder 1 day before, 09:00</p>
      {error && <p className={styles.err} role="alert">{error}</p>}
      {confirm && (
        <div className={styles.dialog} role="alertdialog" aria-label="Delete template">
          <span>Delete this template? Tasks it already made stay on the board.</span>
          <div className={styles.row}>
            <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => void run(() => removeChecklist(existing!.id))}>Delete template</button>
            <button type="button" className={styles.btn} autoFocus onClick={() => setConfirm(false)}>Cancel</button>
          </div>
        </div>
      )}
      <div className={styles.row}>
        <button type="button" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy} onClick={() => void save()}>Save template</button>
        {existing && <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={() => setConfirm(true)}>Delete template</button>}
        <button type="button" className={styles.btn} onClick={onDone}>Close</button>
      </div>
    </section>
  );
}
