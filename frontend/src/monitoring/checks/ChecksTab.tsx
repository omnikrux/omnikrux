// The Websites tab: each watched address with how it answers and when its certificate ends. Click
// one for its changes and the incident it holds. Read again every 15 seconds; a read that fails
// keeps the last list and says how old it is.

import { useState } from "react";
import { useCan } from "../../api/useCan";
import { failure } from "../../api/http";
import type { AlertsView } from "../shell/tabState";
import { staleWords, clockTime } from "../alerts/page/words";
import { useCheck, useChecks, useRemoveCheck, useRunCheck, type Check } from "./api";
import { CheckForm } from "./CheckForm";
import { NEEDS_ADMIN, NO_CHECKS, daysLeft, pillState, stateWords } from "./words";
import v from "../alerts/silences/Silences.module.css";
import s from "../incidents/Incidents.module.css";

export interface ChecksTabProps {
  view: AlertsView;
  write(patch: { check?: string | null; tab?: "incidents"; incident?: string | null }): void;
}

function Row({ c, now, open }: { c: Check; now: number; open(): void }) {
  const days = daysLeft(c.cert_ends_at, now);
  return (
    <li className={s.row} data-state={pillState(c)}>
      <button type="button" className={s.open} data-check={c.id} onClick={open}>{c.name}</button>
      <p className={s.meta} style={{ overflowWrap: "anywhere" }}>
        {c.url}
        {c.last_ms !== null && !c.paused && c.state !== "failing" && <>, answered in {c.last_ms} ms</>}
        {days !== null && c.state !== "cert_soon" && <>, certificate ends in {Math.max(0, days)} days</>}
        {c.last_at && <>, last checked {clockTime(c.last_at)}</>}
      </p>
      <div className={s.side}><span className={s.pill} data-state={pillState(c)}>{stateWords(c, now)}</span></div>
    </li>
  );
}

function Details({ id, back, write }: { id: string; back(): void; write: ChecksTabProps["write"] }) {
  const admin = useCan("monitoring", "admin");
  const operator = useCan("monitoring", "operator");
  const q = useCheck(id);
  const run = useRunCheck();
  const remove = useRemoveCheck();
  const [editing, setEditing] = useState(false);
  const [sure, setSure] = useState(false);
  const c = q.data;
  const now = Date.now();
  if (!c) {
    return (
      <section className={v.view} aria-label="Website">
        <div className={v.head} style={{ flexWrap: "wrap" }}><button type="button" className={v.small} onClick={back}>Back</button></div>
        {q.isError ? <p className={v.formError} role="alert">The website couldn't be read. {failure(q.error, "try again")}</p> : <p className={v.empty} role="status">Loading…</p>}
      </section>
    );
  }
  const problem = run.error?.message ?? remove.error?.message;
  return (
    <section className={v.view} aria-label="Website">
      <div className={v.head} style={{ flexWrap: "wrap" }}>
        <button type="button" className={v.small} onClick={back}>Back</button>
        <h2 className={v.headTitle}>{c.name}</h2>
        <span className={v.spacer} />
        {operator && !c.paused && <button type="button" className={v.secondary} aria-disabled={run.isPending || undefined} onClick={() => { if (!run.isPending) run.mutate(c.id); }}>{run.isPending ? "Checking…" : "Check now"}</button>}
        {admin && <button type="button" className={v.secondary} onClick={() => setEditing(true)}>Change</button>}
        {admin && !sure && <button type="button" className={v.secondary} onClick={() => setSure(true)}>Remove</button>}
        {admin && sure && (
          <>
            <span>Remove {c.name} and its history?</span>
            <button type="button" className={v.primary} onClick={() => remove.mutate(c.id, { onSuccess: back })}>Remove</button>
            <button type="button" className={v.secondary} onClick={() => setSure(false)}>Keep</button>
          </>
        )}
      </div>
      {problem && <p className={v.formError} role="alert">{problem}</p>}
      {editing && admin && <CheckForm check={c} done={() => setEditing(false)} />}
      <p className={s.facts}>
        <span className={s.pill} data-state={pillState(c)}>{stateWords(c, now)}</span>
        <span>{c.url}</span>
        <span>Every {c.every_minutes} min</span>
        {c.last_status !== null && <span>Answer code {c.last_status}</span>}
        {c.cert_ends_at && <span>Certificate ends {new Date(c.cert_ends_at).toLocaleDateString()}</span>}
        {c.incident_id && <a className={s.link} href="#incident" onClick={(e) => { e.preventDefault(); write({ tab: "incidents", incident: c.incident_id }); }}>Open incident</a>}
      </p>
      {c.last_error && c.state === "failing" && <p className={s.reason}>{c.last_error}</p>}
      <h3 className={s.group}>Changes</h3>
      {c.changes.length === 0
        ? <p className={v.empty}>Nothing has changed yet.</p>
        : <ul className={s.rows} aria-label="Changes">{c.changes.map((x) => <li key={x.id} className={s.row}><span>{x.text}</span><p className={s.meta}>{new Date(x.at).toLocaleString()}</p></li>)}</ul>}
    </section>
  );
}

export function ChecksTab({ view, write }: ChecksTabProps) {
  const admin = useCan("monitoring", "admin");
  const list = useChecks();
  const [adding, setAdding] = useState(false);
  if (view.check) return <Details id={view.check} back={() => write({ check: null })} write={write} />;

  const now = Date.now();
  const items = list.data ?? [];
  let body;
  if (list.isError && !list.data) {
    body = (
      <div className={v.note} role="alert">
        <p>The websites couldn't be read. {failure(list.error, "try again")}</p>
        <div><button type="button" className={v.small} onClick={() => void list.refetch()}>Try again</button></div>
      </div>
    );
  } else if (!list.data) {
    body = <p className={v.empty} role="status">Loading…</p>;
  } else if (items.length === 0) {
    body = <p className={v.empty}>{NO_CHECKS}</p>;
  } else {
    body = <ul className={s.rows} aria-label="Websites">{items.map((c) => <Row key={c.id} c={c} now={now} open={() => write({ check: c.id })} />)}</ul>;
  }
  return (
    <section className={v.view} aria-label="Websites">
      <div className={v.head} style={{ flexWrap: "wrap" }}>
        <h2 className={v.headTitle}>Websites</h2>
        <span className={v.spacer} />
        <button type="button" className={v.secondary} aria-disabled={admin && !adding ? undefined : true} title={admin ? undefined : NEEDS_ADMIN} onClick={() => { if (admin) setAdding(true); }}>Add website</button>
      </div>
      {list.isError && list.data && <p className={v.problem} role="status">{staleWords(list.dataUpdatedAt)}</p>}
      {admin && adding && <CheckForm done={() => setAdding(false)} />}
      {body}
    </section>
  );
}
