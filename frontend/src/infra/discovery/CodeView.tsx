import { useEffect, useRef, useState, type FormEvent } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { ago } from "../api";
import { answerQuestion, CHANGED, cancelRun, toWrite, useChange, useQuestions, useRun, useStartCode, type Answer, type Question, type Run, type Step } from "./codify";
import Inspector from "./Inspector";
import type { ViewProps } from "./InventoryView";
import { Failed, num, plural, Skeleton } from "./parts";
import { useSplit } from "./split";
import base from "../Infra.module.css";
import shared from "./Discovery.module.css";
import styles from "./Split.module.css";

const WORKING = ["writing", "polishing", "planning", "importing"] as const;
const STEP_LABEL: Record<Step, string> = {
  waiting: "Waiting", writing: "Writing", polishing: "Polishing", planning: "Planning", importing: "Importing",
  done: "Done", needs_you: "Needs you", cancelled: "Not written",
};

const Alert = ({ error }: { error: unknown }) => <p className={base.alert} data-tone="bad" role="alert"><span>{failure(error)}</span></p>;

/** One state's way through the four steps; the words say what the colours show. */
function Track({ step, over, changes }: { step: Step; over: boolean; changes: number | null }) {
  const at = step === "done" ? WORKING.length : WORKING.indexOf(step as (typeof WORKING)[number]);
  // A run that is over cannot still be working on anything.
  const label = over && (at >= 0 && step !== "done" || step === "waiting") ? STEP_LABEL.cancelled : STEP_LABEL[step] ?? step;
  return (
    <span className={styles.stepCell}>
      <span className={styles.steps} data-step={step} aria-hidden="true">{WORKING.map((s, i) => <i key={s} data-done={i < at || undefined} data-now={!over && i === at || undefined} />)}</span>
      <span>{label}{step === "planning" && changes != null ? `, ${plural(changes, "change")} left` : ""}</span>
    </span>
  );
}

function Progress({ run, now }: { run: Run; now: Date }) {
  const cancel = useChange(() => cancelRun(run.id));
  const running = run.status === "running";
  const done = run.states.filter(s => s.step === "done").length;
  const stuck = run.states.filter(s => s.step === "needs_you").length;
  const at = running ? run.started_at : run.finished_at ?? run.started_at;
  const head = running ? (run.cancelling ? "Stopping after the current step" : "Writing the code")
    : run.status === "cancelled" ? "Stopped" : run.status === "failed" ? "The run stopped" : "The run finished";
  return (
    <section className={`${base.island} ${styles.run}`} aria-label="Run">
      <div className={styles.runHead}>
        <h3 role="status">{running && <span className={base.spin} aria-hidden="true" />} {head}</h3>
        <span>{num(done)} of {plural(run.states.length, "state")} done{stuck ? `, ${num(stuck)} ${stuck === 1 ? "needs" : "need"} you` : ""}</span>
        <span className={base.hint}>{running ? "Started" : "Ended"} <time dateTime={at} title={new Date(at).toLocaleString()}>{ago(at, now)}</time></span>
        {running && !run.cancelling && <button type="button" className={`${base.btn} ${base.push}`} disabled={cancel.isPending} onClick={() => cancel.mutate(undefined)}>Cancel</button>}
      </div>
      <p className={base.hint}>{running ? "Nothing changes in the cloud. You can leave this page, it goes on." : run.status === "cancelled" ? "What was finished is kept. Nothing changed in the cloud." : "Nothing changed in the cloud."}</p>
      {run.error && <p className={base.alert} data-tone="bad" role="alert"><span>{run.error.message}</span></p>}
      {cancel.isError && <Alert error={cancel.error} />}
      <div className={shared.wrapTable}>
        <table className={shared.tbl}>
          <thead><tr><th scope="col">State</th><th scope="col">Progress</th><th scope="col">What happened</th></tr></thead>
          <tbody>
            {run.states.map(s => (
              <tr key={s.state_id} data-tone={s.step === "needs_you" ? "warn" : undefined}>
                <th scope="row">{s.name}</th>
                <td><Track step={s.step} over={!running} changes={s.changes_left} /></td>
                <td className={shared.missing}>{s.error?.message ?? (s.step === "done" ? "The plan shows 0 changes, apart from listed exceptions." : "")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** The answers come from the server, so a new kind of question needs no new screen. */
function QuestionCard({ q, onOpen }: { q: Question; onOpen(id: string): void }) {
  const [choice, setChoice] = useState(q.suggested ?? "");
  const [secret, setSecret] = useState("");
  const [reason, setReason] = useState("");
  const secrets = q.secrets ?? [];
  const needs = q.choices.find(c => c.id === choice)?.needs;
  const ready = !!choice && (needs !== "secret" || !!secret) && (needs !== "reason" || !!reason.trim());
  const job = useChange((a: Answer) => answerQuestion(q.id, a));
  const send = (e: FormEvent) => {
    e.preventDefault();
    if (ready) job.mutate({ choice, ...(needs === "secret" && { secret_id: secret }), ...(needs === "reason" && { reason: reason.trim() }) });
  };
  return (
    <form className={`${base.island} ${styles.question}`} onSubmit={send} aria-label={`${q.title}, ${q.resource_name}`}>
      <h4>{q.title}</h4>
      <p className={base.hint}>
        <button type="button" className={`${base.link} ${shared.inlineLink}`} onClick={() => onOpen(q.resource_id)}>{q.resource_name}</button>, {q.type}, in {q.state_name}
      </p>
      <p>{q.text}</p>
      <fieldset disabled={job.isPending}>
        <legend className={base.sr}>Your answer</legend>
        {q.choices.map(c => {
          const none = c.needs === "secret" && secrets.length === 0;
          return (
            <div key={c.id}>
              <label>
                <input type="radio" name={`q-${q.id}`} checked={choice === c.id} disabled={none} onChange={() => setChoice(c.id)} />
                <span>{c.label}{q.suggested === c.id && <span className={base.badge} data-tone="ok">Suggested</span>}</span>
              </label>
              {(c.hint || none) && <small>{none ? "There is no saved secret to read from." : c.hint}</small>}
              {choice === c.id && c.needs === "secret" && !none && (
                <select className={shared.select} aria-label="Secret to read from" value={secret} onChange={e => setSecret(e.target.value)}>
                  <option value="">Pick a secret…</option>
                  {secrets.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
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
  const client = useQueryClient();
  const run = useRun();
  const split = useSplit();
  const running = run.data?.status === "running";
  const questions = useQuestions(running);
  const start = useStartCode();
  const open = questions.data ?? [];
  const pending = toWrite(split.data?.states ?? []);
  const accepted = split.data?.states.some(s => s.accepted);
  // When a run ends, the counts, questions and states it changed are read again.
  const was = useRef(running);
  useEffect(() => {
    if (was.current && !running) CHANGED.filter(k => k !== "codify").forEach(k => void client.invalidateQueries({ queryKey: ["infra", k] }));
    was.current = running;
  }, [running, client]);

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
        <div className={`${styles.list} ${styles.scroll}`}>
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
                  <h2>{accepted ? "Nothing left to write" : "Accept a state first"}</h2>
                  <p>{accepted ? "Every accepted state is in code." : "Code is written only for states you reviewed and accepted in the split."}</p>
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
              <p className={base.hint}>Each one holds back only its own resource, not the rest of its state.</p>
              {open.map(q => <QuestionCard key={q.id} q={q} onOpen={view.onOpen} />)}
            </section>
          )}
        </div>
        {view.openId && <Inspector key={view.openId} id={view.openId} now={view.now} onOpen={view.onOpen} onClose={view.onClose} onCheckPath={view.onCheckPath} onCanvas={view.onCanvas} />}
      </div>
    </>
  );
}
