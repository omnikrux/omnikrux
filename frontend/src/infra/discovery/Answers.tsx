import { useEffect, useRef, useState, type FormEvent } from "react";
import { useCan } from "../../api/useCan";
import { failure } from "../../api/http";
import { answerMany, changeAnswer, storedSecretName, useAnswered, useChange, type Answer, type Answered, type Question } from "./codify";
import { num, plural } from "./parts";
import base from "../Infra.module.css";
import shared from "./Discovery.module.css";
import styles from "./Split.module.css";

const NEW = "__new";
const NAME_OK = /^[a-z][a-z0-9]*(_[a-z0-9]+)*$/;
const NAME_HINT = "Lower case letters, digits and single _, starting with a letter, up to 40 characters.";
const VALUE_HINT = "The value needs at least 6 characters.";
export interface Fields { choice: string; secret: string; reason: string; name: string; value: string }
export const initial = (q: Question, said?: Answered["answer"]): Fields => ({
  // A removed secret is not carried over: Save stays off until another is picked.
  choice: said?.choice ?? q.suggested ?? "", secret: q.secrets.find(s => s.id === said?.secret_id)?.id ?? "", reason: said?.reason ?? "", name: "", value: "",
});

/** The answer the fields hold, or null while something is missing. The value goes nowhere else. */
export function toAnswer(q: Question, f: Fields): Answer | null {
  const needs = q.choices.find(c => c.id === f.choice)?.needs;
  if (!f.choice) return null;
  if (needs === "reason") return f.reason.trim() ? { choice: f.choice, reason: f.reason.trim() } : null;
  if (needs !== "secret") return { choice: f.choice };
  if (f.secret === NEW) return NAME_OK.test(f.name) && f.name.length <= 40 && f.value.length >= 6 ? { choice: f.choice, new_secret: { name: f.name, value: f.value } } : null;
  return f.secret ? { choice: f.choice, secret_id: f.secret } : null;
}

const Alert = ({ error }: { error: unknown }) => <p className={base.alert} data-tone="bad" role="alert"><span>{failure(error)}</span></p>;

/** The choices of a question: radios, a secret to read from (or a new one typed here), a reason. */
export function AnswerFields({ q, id, value, set }: { q: Question; id: string; value: Fields; set(f: Fields): void }) {
  const up = (part: Partial<Fields>) => set({ ...value, ...part });
  return (
    <>
      {q.choices.map(c => (
        <div key={c.id}>
          <label>
            <input type="radio" name={`q-${id}`} checked={value.choice === c.id} onChange={() => up({ choice: c.id })} />
            <span>{c.label}{q.suggested === c.id && <span className={base.badge} data-tone="ok">Suggested</span>}</span>
          </label>
          {value.choice === c.id && c.needs === "secret" && (
            <>
              <span role="radiogroup" aria-label="Where the secret comes from" className={styles.newSecret}>
                <label><input type="radio" name={`s-${id}`} disabled={!q.secrets.length} checked={value.secret !== NEW} onChange={() => up({ secret: "" })} /><span>Use an OmniKrux secret</span></label>
                <label><input type="radio" name={`s-${id}`} checked={value.secret === NEW} onChange={() => up({ secret: NEW })} /><span>Add a new secret</span></label>
              </span>
              {value.secret !== NEW && (
                <select className={shared.select} aria-label="Secret to read from" value={value.secret} onChange={e => up({ secret: e.target.value })}>
                  <option value="">Pick a secret…</option>
                  {q.secrets.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
                </select>
              )}
              {value.secret !== NEW && !q.secrets.length && <small className={base.hint}>No secret is saved yet. Add a new one.</small>}
              {value.secret === NEW && (
                <span className={styles.newSecret}>
                  <input className={shared.find} aria-label="Secret name" aria-invalid={value.name !== "" && !NAME_OK.test(value.name)} aria-describedby={`${id}-sn`} placeholder="Name, for example db_password" maxLength={40} autoComplete="off" spellCheck={false} value={value.name} onChange={e => up({ name: e.target.value })} />
                  <input className={shared.find} type="password" aria-label="Secret value" aria-invalid={value.value !== "" && value.value.length < 6} aria-describedby={`${id}-sv`} placeholder="Value" autoComplete="new-password" value={value.value} onChange={e => up({ value: e.target.value })} />
                  <small id={`${id}-sn`} role={value.name !== "" && !NAME_OK.test(value.name) ? "alert" : undefined}>{value.name !== "" && !NAME_OK.test(value.name) ? NAME_HINT : "Saved encrypted in OmniKrux and never shown again. It is listed with the state it belongs to."}</small>
                  <small id={`${id}-sv`} role={value.value !== "" && value.value.length < 6 ? "alert" : undefined}>{value.value !== "" && value.value.length < 6 ? VALUE_HINT : ""}</small>
                </span>
              )}
            </>
          )}
          {value.choice === c.id && c.needs === "reason" && (
            <textarea className={shared.find} aria-label="Reason" placeholder="Why is this safe to ignore? Saved with the code, so never write the value itself." maxLength={500} value={value.reason} onChange={e => up({ reason: e.target.value })} />
          )}
        </div>
      ))}
    </>
  );
}

/** Questions with the same kind and the same choices, answered in one go. */
export const groupKey = (q: Question) => `${q.kind}|${q.choices.map(c => c.id).join(",")}`;

export function GroupCard({ qs, states, onOpen, onAnswered }: { qs: Question[]; states: Record<string, string>; onOpen(id: string): void; onAnswered(said: string): void }) {
  const [f, setF] = useState(() => initial(qs[0]));
  const [left, setLeft] = useState<string[]>([]);
  const operator = useCan("infra", "operator");
  const ticked = qs.filter(q => !left.includes(q.id));
  const answer = toAnswer(qs[0], f);
  const job = useChange(async (a: Answer) => {
    const done = await answerMany(ticked.map(q => q.id), a);
    const why = [...new Set(done.failed.map(x => x.message).filter(Boolean))].join(" ");
    const stored = a.new_secret && done.answered[0] ? await storedSecretName(done.answered[0]) : null;
    onAnswered(`Answered ${num(done.answered.length)} of ${num(ticked.length)}.${stored ? ` Secret saved as ${stored}.` : ""}${done.failed.length ? ` ${plural(done.failed.length, "question")} stay open: ${why}` : ""}`);
  });
  const send = (e: FormEvent) => { e.preventDefault(); if (answer && ticked.length) job.mutate(answer); };
  return (
    <form className={`${base.island} ${styles.question}`} onSubmit={send} aria-label={`${qs.length} resources ask: ${qs[0].label}`} data-q={qs[0].id}>
      <h4 tabIndex={-1}>{num(qs.length)} resources ask: {qs[0].kind === "two_states" ? "Which state do they belong to?" : qs[0].label}</h4>
      <ul className={styles.picks} aria-label="Resources to answer for">
        {qs.map(q => (
          <li key={q.id}>
            <label>
              <input type="checkbox" checked={!left.includes(q.id)} disabled={job.isPending || !operator} onChange={e => setLeft(l => (e.target.checked ? l.filter(x => x !== q.id) : [...l, q.id]))} />
              <span>{q.name ?? q.resource_id}</span><small>{states[q.state_id] ?? q.state_id}</small>
            </label>
            <button type="button" className={`${base.link} ${shared.inlineLink}`} onClick={() => onOpen(q.resource_id)} aria-label={`Open ${q.name ?? q.resource_id}`}>Open</button>
          </li>
        ))}
      </ul>
      <fieldset disabled={job.isPending || !operator}>
        <legend className={base.sr}>Your answer for all ticked resources</legend>
        <AnswerFields q={qs[0]} id={`g-${qs[0].id}`} value={f} set={setF} />
      </fieldset>
      {job.isError && <Alert error={job.error} />}
      {operator && <button type="submit" className={`${base.btn} ${base.btnPrimary}`} disabled={!answer || !ticked.length || job.isPending} title="Each resource is checked as if answered alone. If its state is being written now, the answer is used right after.">
        {job.isPending ? "Saving…" : `Answer ${ticked.length === qs.length ? "all " : ""}${num(ticked.length)}`}
      </button>}
    </form>
  );
}

function ChangeForm({ a, onDone, onCancel }: { a: Answered; onDone(said: string): void; onCancel(): void }) {
  const [f, setF] = useState(() => initial(a, a.answer));
  const answer = toAnswer(a, f);
  const job = useChange(async (x: Answer) => {
    await changeAnswer(a.id, x);
    const stored = x.new_secret ? await storedSecretName(a.id) : null;
    onDone(`Changed: ${a.name ?? a.resource_id}.${stored ? ` Secret saved as ${stored}.` : ""} It is written again with the new answer.`);
  });
  const form = useRef<HTMLFormElement>(null);
  // Change removes the button that had the focus: the form's first input takes it.
  useEffect(() => { form.current?.querySelector<HTMLElement>("input")?.focus(); }, []);
  const send = (e: FormEvent) => { e.preventDefault(); if (answer) job.mutate(answer); };
  return (
    <form ref={form} className={styles.changeForm} onSubmit={send} onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); if (!job.isPending) onCancel(); } }} aria-label={`Change the answer for ${a.name ?? a.resource_id}`}>
      <fieldset disabled={job.isPending}>
        <legend className={base.sr}>New answer</legend>
        <AnswerFields q={a} id={`c-${a.id}`} value={f} set={setF} />
      </fieldset>
      {job.isError && <Alert error={job.error} />}
      <button type="submit" className={`${base.btn} ${base.btnSm} ${base.btnPrimary}`} disabled={!answer || job.isPending}>{job.isPending ? "Saving…" : "Save the new answer"}</button>
      <button type="button" className={`${base.btn} ${base.btnSm} ${base.btnGhost}`} disabled={job.isPending} onClick={onCancel}>Cancel</button>
    </form>
  );
}

/** Each state's answered questions, folded. A secret shows its name only. */
export function AnsweredList({ states, running, onOpen, onAnswered }: { states: Record<string, string>; running: boolean; onOpen(id: string): void; onAnswered(said: string): void }) {
  const answered = useAnswered();
  const [editing, setEditing] = useState<string | null>(null);
  const operator = useCan("infra", "operator");
  const items = answered.data ?? [];
  // Cancel brings the "Change" button back; the focus goes to it.
  const cancel = (id: string) => { setEditing(null); setTimeout(() => document.querySelector<HTMLElement>(`[data-change="${id}"]`)?.focus(), 0); };
  const by: Record<string, Answered[]> = {};
  for (const a of items) (by[a.state_id] ??= []).push(a);
  if (!items.length) return null;
  return (
    <section className={styles.questions} aria-label="Answered questions">
      {Object.entries(by).sort(([x], [y]) => (states[x] ?? x).localeCompare(states[y] ?? y)).map(([stateId, list]) => {
        const stale = list.some(a => a.write_again);
        return (
          <details key={stateId} className={`${base.island} ${styles.answered}`}>
            <summary>Answered ({num(list.length)}) in {states[stateId] ?? stateId}{stale && (running ? <span className={base.badge} data-tone="ok">Writing again with the new answer</span> : <span className={base.badge} data-tone="warn">Write again to use the new answer</span>)}</summary>
            <ul>
              {list.map(a => (
                <li key={a.id}>
                  <span>
                    <button type="button" className={`${base.link} ${shared.inlineLink}`} onClick={() => onOpen(a.resource_id)}>{a.name ?? a.resource_id}</button>
                    {`, ${a.label}: `}<strong>{a.answer.label}</strong>
                    {a.answer.secret_id && !a.secrets.some(s => s.id === a.answer.secret_id) ? ", secret removed" : a.answer.secret_name && `, secret ${a.answer.secret_name}`}{a.answer.reason && `, ${a.answer.reason}`}
                  </span>
                  {operator && a.changeable && editing !== a.id && (
                    <button type="button" className={`${base.btn} ${base.btnSm}`} disabled={running} title={running ? "A run is going. Change an answer when it ends." : undefined} aria-label={`Change the answer for ${a.name ?? a.resource_id}`} data-change={a.id} onClick={() => setEditing(a.id)}>Change</button>
                  )}
                  {editing === a.id && <ChangeForm a={a} onCancel={() => cancel(a.id)} onDone={said => { setEditing(null); onAnswered(said); }} />}
                </li>
              ))}
            </ul>
          </details>
        );
      })}
    </section>
  );
}
