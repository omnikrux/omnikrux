import { useEffect, useRef, useState, type FormEvent } from "react";
import { failure } from "../../api/http";
import { ago } from "../api";
import { answerQuestion, cancelRun, useChange, useQuestions, useRun, useStartCode, useWritable, type Answer, type Question, type Run, type Step } from "./codify";
import Inspector from "./Inspector";
import type { ViewProps } from "./InventoryView";
import { Failed, num, plural, Skeleton } from "./parts";
import { BUCKETS, useSplit, type Bucket } from "./split";
import base from "../Infra.module.css";
import shared from "./Discovery.module.css";
import styles from "./Split.module.css";

const WORKING = ["writing", "polishing", "planning", "importing"] as const;
const STEP_LABEL: Record<Step, string> = {
  waiting: "Waiting", writing: "Writing", polishing: "Polishing", planning: "Planning", importing: "Importing",
  done: "Done", needs_you: "Needs you", failed: "Failed", cancelled: "Not written",
};

const Alert = ({ error }: { error: unknown }) => <p className={base.alert} data-tone="bad" role="alert"><span>{failure(error)}</span></p>;

/** One state's way through the four steps; the words say what the colours show. */
function Track({ step, changes }: { step: Step; changes: number | null }) {
  const at = step === "done" ? WORKING.length : WORKING.indexOf(step as (typeof WORKING)[number]);
  return (
    <span className={styles.stepCell}>
      <span className={styles.steps} data-step={step} aria-hidden="true">{WORKING.map((s, i) => <i key={s} data-done={i < at || undefined} data-now={i === at || undefined} />)}</span>
      <span>{STEP_LABEL[step] ?? step}{step === "planning" && changes != null ? `, ${plural(changes, "change")} left` : ""}</span>
    </span>
  );
}

function Progress({ run, now }: { run: Run; now: Date }) {
  const cancel = useChange(() => cancelRun(run.id));
  const running = run.status === "running";
  const done = run.states.filter(s => s.step === "done").length;
  const stuck = run.states.filter(s => s.step === "needs_you").length;
  const failed = run.states.filter(s => s.step === "failed").length;
  const at = running ? run.created_at : run.finished_at ?? run.created_at;
  const head = running ? (run.cancel ? "Stopping after the current step" : "Writing the code")
    : run.status === "cancelled" ? "Stopped" : "The run finished";
  return (
    <section className={`${base.island} ${styles.run}`} aria-label="Run">
      <div className={styles.runHead}>
        <h3 role="status">{running && <span className={base.spin} aria-hidden="true" />} {head}</h3>
        <span>{num(done)} of {plural(run.states.length, "state")} done{stuck ? `, ${num(stuck)} ${stuck === 1 ? "needs" : "need"} you` : ""}{failed ? `, ${num(failed)} failed` : ""}</span>
        <span className={base.hint}>{running ? "Started" : "Ended"} <time dateTime={at} title={new Date(at).toLocaleString()}>{ago(at, now)}</time></span>
        {running && !run.cancel && <button type="button" className={`${base.btn} ${base.push}`} disabled={cancel.isPending} onClick={() => cancel.mutate(undefined)}>Cancel</button>}
      </div>
      <p className={base.hint}>{running ? "Nothing changes in the cloud. You can leave this page, it goes on." : run.status === "cancelled" ? "What was finished is kept. Nothing changed in the cloud." : "Nothing changed in the cloud."}</p>
      {cancel.isError && <Alert error={cancel.error} />}
      <div className={shared.wrapTable}>
        <table className={shared.tbl}>
          <thead><tr><th scope="col">State</th><th scope="col">Progress</th><th scope="col">What happened</th></tr></thead>
          <tbody>
            {run.states.map(s => (
              <tr key={s.state_id} data-tone={s.step === "needs_you" ? "warn" : s.step === "failed" ? "bad" : undefined}>
                <th scope="row">{s.name}</th>
                <td><Track step={s.step} changes={s.changes_left} /></td>
                <td className={shared.missing}>{s.message ?? (s.step === "done" ? "The plan shows 0 changes, apart from listed exceptions." : "")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** The answers come from the server, so a new kind of question needs no new screen. */
function QuestionCard({ q, state, onOpen }: { q: Question; state: string; onOpen(id: string): void }) {
  const [choice, setChoice] = useState(q.suggested ?? "");
  const [secret, setSecret] = useState("");
  const [reason, setReason] = useState("");
  const name = q.name ?? q.resource_id;
  const needs = q.choices.find(c => c.id === choice)?.needs;
  const ready = !!choice && (needs !== "secret" || !!secret) && (needs !== "reason" || !!reason.trim());
  const job = useChange((a: Answer) => answerQuestion(q.id, a));
  const send = (e: FormEvent) => {
    e.preventDefault();
    if (ready) job.mutate({ choice, ...(needs === "secret" && { secret_id: secret }), ...(needs === "reason" && { reason: reason.trim() }) });
  };
  return (
    <form className={`${base.island} ${styles.question}`} onSubmit={send} aria-label={`${q.label}, ${name}`}>
      <h4>{q.label}</h4>
      <p className={base.hint}>
        <button type="button" className={`${base.link} ${shared.inlineLink}`} onClick={() => onOpen(q.resource_id)}>{name}</button>{q.type && `, ${q.type}`}, in {state}
      </p>
      <p>{q.message}</p>
      <fieldset disabled={job.isPending}>
        <legend className={base.sr}>Your answer</legend>
        {q.choices.map(c => {
          const none = c.needs === "secret" && q.secrets.length === 0;
          return (
            <div key={c.id}>
              <label>
                <input type="radio" name={`q-${q.id}`} checked={choice === c.id} disabled={none} onChange={() => setChoice(c.id)} />
                <span>{c.label}{q.suggested === c.id && <span className={base.badge} data-tone="ok">Suggested</span>}</span>
              </label>
              {none && <small>There is no saved secret to read from.</small>}
              {choice === c.id && c.needs === "secret" && !none && (
                <select className={shared.select} aria-label="Secret to read from" value={secret} onChange={e => setSecret(e.target.value)}>
                  <option value="">Pick a secret…</option>
                  {q.secrets.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
                </select>
              )}
              {choice === c.id && c.needs === "reason" && (
                <textarea className={shared.find} aria-label="Reason" placeholder="Why is this safe to ignore? Saved with the code, so never write the value itself." maxLength={500} value={reason} onChange={e => setReason(e.target.value)} />
              )}
            </div>
          );
        })}
      </fieldset>
      {job.isError && <Alert error={job.error} />}
      <button type="submit" className={`${base.btn} ${base.btnPrimary}`} disabled={!ready || job.isPending}>{job.isPending ? "Saving…" : "Answer and plan again"}</button>
    </form>
  );
}

export default function CodeView(view: ViewProps) {
  const run = useRun();
  const split = useSplit();
  const running = run.data?.status === "running";
  const questions = useQuestions(running);
  const start = useStartCode();
  // Picking a home for something nothing was written for waits behind what holds the code back.
  const open = [...(questions.data ?? [])].sort((a, b) => Number(a.kind === "two_states") - Number(b.kind === "two_states"));
  // The server sends one per resource with no clear home, which can be thousands.
  const [limit, setLimit] = useState(20);
  const pending = useWritable(split.data?.states ?? []);
  const accepted = split.data?.states.some(s => s.accepted);
  // Cancel, an answer or a finished run removes the control that had the focus.
  const list = useRef<HTMLDivElement>(null);
  const cancelling = run.data?.cancel;
  useEffect(() => { if (document.activeElement === document.body) list.current?.focus(); }, [open.length, running, cancelling]);

  const write = pending.length > 0 && !running && (
    <button type="button" className={`${base.btn} ${base.btnPrimary}`} disabled={start.isPending} onClick={() => start.mutate(pending.map(s => s.id))}>
      Write the code for {plural(pending.length, "state")}
    </button>
  );

  return (
    <>
      <div className={shared.head}>
        <h2>Write the code</h2>
        <span className={base.hint}>OpenTofu code per state, proven by a plan with 0 changes.</span>
        {run.data && <span className={base.push}>{write}</span>}
      </div>
      <div className={styles.work} data-panel={view.openId ? true : undefined}>
        <div ref={list} tabIndex={-1} className={`${styles.list} ${styles.scroll}`}>
          {run.isPending && <Skeleton what="the run" />}
          {run.isError && <Failed error={run.error} kept={!!run.data} retry={() => void run.refetch()} />}
          {split.isError && <Failed error={split.error} kept={!!split.data} retry={() => void split.refetch()} />}
          {start.isError && <Alert error={start.error} />}
          {run.data === null && split.data && (
            <section className={`${base.island} ${base.empty}`}>
              {pending.length > 0 ? (
                <>
                  <h2>No code written yet</h2>
                  <p>OmniKrux reads each resource of the accepted states, writes the code and plans it until nothing would change. It asks you about what it cannot finish alone. Nothing changes in the cloud.</p>
                  {write}
                </>
              ) : (
                <>
                  <h2>{accepted ? "Nothing to write" : "Accept a state first"}</h2>
                  <p>{accepted ? "The accepted states are built from definitions in Build, so their code is not written from the cloud." : "Code is written only for states you reviewed and accepted in the split."}</p>
                  <a className={base.btn} href="#/infra/split">Open the split</a>
                </>
              )}
            </section>
          )}
          {run.data && <Progress run={run.data} now={view.now} />}
          {questions.isError && <Failed error={questions.error} kept={open.length > 0} retry={() => void questions.refetch()} />}
          {open.length > 0 && (
            <section className={styles.questions} aria-labelledby="infra-questions">
              <h3 id="infra-questions">Questions for you ({num(open.length)})</h3>
              <p className={base.hint}>Each one holds back only its own resource, not the rest of its state. If its state is being written now, your answer is used right after.</p>
              {open.slice(0, limit).map(q => <QuestionCard key={q.id} q={q} state={split.data?.states.find(s => s.id === q.state_id)?.name ?? BUCKETS[q.state_id as Bucket] ?? q.state_id} onOpen={view.onOpen} />)}
              {open.length > limit && <button type="button" className={base.btn} onClick={() => setLimit(n => n + 20)}>Show more ({num(open.length - limit)} left)</button>}
            </section>
          )}
        </div>
        {view.openId && <Inspector key={view.openId} id={view.openId} now={view.now} onOpen={view.onOpen} onClose={view.onClose} onCheckPath={view.onCheckPath} onCanvas={view.onCanvas} />}
      </div>
    </>
  );
}
