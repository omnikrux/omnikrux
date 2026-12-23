import { useEffect, useRef, useState } from "react";
import { ChangedNotice, GoneNotice, isChanged, isGone, useLastSeen } from "../../api/Changed";
import { failure } from "../../api/http";
import { useNeeds } from "../../api/useNeeds";
import { createChecklist, removeChecklist, updateChecklist } from "../api/client";
import type { ChecklistIn, ChecklistOut } from "../api/types";
import styles from "../Calendar.module.css";
import { focusField, invalidProps, orAsk, useDiscardGuard, type FormError } from "../Panel";
import { longDay } from "../time";

const DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"];
const EVERY: [ChecklistIn["schedule"]["every"], string][] = [["day", "Daily"], ["week", "Weekly"], ["month", "Monthly"], ["quarter", "Every 3 months"], ["custom", "Custom"]];
const SHORT = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"];
const UNITS: [string, string][] = [["day", "days"], ["week", "weeks"], ["month", "months"], ["weekdays", "chosen weekdays"]];
const formOf = (c: ChecklistOut): ChecklistIn => ({ title: c.title, label: c.label, steps: c.steps, schedule: c.schedule, during_freeze: c.during_freeze });
const blank = (): ChecklistIn => ({ title: "", label: null, steps: [], schedule: { every: "week", day: 0, due_after_days: 0 }, during_freeze: false });
const repeatText = (s: ChecklistIn["schedule"]) =>
  s.every === "day" ? "Daily"
  : s.every === "custom" ? (s.every_unit === "weekdays" ? `On ${[...(s.weekdays ?? [])].sort().map(i => SHORT[i]).join(", ")}` : `Every ${s.every_n === 1 ? "" : `${s.every_n} `}${s.every_unit === "week" ? "week" : s.every_unit === "month" ? "month" : "day"}${s.every_n === 1 ? "" : "s"}`)
  : s.every === "week" ? `Weekly on ${DAYS[s.day] ?? DAYS[0]}` : s.every === "month" ? `Monthly on day ${s.day}` : `Every 3 months on day ${s.day}`;

const shortDay = (d: string) => new Date(`${d}T00:00:00Z`).toLocaleDateString("en-GB", { day: "numeric", month: "short", timeZone: "UTC" });
/** "Next due 12 Jan, last made 5 Jan": only what is stored; a skipped or failed run is not "made". */
const dueText = (c: ChecklistOut) => [c.next ? `Next due ${shortDay(c.next)}` : "", c.last?.state === "created" ? `last made ${shortDay(c.last.occurrence)}` : ""].filter(Boolean).join(", ");

interface Props { checklists: ChecklistOut[]; onChanged(): void }

export default function Checklists({ checklists, onChanged }: Props) {
  const needs = useNeeds("calendar", "operator", "Calendar");
  const [selected, setSelected] = useState<string | null>(null);
  const current = checklists.find(c => c.id === selected) ?? null;
  const { seen, gone } = useLastSeen(current, !!selected); // someone else may delete it while it is open
  return (
    <div className={styles.scroll} style={{ paddingTop: 18 }}>
      <div className={styles.row} style={{ marginBottom: 12 }}><h2 style={{ margin: 0, fontSize: 15, flex: 1 }}>Checklists</h2><button type="button" className={`${styles.btn} ${styles.btnPrimary}`} disabled={!!needs} title={needs ?? undefined} onClick={() => { if (selected !== "") orAsk(() => setSelected("")); }}>New</button></div>
      <div className={styles.split}>
        <div className={styles.stack}>
          {checklists.map(c => (
            <button key={c.id} type="button" className={styles.listCard} aria-label={`${c.title}, ${repeatText(c.schedule)}, ${c.steps.length} ${c.steps.length === 1 ? "step" : "steps"}${dueText(c) ? `, ${dueText(c)}` : ""}`} aria-current={selected === c.id} onClick={() => { if (selected !== c.id) orAsk(() => setSelected(c.id)); }}>
              <b>{c.title}</b><span className={styles.hint}>{repeatText(c.schedule)}, {c.steps.length} {c.steps.length === 1 ? "step" : "steps"}</span>{dueText(c) && <span className={styles.hint}>{dueText(c)}</span>}
            </button>
          ))}
          {checklists.length === 0 && <span className={styles.hint}>No checklists yet. A checklist creates a task on the board each time it comes due, with its steps filled in.</span>}
        </div>
        {selected !== null && <Editor key={selected} existing={seen} gone={gone} onChanged={onChanged} onDone={() => setSelected(null)} />}
      </div>
    </div>
  );
}

function Editor({ existing, gone, onChanged, onDone }: { existing: ChecklistOut | null; gone: boolean; onChanged(): void; onDone(): void }) {
  const needs = useNeeds("calendar", "operator", "Calendar");
  const [form, setForm] = useState<ChecklistIn>(existing ? formOf(existing) : blank());
  const [error, setError] = useState<FormError | null>(null);
  // The saved version this form started from: a refresh behind typed text never moves it or puts old text back.
  const [version, setVersion] = useState(existing?.version);
  const [refused, setRefused] = useState<unknown>(null);
  const attempt = useRef<ChecklistIn>(form);
  const first = useRef(JSON.stringify(form));
  const guard = useDiscardGuard(JSON.stringify(form) !== first.current, onDone);
  const top = useRef<HTMLFormElement>(null);
  // On a narrow screen the form sits below the list: bring it into view.
  useEffect(() => { top.current?.scrollIntoView?.({ block: "nearest" }); }, []);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const { schedule: s } = form;
  const patch = (p: Partial<ChecklistIn>) => setForm(f => ({ ...f, ...p }));
  const sched = (p: Partial<ChecklistIn["schedule"]>) => setForm(f => ({ ...f, schedule: { ...f.schedule, ...p } }));
  const setStep = (i: number, text: string) => patch({ steps: form.steps.map((x, j) => (j === i ? { ...x, text } : x)) });
  const addStep = (at = form.steps.length) => { patch({ steps: [...form.steps.slice(0, at), { text: "", done: false }, ...form.steps.slice(at)] }); focusField(`cl-step-${at}`); };
  const swap = (i: number, by: number) => { const n = [...form.steps]; [n[i], n[i + by]] = [n[i + by], n[i]]; patch({ steps: n }); };

  const run = async (work: () => Promise<unknown>) => {
    setBusy(true);
    setError(null);
    setRefused(null);
    try { await work(); onChanged(); onDone(); } catch (err) {
      setRefused(err);
      if (!isChanged(err) && !isGone(err)) setError({ text: failure(err) });
      if (isChanged(err)) onChanged(); // so "Load the saved one" has it
      setConfirm(false);
    } finally { setBusy(false); }
  };
  const save = () => {
    const problem = (field: string, text: string) => { setError({ field, text }); focusField(field); };
    if (!form.title.trim()) return problem("cl-title", "Give the checklist a name.");
    if (!Number.isInteger(s.due_after_days) || s.due_after_days < 0 || s.due_after_days > 90) return problem("cl-due", "Due after has to be a whole number from 0 to 90 days.");
    if (s.every === "custom") {
      if (s.every_unit === "weekdays" ? !s.weekdays?.length : !Number.isInteger(s.every_n) || (s.every_n ?? 0) < 1 || (s.every_n ?? 0) > 365) return problem("cl-n", s.every_unit === "weekdays" ? "Choose at least one weekday." : "Every has to be a whole number from 1 to 365.");
    } else if (s.every !== "week" && s.every !== "day" && (!Number.isInteger(s.day) || s.day < 1 || s.day > 31)) return problem("cl-day", "The day of the month has to be from 1 to 31.");
    if (!form.steps.some(x => x.text.trim())) return problem("cl-add-step", "Add at least one step. A checklist without steps makes empty tasks.");
    const empty = form.steps.findIndex(x => !x.text.trim());
    if (empty >= 0) return problem(`cl-step-${empty}`, `Step ${empty + 1} is empty. Type it or remove it.`);
    const body = { ...form, title: form.title.trim(), label: form.label?.trim() || null, steps: form.steps.filter(x => x.text.trim()).map(x => ({ text: x.text.trim(), done: false })) };
    attempt.current = body;
    return run(() => (existing ? updateChecklist(existing.id, { ...body, version }) : createChecklist(body)));
  };

  return (
    <form ref={top} className={`${styles.dialog} ${styles.editor}`} aria-label="Checklist" noValidate onChange={() => setError(null)} onSubmit={e => { e.preventDefault(); void save(); }}>
      <h3 className={styles.editorHead}>{existing ? "Edit checklist" : "New checklist"}</h3>
      <div className={styles.editorBody}>
      <fieldset disabled={!!needs} className={styles.bare}>
      <div className={styles.field}><label htmlFor="cl-title">Checklist name</label><input id="cl-title" maxLength={200} {...invalidProps(error, "cl-title")} value={form.title} onChange={e => patch({ title: e.target.value })} /></div>
      <div className={styles.field}>
        <label htmlFor="cl-every">Repeats</label>
        <div className={styles.row}>
          <select id="cl-every" value={s.every} onChange={e => { const every = e.target.value as typeof s.every; setForm(f => ({ ...f, schedule: every === "custom" ? { ...f.schedule, every, day: 0, every_n: 2, every_unit: "day", weekdays: null } : { every, day: every === "week" || every === "day" ? 0 : 1, due_after_days: f.schedule.due_after_days } })); }}>
            {EVERY.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
          </select>
          {s.every === "day" ? null : s.every === "custom" ? (
            <>
              {s.every_unit !== "weekdays" && <>Every <input id="cl-n" {...invalidProps(error, "cl-n")} aria-label="Every how many" type="number" min={1} max={365} style={{ width: 70 }} value={Number.isNaN(s.every_n) ? "" : s.every_n ?? ""} onChange={e => sched({ every_n: e.target.value === "" ? NaN : +e.target.value })} /></>}
              <select aria-label="Unit" value={s.every_unit ?? "day"} onChange={e => { const u = e.target.value as NonNullable<typeof s.every_unit>; sched({ every_unit: u, weekdays: u === "weekdays" ? [0] : null, every_n: u === "weekdays" ? 1 : s.every_n ?? 2 }); }}>
                {UNITS.map(([v, label]) => <option key={v} value={v}>{label}</option>)}
              </select>
            </>
          ) : s.every === "week" ? (
            <select aria-label="Day of the week" value={s.day} onChange={e => sched({ day: +e.target.value })}>{DAYS.map((d, i) => <option key={d} value={i}>on {d}</option>)}</select>
          ) : (
            <input id="cl-day" {...invalidProps(error, "cl-day")} aria-label="Day of the month" type="number" min={1} max={31} value={s.day} onChange={e => sched({ day: e.target.value === "" ? NaN : +e.target.value })} />
          )}
        </div>
      </div>
      {s.every === "custom" && s.every_unit === "weekdays" && (
        <div className={styles.field} role="group" aria-label="Weekdays" id="cl-n">
          <span>Weekdays</span>
          <div className={`${styles.row} ${styles.wrap}`}>
            {DAYS.map((name, i) => (
              <label key={name} className={styles.switch}>
                <input type="checkbox" checked={s.weekdays?.includes(i) ?? false} aria-label={name} onChange={() => sched({ weekdays: s.weekdays?.includes(i) ? s.weekdays.filter(x => x !== i) : [...(s.weekdays ?? []), i] })} />{SHORT[i]}
              </label>
            ))}
          </div>
        </div>
      )}
      <div className={styles.field}><label htmlFor="cl-due">Due after (days)</label><input id="cl-due" {...invalidProps(error, "cl-due")} type="number" min={0} max={90} value={Number.isNaN(s.due_after_days) ? "" : s.due_after_days} onChange={e => sched({ due_after_days: e.target.value === "" ? NaN : +e.target.value })} /></div>
      <div className={styles.field}><label htmlFor="cl-label">Label for the tasks it creates (optional)</label><input id="cl-label" maxLength={40} value={form.label ?? ""} onChange={e => patch({ label: e.target.value })} /></div>
      <div className={styles.field}>
        <span>Steps, copied into every new task</span>
        {form.steps.map((st, i) => (
          <div key={i} className={styles.row}>
            <input id={`cl-step-${i}`} {...invalidProps(error, `cl-step-${i}`)} style={{ flex: 1 }} maxLength={300} aria-label={`Step ${i + 1}`} value={st.text} onChange={e => setStep(i, e.target.value)} onKeyDown={e => { if (e.key === "Enter") { e.preventDefault(); addStep(i + 1); } }} />
            <button type="button" className={styles.btn} disabled={i === 0} aria-label={`Move step ${i + 1} up`} onClick={() => swap(i, -1)}>Up</button>
            <button type="button" className={styles.btn} disabled={i === form.steps.length - 1} aria-label={`Move step ${i + 1} down`} onClick={() => swap(i, 1)}>Down</button>
            <button type="button" className={styles.btn} aria-label={`Remove step ${i + 1}`} onClick={() => patch({ steps: form.steps.filter((_, j) => j !== i) })}>Remove</button>
          </div>
        ))}
        <button type="button" id="cl-add-step" {...invalidProps(error, "cl-add-step")} className={styles.btn} onClick={() => addStep()}>Add step</button>
      </div>
      <label className={styles.switch}><input type="checkbox" checked={form.during_freeze} onChange={e => patch({ during_freeze: e.target.checked })} />Also create the task during a change freeze</label>
      {existing && (
        <div className={styles.hint}>
          <div>Next: {longDay(existing.next)}</div>
          <div>Last: {existing.last ? `${longDay(existing.last.occurrence)} (${existing.last.state === "created" ? "task created" : existing.last.state})` : "Never"}</div>
        </div>
      )}
      <p className={styles.hint} style={{ margin: 0 }}>New tasks start in To do{s.due_after_days === 0 ? ", with no reminder (due the day they are made)" : ", reminder 1 day before the due date, 09:00"}</p>
      <ChangedNotice error={refused} busy={busy}
        onLoad={() => { const f = formOf(existing!); setForm(f); first.current = JSON.stringify(f); setVersion(existing!.version); setRefused(null); }}
        onKeep={() => void run(() => updateChecklist(existing!.id, { ...attempt.current, version: existing!.version }))} />
      <GoneNotice on={gone || isGone(refused)} onClose={onDone} />
      {error && <p id="panel-error" className={styles.err} role="alert">{error.text}</p>}
      {confirm && (
        <div className={styles.dialog} role="alertdialog" aria-label="Delete checklist">
          <span>Delete this checklist? Tasks it already made stay on the board.</span>
          <div className={styles.row}>
            <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={busy} onClick={() => void run(() => removeChecklist(existing!.id))}>Yes, delete checklist</button>
            <button type="button" className={styles.btn} autoFocus onClick={() => setConfirm(false)}>Cancel</button>
          </div>
        </div>
      )}
      </fieldset>
      </div>
      {guard.asking && (
        <div className={styles.dialog} role="alertdialog" aria-label="Unsaved changes">
          <span>Close without saving? Your changes will be lost.</span>
          <div className={styles.row}>
            <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={guard.discard}>Close without saving</button>
            <button type="button" className={styles.btn} autoFocus onClick={() => { guard.keep(); top.current?.querySelector<HTMLElement>("input")?.focus(); }}>Keep editing</button>
          </div>
        </div>
      )}
      <div className={`${styles.row} ${styles.wrap}`}>
        <button type="submit" className={`${styles.btn} ${styles.btnPrimary}`} disabled={busy || !!needs || gone} title={needs ?? undefined}>Save checklist</button>
        {existing && <button type="button" className={`${styles.btn} ${styles.btnDanger}`} disabled={!!needs || gone} title={needs ?? undefined} onClick={() => setConfirm(true)}>Delete checklist</button>}
        <button type="button" className={styles.btn} onClick={guard.close}>Close</button>
      </div>
    </form>
  );
}
