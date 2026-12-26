// One incident: its state, how long, how bad, what happened (as text, never HTML), who has it with
// the buttons, a note box, how bad, and Close. A person without the Operator role reads the same
// and sees one line saying why there are no buttons. A 409 "taken" says who has it now and never
// takes it over by itself: the page reads the incident again and the person decides.

import { useEffect, useRef, useState } from "react";
import { useCan } from "../../api/useCan";
import { useSignedIn } from "../../api/session";
import { failure } from "../../api/http";
import { DeleteReviewDialog } from "../DeleteReviewDialog";
import { ago } from "../../features/shell/NoticeBell";
import { clockTime } from "../alerts/page/words";
import { durationWords } from "../alerts/format";
import {
  useAddNote, useClose, useIncident, useSetPublic, useSetSeverity, useTake, type IncidentDetail, type IncidentError, type Severity,
} from "./api";
import { ChangesBefore } from "./Before";
import { EVENT_WORDS, NO_ROLE, SEVERITY_WORDS, stateWords, takeAction, timeWords } from "./words";
import v from "../alerts/silences/Silences.module.css";
import s from "./Incidents.module.css";

export const NOTE_MAX = 2000;
const PUBLIC_MAX = 1000;
export const STILL_FIRING = "This alert is still firing. Closing the incident does not stop it. A new one opens only if it goes back to OK and fires again.";
export const GONE = "That incident is not there. Go back to the list.";

export function IncidentPage({ id, back, ruleHref, openCheck }: { id: string; back(): void; ruleHref(rule: string): string; openCheck(check: string): void }) {
  const query = useIncident(id);
  const data = query.data;
  const body = !data
    ? query.isError
      ? (
        <div className={v.note} role="alert">
          <p>{query.error.code === "not_found" ? GONE : `The incident couldn't be read. ${failure(query.error, "try again")}`}</p>
          {query.error.code !== "not_found" && <div><button type="button" className={v.small} onClick={() => void query.refetch()}>Try again</button></div>}
        </div>
      )
      : <p className={v.empty} role="status">Loading…</p>
    : <Loaded i={data} stale={query.isError ? query.dataUpdatedAt : null} ruleHref={ruleHref} openCheck={openCheck} />;
  return (
    <section className={`${v.view} ${s.page}`} aria-label="Incident">
      <button type="button" className={`${v.small} ${s.back}`} onClick={back}>All incidents</button>
      {body}
    </section>
  );
}

function Loaded({ i, stale, ruleHref, openCheck }: { i: IncidentDetail; stale: number | null; ruleHref(rule: string): string; openCheck(check: string): void }) {
  const operator = useCan("monitoring", "operator");
  const me = useSignedIn()?.name ?? null;
  const take = useTake();
  const note = useAddNote();
  const severity = useSetSeverity();
  const close = useClose();
  const [error, setError] = useState<string | null>(null);
  const [text, setText] = useState("");
  const [closing, setClosing] = useState(false);
  const [what, setWhat] = useState("");
  const closeButton = useRef<HTMLButtonElement>(null);
  const titleRef = useRef<HTMLHeadingElement>(null);
  useEffect(() => { titleRef.current?.focus(); }, []); // the pressed row is gone: focus lands on the title
  const now = Date.now();
  const shown = (err: IncidentError) => setError(err.message);
  const action = takeAction(i, me, operator);
  const fixed = i.state === "fixed";

  const doTake = () => { setError(null); take.mutate({ id: i.id, over: action === "over" ? i.taken_by : null }, { onError: shown }); };
  const addNote = () => {
    const t = text.trim();
    if (!t) return;
    setError(null);
    note.mutate({ id: i.id, text: t }, { onSuccess: () => setText(""), onError: shown });
  };
  const doClose = () => {
    setError(null);
    close.mutate({ id: i.id, what: what.trim() || null }, { onSuccess: () => { setClosing(false); setWhat(""); }, onError: (e) => { setClosing(false); shown(e); } });
  };

  return (
    <>
      <h2 ref={titleRef} tabIndex={-1} className={s.pageTitle}>{i.title}</h2>
      <p className={s.facts}>
        <span className={s.pill} data-state={i.state}>{stateWords(i)}</span>
        <span>{timeWords(i, now)}</span>
        <span>How bad: {SEVERITY_WORDS[i.severity]}</span>
        {i.project_name && <span>{i.project_name}</span>}
        {i.rule_id && <a className={s.link} href={ruleHref(i.rule_id)}>Alert rule</a>}
        {!i.rule_id && i.target_id?.startsWith("check:") && <a className={s.link} href="#website" onClick={(e) => { e.preventDefault(); openCheck(i.target_id!.slice(6).replace(/:cert$/, "")); }}>Website</a>}
      </p>
      {stale !== null && <p className={v.problem} role="status">Couldn't refresh the incident. Showing what was read {ago(new Date(stale).toISOString())}.</p>}
      {error && <p className={v.formError} role="alert">{error}</p>}
      {i.what && <p className={s.reason}>{i.what}</p>}
      {i.instructions_url && <p className={s.reason}>What to do: <a className={s.link} href={i.instructions_url} target="_blank" rel="noreferrer">{i.instructions_url}</a></p>}

      {i.link?.startsWith("#") && <p className={s.reason}>Where it happens: <a className={s.link} href={i.link}>{i.link.startsWith("#kind=") || i.link === "#/kubernetes" ? "Open in Kubernetes" : "Open in OmniKrux"}</a></p>}

      {i.proof && i.proof.failing_since && (
        <dl className={s.proof} aria-label="What failed">
          {i.proof.error && <><dt>What failed</dt><dd>{i.proof.error}{i.proof.status !== null && ` (code ${i.proof.status})`}</dd></>}
          <dt>Last worked</dt><dd>{i.proof.last_ok_at ? clockTime(i.proof.last_ok_at) : "Never, as far as OmniKrux saw"}</dd>
          <dt>Failing since</dt><dd>{clockTime(i.proof.failing_since)}</dd>
          {i.down_seconds != null && <><dt>{i.proof.ended_at || i.closed_at ? "From the first failure to the end" : "Since the first failure"}</dt><dd>{durationWords(i.down_seconds)}</dd></>}
          {i.proof.tries !== null && <><dt>Tries</dt><dd>{i.proof.tries}</dd></>}
        </dl>
      )}

      <div className={s.section}>
        <h3 className={s.sectionTitle}>Who has it</h3>
        <div className={s.buttons}>
          <span>{i.taken_by ? (fixed ? `${i.taken_by} had it` : i.taken_by) : fixed ? "Closed" : "Nobody yet"}</span>
          {action && (
            <button type="button" className={action === "take" ? v.primary : v.secondary} aria-disabled={take.isPending || undefined}
              onClick={() => { if (!take.isPending) doTake(); }}>
              {take.isPending ? "Saving…" : action === "take" ? "I am on it" : "Take it over"}
            </button>
          )}
          {operator && !fixed && (
            <button ref={closeButton} type="button" className={v.secondary} onClick={() => { setError(null); setClosing(true); }}>Close incident…</button>
          )}
        </div>
        {!operator && <p className={s.reason}>{NO_ROLE}</p>}
      </div>

      {operator && !fixed && (
        <div className={s.inline}>
          <label className={v.field}>
            <span className={v.label}>How bad</span>
            <select className={v.input} value={i.severity} aria-disabled={severity.isPending || undefined}
              onChange={(e) => { setError(null); severity.mutate({ id: i.id, severity: e.target.value as Severity }, { onError: shown }); }}>
              {(["critical", "warning", "info"] as const).map((x) => <option key={x} value={x}>{SEVERITY_WORDS[x]}</option>)}
            </select>
          </label>
        </div>
      )}

      <div className={s.section}>
        <h3 className={s.sectionTitle}>What happened</h3>
        {i.events.length === 0 ? <p className={v.empty}>Nothing yet.</p> : (
          <ol className={s.timeline} aria-label="What happened">
            {i.events.map((e) => (
              <li key={e.id} className={s.event}>
                {/* the fired text of a website says its times in UTC; the facts below it show them in the person's time */}
                <p className={s.eventText}>{e.kind === "fired" && i.proof?.failing_since ? i.title : e.text}</p>
                <p className={s.eventWhen}>{EVENT_WORDS[e.kind] ?? e.kind}, {clockTime(e.at)}{e.who ? `, ${e.who}` : ""}</p>
              </li>
            ))}
          </ol>
        )}
        {operator && !fixed && (
          <form className={s.noteForm} onSubmit={(e) => { e.preventDefault(); addNote(); }}>
            <label className={v.field}>
              <span className={v.label}>Add a note</span>
              <textarea className={v.input} rows={2} maxLength={NOTE_MAX} value={text} onChange={(e) => setText(e.target.value)} />
            </label>
            <div className={s.buttons}>
              <button type="submit" className={v.secondary} aria-disabled={note.isPending || !text.trim() || undefined}>{note.isPending ? "Saving…" : "Add note"}</button>
              <span className={s.counter}>{text.length} / {NOTE_MAX}</span>
            </div>
          </form>
        )}
      </div>

      {operator && i.status_page && <OnStatusPage key={i.id} i={i} />}

      <ChangesBefore openedAt={i.opened_at} />

      {closing && (
        <DeleteReviewDialog title="Close this incident?" action="Close incident" busy={close.isPending} error={null} restoreFocusTo={closeButton}
          onCancel={() => setClosing(false)} onConfirm={doClose}>
          {i.firing === true && <p>{STILL_FIRING}</p>}
          <label className={v.field}>
            <span className={v.label}>What fixed it (optional)</span>
            <input className={v.input} maxLength={500} value={what} onChange={(e) => setWhat(e.target.value)} />
          </label>
        </DeleteReviewDialog>
      )}
    </>
  );
}

const published = (i: IncidentDetail) => ({ show: i.on_status_page ?? false, text: i.public_text ?? null });

/** M25: whether strangers read about this incident, and in which words. Off by default. */
function OnStatusPage({ i }: { i: IncidentDetail }) {
  const save = useSetPublic();
  const now = published(i);
  // What this form's choice started from: a save says so, and is refused if it says something else by now.
  const [base, setBase] = useState(now);
  const [show, setShow] = useState(now.show);
  const [text, setText] = useState(now.text ?? "");
  const [saved, setSaved] = useState<ReturnType<typeof published> | null>(null);
  const changed = now.show !== base.show || now.text !== base.text;
  const take = () => { setBase(now); setShow(now.show); setText(now.text ?? ""); };
  const box = useRef<HTMLTextAreaElement>(null);
  // The two buttons go away once pressed: focus moves to the words.
  const settle = (choose: () => void) => { choose(); save.reset(); box.current?.focus(); };
  // Somebody else changed it: show what it says now, unless that would drop what this person changed.
  if (changed && ((show === base.show && text === (base.text ?? "")) || (show === now.show && text === (now.text ?? "")))) take();
  const ok = !show || text.trim().length > 0;
  return (
    <form className={`${s.section} ${s.noteForm}`} aria-label="Status page" onSubmit={(e) => {
      e.preventDefault();
      if (ok && !save.isPending) save.mutate({ id: i.id, show, text, was_show: base.show, was_text: base.text }, {
        onSuccess: (data, sent) => {
          const stored = published(data);
          setSaved(stored);
          setBase(stored);
          setText((t) => (t === sent.text ? (stored.text ?? "") : t));
        },
      });
    }}>
      <h3 className={s.sectionTitle}>Status page</h3>
      <label className={s.check}>
        <input type="checkbox" checked={show} onChange={(e) => { setSaved(null); setShow(e.target.checked); }} />
        <span>Show on the status page</span>
      </label>
      <label className={v.field}>
        <span className={v.label}>What the public reads</span>
        <textarea ref={box} className={v.input} rows={3} maxLength={PUBLIC_MAX} value={text} onChange={(e) => { setSaved(null); setText(e.target.value); }} />
        <span className={v.hint}>Only this text and when the incident began and ended go into the file. Nothing else about it does.</span>
      </label>
      {!ok && <p className={v.fieldError}>Write what the public reads before you show it.</p>}
      {save.isError && <p className={v.formError} role="alert">{save.error.message}</p>}
      {changed && !save.isPending && (
        <>
          <p className={v.hint} role="status">
            Somebody else changed this while you were editing. {now.show ? "It is on the status page" : "It is not on the status page"}
            {now.text ? `, and the public text is: “${now.text}”` : ", with no public text"}.
          </p>
          <div className={s.buttons}>
            <button type="button" className={v.secondary} onClick={() => settle(take)}>Use theirs</button>
            <button type="button" className={v.secondary} onClick={() => settle(() => setBase(now))}>Keep mine</button>
          </div>
        </>
      )}
      <div className={s.buttons}>
        <button type="submit" className={v.secondary} aria-disabled={!ok || save.isPending || undefined}>{save.isPending ? "Saving…" : "Save for the status page"}</button>
        {saved && saved.show === now.show && saved.text === now.text && <span className={v.keyHint} role="status">Saved.</span>}
      </div>
    </form>
  );
}
