// The Websites and jobs tab: each watched address with how it answers and when its certificate ends,
// and each job with when it last called. Click
// one for its changes and the incident it holds. Read again every 15 seconds; a read that fails
// keeps the last list and says how old it is.

import { useState } from "react";
import { useCan } from "../../api/useCan";
import { failure } from "../../api/http";
import type { AlertsView } from "../shell/tabState";
import { staleWords, clockTime } from "../alerts/page/words";
import { useCheck, useChecks, useNewAddress, useRemoveCheck, useRunCheck, type Check, type CheckKind } from "./api";
import { CheckForm } from "./CheckForm";
import { JobAddress } from "./JobAddress";
import { ImportKuma } from "./ImportKuma";
import { UptimeView } from "./Uptime";
import { NEEDS_ADMIN, NO_CHECKS, daysLeft, everyWords, pillState, stateWords } from "./words";
import v from "../alerts/silences/Silences.module.css";
import s from "../incidents/Incidents.module.css";

export interface ChecksTabProps {
  view: AlertsView;
  write(patch: { check?: string | null; tab?: "incidents" | "contacts"; incident?: string | null }): void;
}

function Row({ c, now, open }: { c: Check; now: number; open(): void }) {
  const days = daysLeft(c.cert_ends_at, now);
  if (c.kind === "job") {
    return (
      <li className={s.row} data-state={pillState(c)}>
        <button type="button" className={s.open} data-check={c.id} onClick={open}>{c.name}</button>
        <p className={s.meta}>Job, runs {everyWords(c.every_minutes)}, {c.grace_minutes} min to spare{c.last_at && <>, last call {clockTime(c.last_at)}</>}</p>
        <div className={s.side}><span className={s.pill} data-state={pillState(c)}>{stateWords(c, now)}</span></div>
      </li>
    );
  }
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
  const behind = (useChecks().data ?? []).filter((x) => x.through_id === id).length;
  const run = useRunCheck();
  const remove = useRemoveCheck();
  const fresh = useNewAddress();
  const [address, setAddress] = useState<string | null>(null);
  const [renew, setRenew] = useState(false);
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
  const problem = run.error?.message ?? remove.error?.message ?? fresh.error?.message;
  const job = c.kind === "job";
  return (
    <section className={v.view} aria-label={job ? "Job" : "Website"}>
      <div className={v.head} style={{ flexWrap: "wrap" }}>
        <button type="button" className={v.small} onClick={back}>Back</button>
        <h2 className={v.headTitle}>{c.name}</h2>
        <span className={v.spacer} />
        {operator && !job && !c.paused && <button type="button" className={v.secondary} aria-disabled={run.isPending || undefined} onClick={() => { if (!run.isPending) run.mutate(c.id); }}>{run.isPending ? "Checking…" : "Check now"}</button>}
        {admin && <button type="button" className={v.secondary} onClick={() => setEditing(true)}>Change</button>}
        {admin && job && !renew && <button type="button" className={v.secondary} onClick={() => setRenew(true)}>New address</button>}
        {admin && job && renew && (
          <>
            <span>The old address stops working at once. Make a new one?</span>
            <button type="button" className={v.primary} onClick={() => fresh.mutate(c.id, { onSuccess: (made) => { setRenew(false); setAddress(made.ping_url); } })}>New address</button>
            <button type="button" className={v.secondary} onClick={() => setRenew(false)}>Keep the old one</button>
          </>
        )}
        {admin && !sure && <button type="button" className={v.secondary} onClick={() => setSure(true)}>Remove</button>}
        {admin && sure && (
          <>
            <span>Remove {c.name} and its history?{job && " Its address stops working."}{behind > 0 && ` ${behind === 1 ? "Another check is" : `${behind} other checks are`} reached through it and will stand alone.`}</span>
            <button type="button" className={v.primary} onClick={() => remove.mutate({ id: c.id, clear: behind > 0 }, { onSuccess: back })}>Remove</button>
            <button type="button" className={v.secondary} onClick={() => setSure(false)}>Keep</button>
          </>
        )}
      </div>
      {problem && <p className={v.formError} role="alert">{problem}</p>}
      {run.data && !run.isPending && <p role="status">Checked {run.data.last_at ? `at ${clockTime(run.data.last_at)}` : "just now"}: {stateWords(run.data, now)}{run.data.last_error ? `. ${run.data.last_error}` : ""}.</p>}
      {address && <JobAddress name={c.name} address={address} close={() => setAddress(null)} />}
      {editing && admin && <CheckForm check={c} done={() => setEditing(false)} />}
      <p className={s.facts}>
        <span className={s.pill} data-state={pillState(c)}>{stateWords(c, now)}</span>
        {job ? <span>Runs {everyWords(c.every_minutes)}, {c.grace_minutes} min to spare</span> : <span>{c.url}</span>}
        {!job && <span>Every {c.every_minutes} min</span>}
        {c.through_name && <span>Reached through {c.through_name}</span>}
        {c.last_status !== null && <span>Answer code {c.last_status}</span>}
        {c.cert_ends_at && <span>Certificate ends {new Date(c.cert_ends_at).toLocaleDateString()}</span>}
        {c.instructions_url && <a className={s.link} href={c.instructions_url} target="_blank" rel="noreferrer">Instructions</a>}
        {c.incident_id && <a className={s.link} href="#incident" onClick={(e) => { e.preventDefault(); write({ tab: "incidents", incident: c.incident_id }); }}>Open incident</a>}
      </p>
      {c.cert_calendar && <p className={s.reason}>{c.cert_calendar === "in" ? "The certificate's end date is in Calendar." : "The certificate's end date is not in Calendar yet. It is sent when Calendar can take it."}</p>}
      {c.last_error && (c.state === "failing" || (c.state === "new" && c.last_at)) && <p className={s.reason}>{c.last_error}</p>}
      {job && c.state === "new" && <p className={v.empty}>Waiting for the first call. It is not judged before.</p>}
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
  const [adding, setAdding] = useState<"choose" | CheckKind | null>(null);
  const [shown, setShown] = useState<"list" | "uptime" | "kuma">("list");
  const [told, setTold] = useState<{ name: string; address: string } | null>(null);
  if (view.check) return <Details id={view.check} back={() => write({ check: null })} write={write} />;

  if (shown === "uptime") return <UptimeView back={() => setShown("list")} addContact={() => write({ tab: "contacts" })} />;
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
    body = <ul className={s.rows} aria-label="Websites and jobs">{items.map((c) => <Row key={c.id} c={c} now={now} open={() => write({ check: c.id })} />)}</ul>;
  }
  return (
    <section className={v.view} aria-label="Websites and jobs">
      <div className={v.head} style={{ flexWrap: "wrap" }}>
        <h2 className={v.headTitle}>Websites and jobs</h2>
        <span className={v.spacer} />
        <button type="button" className={v.secondary} onClick={() => setShown("uptime")}>Uptime</button>
        {admin && <button type="button" className={v.secondary} onClick={() => setShown(shown === "kuma" ? "list" : "kuma")}>Import from Uptime Kuma</button>}
        <button type="button" className={v.secondary} aria-disabled={admin && !adding ? undefined : true} title={admin ? undefined : NEEDS_ADMIN} onClick={() => { if (admin) setAdding("choose"); }}>Add</button>
      </div>
      {list.isError && list.data && <p className={v.problem} role="status">{staleWords(list.dataUpdatedAt)}</p>}
      {admin && shown === "kuma" && <ImportKuma done={() => setShown("list")} />}
      {told && <JobAddress name={told.name} address={told.address} close={() => setTold(null)} />}
      {admin && adding === "choose" && (
        <div className={v.note} role="group" aria-label="What to watch">
          <p>What do you want to watch?</p>
          <div className={v.actions}>
            <button type="button" className={v.secondary} onClick={() => setAdding("web")}>Watch a website</button>
            <button type="button" className={v.secondary} onClick={() => setAdding("job")}>Watch a job</button>
            <button type="button" className={v.secondary} onClick={() => setAdding(null)}>Cancel</button>
          </div>
        </div>
      )}
      {admin && (adding === "web" || adding === "job") && <CheckForm kind={adding} done={(address, name) => { setAdding(null); if (address) setTold({ name: name ?? "the job", address }); }} />}
      {body}
    </section>
  );
}
