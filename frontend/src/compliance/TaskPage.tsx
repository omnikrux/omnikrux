import { useState, type FormEvent } from "react";
import { HttpError, failure } from "../api/http";
import { useCan } from "../api/useCan";
import { madeBy, OwnerPicker, ownerChange } from "../features/people/OwnerPicker";
import { editTask, useChange, useTask, type TaskView } from "./api";
import s from "./Compliance.module.css";
import { AskOwner, AttestForm, controlHash, day, Failed, field, when } from "./Process";
import { issueLink } from "./Readiness";

export const taskHash = (id: string) => `#/compliance/task/${encodeURIComponent(id)}`;

/** One task: what it is for, what was found, who has it and when, and what its role may do about it (X158). */
export function TaskPage({ id }: { id: string }) {
  const q = useTask(id);
  const operator = useCan("compliance", "operator");
  const viewer = useCan("compliance", "viewer");
  const crumb = <div className={s.crumb}><a href="#/compliance/mine">My tasks</a> / Task</div>;
  if (q.isError) return <section className={s.island}>{crumb}<p className={s.empty} role="alert">{q.error instanceof HttpError && q.error.status === 404 ? "There is no such task, or it is not yours to open." : `The task could not be read: ${failure(q.error)}`}</p></section>;
  if (!q.data) return <section className={s.island}>{crumb}<p className={s.hint} role="status">Loading the task…</p></section>;
  return <Task view={q.data} crumb={crumb} operator={operator} viewer={viewer} />;
}

function Task({ view, crumb, operator, viewer }: { view: TaskView; crumb: React.ReactNode; operator: boolean; viewer: boolean }) {
  const { task, issue, controls } = view;
  const save = useChange(editTask);
  const admin = useCan("compliance", "admin");
  const [editing, setEditing] = useState(false);
  const [opened, setOpened] = useState(task); // what the form was opened from: a later save is refused, not overwritten
  const done = !!task.done_at;
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    save.mutate({ id: task.id, ...ownerChange(e.currentTarget, "owner", opened.owner_id), due: field(e, "due") || null, version: opened.version }, {
      onSuccess: () => setEditing(false),
    });
  };
  const fix = issue?.fix.steps ?? [];
  return (
    <section className={s.island} aria-labelledby="cmp-task">
      {crumb}
      <h2 id="cmp-task" className={s.h2}>{task.title}</h2>
      <p className={s.lede}><span className={s.badge} data-g={done ? "done" : "warn"}>{done ? "Done" : "Open"}</span> {task.owner ? `Owner ${task.owner}.` : "No owner."} {task.due ? `Due ${day(task.due)}.` : "No due date."}</p>
      <dl className={s.facts}>
        {task.target && <div><dt>Where</dt><dd>{task.target}</dd></div>}
        {controls.length > 0 && <div><dt>Framework controls</dt><dd>{controls.map((c, i) => <span key={c.id}>{i > 0 && ", "}{viewer ? <a href={controlHash(c.id)}>{c.id}</a> : c.id} {c.title}</span>)}</dd></div>}
        {issue && <div><dt>What was found</dt><dd>{issue.found}</dd></div>}
        {issue && !done && <div><dt>Why it matters</dt><dd>{issue.status === "fail" ? "The check fails until this is fixed, so the control it covers is not met." : "The check could not be read, so the control it covers cannot be shown."}</dd></div>}
        {fix.length > 0 && <div><dt>How to fix it</dt><dd>{fix.map((x, i) => <span key={i}>{x}{"\n"}</span>)}</dd></div>}
        {task.note && <div><dt>Note</dt><dd>{task.note}</dd></div>}
        <div><dt>Made</dt><dd>By {madeBy(task.created_by)} on {when(task.created_at)}.</dd></div>
        {task.reminded_at && <div><dt>Reminders</dt><dd>Last asked {when(task.reminded_at)}.</dd></div>}
        {done && <div><dt>Finished</dt><dd>By {madeBy(task.done_by)} on {when(task.done_at!)}.</dd></div>}
      </dl>
      {!done && <div className={s.act}>
        {viewer && !view.control && <a className={s.btn} href={issueLink(task.check, task.target)}>Open the check</a>}
        {operator && <button type="button" className={s.btn} onClick={() => { save.reset(); setOpened(task); setEditing(e => !e); }}>Change owner or due date</button>}
        {operator && <AskOwner task={task} />}
      </div>}
      {!done && editing && operator && (
        <form className={s.form} aria-label="Change the task" onSubmit={submit}>
          <OwnerPicker name="owner" optional id={opened.owner_id} current={opened.owner} />
          <label>Due<input name="due" type="date" defaultValue={opened.due ?? ""} /></label>
          <button className={s.btn} disabled={save.isPending}>Save</button>
          <Failed error={save.error} />
        </form>
      )}
      {!done && admin && (issue?.attest || view.control) && <AttestForm id={task.id} once={view.control} />}
    </section>
  );
}
