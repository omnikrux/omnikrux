import { useEffect, useRef, useState, type FormEvent } from "react";
import { useCan } from "../../api/useCan";
import { failure } from "../../api/http";
import { ago } from "../api";
import { answerQuestion, cancelRun, storedSecretName, useAdopted, useChange, useQuestions, useRun, useStartCode, useWritable, type Answer, type Question, type Run, type Step } from "./codify";
import { goneText } from "../build/api";
import Inspector from "./Inspector";
import type { ViewProps } from "./InventoryView";
import { Failed, num, plural, Skeleton } from "./parts";
import { AnswerFields, AnsweredList, GroupCard, groupKey, initial, toAnswer } from "./Answers";
import { BUCKETS, useSplit } from "./split";
import { useNow } from "../../hooks/useNow";
import { elapsed } from "../build/model";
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
function Track({ step, changes, since }: { step: Step; changes: number | null; since?: string }) {
  const now = useNow(1000);
  const at = step === "done" ? WORKING.length : WORKING.indexOf(step as (typeof WORKING)[number]);
  return (
    <span className={styles.stepCell}>
      <span className={styles.steps} data-step={step} aria-hidden="true">{WORKING.map((s, i) => <i key={s} data-done={i < at || undefined} data-now={i === at || undefined} />)}</span>
      <span>{STEP_LABEL[step] ?? step}{step === "planning" && changes != null ? `, ${plural(changes, "change")} left` : ""}{since && at >= 0 && at < WORKING.length && <span role="timer">, {elapsed(since, now)}</span>}</span>
    </span>
  );
}

function Progress({ run, now, asking, asks, onJump, onCancel, onRetry }: { run: Run; now: Date; asking: number; asks(stateId: string): boolean; onJump(stateId?: string): void; onCancel(): void; onRetry(stateId: string): void }) {
  const cancel = useChange(async () => { await cancelRun(run.id); onCancel(); });
  const operator = useCan("infra", "operator");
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
        {asking > 0 && <button type="button" className={`${base.btn} ${base.btnSm}`} onClick={() => onJump()}>{asking === 1 ? "1 question needs you" : `${num(asking)} questions need you`}</button>}
        <span className={base.hint}>{running ? "Started" : "Ended"} <time dateTime={at} title={new Date(at).toLocaleString()}>{ago(at, now)}</time></span>
        {operator && running && !run.cancel && <button type="button" className={`${base.btn} ${base.push}`} disabled={cancel.isPending} onClick={() => cancel.mutate(undefined)}>Cancel</button>}
      </div>
      <p className={base.hint}>{running ? "Nothing changes in the cloud. You can leave this page, it goes on. The first run for a cloud downloads its OpenTofu provider and can take minutes." : run.status === "cancelled" ? "What was finished is kept. Nothing changed in the cloud." : "Nothing changed in the cloud."}</p>
      {cancel.isError && <Alert error={cancel.error} />}
      <div className={shared.wrapTable}>
        <table className={`${shared.tbl} ${styles.runs}`}>
          <thead><tr><th scope="col">State</th><th scope="col">Progress</th><th scope="col">What happened</th></tr></thead>
          <tbody>
            {run.states.map(s => (
              <tr key={s.state_id} data-tone={s.gone || s.step === "needs_you" ? "warn" : s.step === "failed" ? "bad" : undefined}>
                <th scope="row" className={styles.stateName}>{s.environment_id ? <a href={`#/infra/build/${encodeURIComponent(s.environment_id)}`}>{s.name}</a> : s.name}</th>
                <td><Track step={s.step} changes={s.changes_left} since={running ? s.started_at : undefined} /></td>
                <td className={shared.missing} style={{ whiteSpace: "pre-line", overflowWrap: "anywhere" }}>
                  {/* The stored "N resources need you." is as old as the run; the count under it is now. */}
                  {s.gone ? `Out of date: ${goneText(s.gone)}.` : s.needs_you !== undefined && /^\d+ resources? needs? you\.$/.test(s.message ?? "") ? "" : s.message ?? (s.step === "done" ? "The plan shows 0 changes, apart from listed exceptions." : "")}
                  {!!(s.in_code || s.exceptions || s.needs_you) && (
                    <span className={styles.tally}>
                      {num(s.in_code ?? 0)} in code{s.exceptions ? `, ${plural(s.exceptions, "exception")}` : ""}
                      {s.needs_you ? <>, {asks(s.state_id)
                        ? <button type="button" className={`${base.link} ${shared.inlineLink}`} onClick={() => onJump(s.state_id)}>{num(s.needs_you)} {s.needs_you === 1 ? "needs" : "need"} you</button>
                        : `${num(s.needs_you)} ${s.needs_you === 1 ? "needs" : "need"} you`}</> : ""}
                    </span>
                  )}
                  {s.log && (s.step === "failed" || s.step === "needs_you") && <details><summary>Show the log</summary><pre className={styles.rawLog} tabIndex={0}>{s.log}</pre></details>}
                  {s.step === "failed" && operator && !running && <button type="button" className={`${base.btn} ${base.btnSm}`} aria-label={`Retry ${s.name}`} onClick={() => onRetry(s.state_id)}>Retry</button>}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

/** The answers come from the server, so a new kind of question needs no new screen. */
function QuestionCard({ q, state, onOpen, onAnswered }: { q: Question; state: string; onOpen(id: string): void; onAnswered(said: string): void }) {
  const [f, setF] = useState(() => initial(q));
  const operator = useCan("infra", "operator");
  const name = q.name ?? q.resource_id;
  const answer = toAnswer(q, f);
  // Told here and not after the refetch: by then this card is gone.
  const job = useChange(async (a: Answer) => { await answerQuestion(q.id, a);
    const stored = a.new_secret ? await storedSecretName(q.id) : null;
    onAnswered(`Saved: ${name}, ${q.choices.find(c => c.id === a.choice)?.label ?? a.choice}.${stored ? ` Secret saved as ${stored}.` : ""}`);
  });
  const send = (e: FormEvent) => {
    e.preventDefault();
    if (answer) job.mutate(answer);
  };
  return (
    <form className={`${base.island} ${styles.question}`} onSubmit={send} aria-label={`${q.label}, ${name}`} data-q={q.id}>
      <h4 tabIndex={-1}>{q.kind === "two_states" ? `Which state does ${name} belong to?` : q.label}</h4>
      <p className={base.hint}>
        <button type="button" className={`${base.link} ${shared.inlineLink}`} onClick={() => onOpen(q.resource_id)}>{name}</button>{q.cluster ? `, node group of cluster ${q.cluster}` : q.type && `, ${q.type}`}{q.region && `, ${q.region}`}, in {state}
      </p>
      <p>{q.message}</p>
      <fieldset disabled={job.isPending || !operator}>
        <legend className={base.sr}>Your answer</legend>
        <AnswerFields q={q} id={q.id} value={f} set={setF} />
      </fieldset>
      {job.isError && <Alert error={job.error} />}
      {operator && <button type="submit" className={`${base.btn} ${base.btnPrimary}`} disabled={!answer || job.isPending}>{job.isPending ? "Saving…" : "Answer and plan again"}</button>}
    </form>
  );
}

export default function CodeView(view: ViewProps) {
  const run = useRun();
  const split = useSplit();
  const running = run.data?.status === "running";
  const questions = useQuestions(running);
  const start = useStartCode();
  const operator = useCan("infra", "operator");
  // Picking a home for something nothing was written for waits behind what holds the code back.
  const open = [...(questions.data ?? [])].sort((a, b) => Number(a.kind === "two_states") - Number(b.kind === "two_states"));
  // Paged: a big account can still hold many questions at once.
  const [limit, setLimit] = useState(20);
  // Two or more with the same kind and choices are one card.
  const groups = new Map<string, Question[]>();
  for (const q of open) groups.set(groupKey(q), [...(groups.get(groupKey(q)) ?? []), q]);
  const cards = [...groups.values()].sort((x, y) => open.indexOf(x[0]) - open.indexOf(y[0]));
  const names: Record<string, string> = { ...BUCKETS, ...Object.fromEntries((split.data?.states ?? []).map(s => [s.id, s.name])) };
  const pending = useWritable(split.data?.states ?? []);
  const accepted = split.data?.states.some(s => s.accepted);
  const unaccepted = split.data?.states.filter(s => !s.accepted).length ?? 0;
  const leftOut = split.data?.left_out ?? 0;
  // Unticked states, so one that becomes writable later starts ticked.
  const [unticked, setUnticked] = useState<string[]>([]);
  const chosen = pending.filter(s => !unticked.includes(s.id));
  const adopted = useAdopted();
  const added = adopted && run.data?.id === adopted.run ? run.data.states.find(s => s.state_id === adopted.state_id)?.step : null;
  // Cancel, an answer or a finished run removes the control that had the focus.
  const list = useRef<HTMLDivElement>(null);
  const cancelling = run.data?.cancel;
  useEffect(() => { if (document.activeElement === document.body) list.current?.focus(); }, [open.length, running, cancelling]);
  const writeButton = useRef<HTMLButtonElement>(null);
  const [cancelled, setCancelled] = useState(false);
  useEffect(() => { if (cancelled && !running && writeButton.current) { writeButton.current.focus(); setCancelled(false); } });
  const [saved, setSaved] = useState("");
  // Where the focus goes once it is on screen: a question's id, "all" for the list, "saved" for the last answer.
  const [want, setWant] = useState<string | null>(null);
  useEffect(() => {
    if (!want) return;
    const el = list.current?.querySelector<HTMLElement>(want === "all" ? "#infra-questions" : want === "saved" ? "[data-saved]" : `[data-q="${want}"] h4`);
    if (!el) return;
    el.scrollIntoView?.({ block: "nearest" });
    el.focus();
    setWant(null);
  });
  const jump = (stateId?: string) => {
    const at = stateId ? open.findIndex(q => q.state_id === stateId) : -1;
    if (at >= limit) setLimit(at + 1);
    setWant(at < 0 ? "all" : open[at].id);
  };
  const answered = (id: string, said: string) => {
    const at = open.findIndex(q => q.id === id);
    setSaved(said);
    setWant((open[at + 1] ?? open.find(q => q.id !== id))?.id ?? "saved");
  };

  const write = operator && pending.length > 0 && !running && (
    <button ref={writeButton} type="button" className={`${base.btn} ${base.btnPrimary}`} disabled={start.isPending || chosen.length === 0} onClick={() => start.mutate(chosen.map(s => s.id))}>
      Write the code for {plural(chosen.length, "state")}
    </button>
  );

  const picks = operator && (
    <ul className={styles.picks} aria-label="States to write">
      {pending.map(s => (
        <li key={s.id}>
          <label>
            <input type="checkbox" aria-label={`${s.name}, ${plural(s.count, "resource")}`} checked={!unticked.includes(s.id)} onChange={e => setUnticked(u => (e.target.checked ? u.filter(x => x !== s.id) : [...u, s.id]))} />
            <span>{s.name}</span><small>{plural(s.count, "resource")}</small>
          </label>
        </li>
      ))}
    </ul>
  );

  return (
    <>
      <div className={shared.head}>
        <h2>Write the code</h2>
        <span className={base.hint}>OpenTofu code per state, proven by a plan with 0 changes.</span>
        {run.data && <span className={base.push}>{write}</span>}
      </div>
      <div className={styles.work} data-panel={view.openId ? true : undefined}>
        <div ref={list} tabIndex={-1} className={`${styles.list} ${styles.scroll} ${styles.quiet}`}>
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
                  {picks}
                  {write}
                  <p className={base.hint}>Two states are written at a time, about half a minute each. The first run for a cloud downloads its OpenTofu provider and can take minutes.</p>
                  {unaccepted > 0 && <p className={base.hint}>{plural(unaccepted, "state")} {unaccepted === 1 ? "is" : "are"} not accepted yet. <a href="#/infra/split">Open Split</a></p>}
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
          {added !== null && <p className={base.hint} role="status">{added === "failed" || added === "cancelled" ? `${adopted!.resource} is not in code yet: writing ${adopted!.state} did not finish.` : `${adopted!.resource} added to ${adopted!.state}.`}</p>}
          {run.data && !running && pending.length > 0 && picks}
          {run.data && <Progress run={run.data} now={view.now} asking={open.length} asks={id => open.some(q => q.state_id === id)} onJump={jump} onCancel={() => setCancelled(true)} onRetry={id => start.mutate([id])} />}
          {leftOut > 0 && <p className={base.hint}>{plural(leftOut, "resource")} {leftOut === 1 ? "is" : "are"} left out. <a href="#/infra/split/left_out">See them</a></p>}
          <p className={saved ? base.hint : base.sr} role="status" tabIndex={-1} data-saved>{saved}</p>
          {run.data !== undefined && <AnsweredList states={names} running={running} onOpen={view.onOpen} onAnswered={said => { setSaved(said); setWant("saved"); }} />}
          {questions.isError && <Failed error={questions.error} kept={open.length > 0} retry={() => void questions.refetch()} />}
          {open.length > 0 && (
            <section className={styles.questions} aria-labelledby="infra-questions">
              <h3 id="infra-questions" tabIndex={-1}>Questions for you ({num(open.length)})</h3>
              <p className={base.hint}>Each one holds back only its own resource, not the rest of its state. If its state is being written now, your answer is used right after.</p>
              {cards.slice(0, limit).map(c => c.length > 1
                ? <GroupCard key={c[0].id} qs={c} states={names} onOpen={view.onOpen} onAnswered={said => answered(c[0].id, said)} />
                : <QuestionCard key={c[0].id} q={c[0]} state={names[c[0].state_id] ?? c[0].state_id} onOpen={view.onOpen} onAnswered={said => answered(c[0].id, said)} />)}
              {cards.length > limit && <button type="button" className={base.btn} onClick={() => setLimit(n => n + 20)}>Show more ({num(cards.length - limit)} left)</button>}
            </section>
          )}
        </div>
        {view.openId && <Inspector key={view.openId} id={view.openId} now={view.now} onOpen={view.onOpen} onClose={view.onClose} onCheckPath={view.onCheckPath} onCanvas={view.onCanvas} />}
      </div>
    </>
  );
}
