// The Incidents view: open ones first (nobody has it, then taken), then the ones closed lately, with
// New incident for an Operator and the settings for an Admin. Read again every 15 seconds; a read that
// fails keeps the last list and says how old it is.

import { useEffect, useRef, useState } from "react";
import { useCan } from "../../api/useCan";
import { failure } from "../../api/http";
import type { IncidentDraft } from "../../route";
import type { AlertsView } from "../shell/tabState";
import { staleWords } from "../alerts/page/words";
import { listIncidents, useIncidentList, useOpenIncident, type Incident, type IncidentPage as Page, type Severity } from "./api";
import { IncidentPage } from "./IncidentPage";
import { IncidentSettings } from "./IncidentSettings";
import { StatusPageSettings } from "./StatusPageSettings";
import { NOBODY_TOLD_OTHERS, NO_INCIDENTS, SEVERITY_WORDS, stateWords, timeWords } from "./words";
import v from "../alerts/silences/Silences.module.css";
import s from "./Incidents.module.css";

export interface IncidentsTabProps {
  view: AlertsView;
  write(patch: { incident?: string | null; tab?: "websites"; check?: string | null }): void;
}

const byOpen = (x: Incident, y: Incident) => Number(x.state === "taken") - Number(y.state === "taken");

function Row({ i, now, open }: { i: Incident; now: number; open(): void }) {
  return (
    <li className={s.row} data-state={i.state}>
      <button type="button" className={s.open} data-incident={i.id} onClick={open}>{i.title}</button>
      <p className={s.meta}>
        {timeWords(i, now)}
        {i.project_name && <>, {i.project_name}</>}
        {i.closed_at === null && i.state !== "fixed" && <>, {SEVERITY_WORDS[i.severity]}</>}
      </p>
      <div className={s.side}><span className={s.pill} data-state={i.state}>{stateWords(i)}</span></div>
    </li>
  );
}

function NewIncident({ told, draft, done }: { told: boolean; draft: IncidentDraft; done(id: string | null): void }) {
  const open = useOpenIncident();
  const [title, setTitle] = useState(draft.title ?? "");
  const [severity, setSeverity] = useState<Severity>(draft.severity ?? "critical");
  const [link, setLink] = useState(draft.link ?? "");
  const [tell, setTell] = useState(true);
  const ok = title.trim().length > 0 && title.length <= 200;
  return (
    <form className={v.form} aria-label="New incident" onSubmit={(e) => {
      e.preventDefault();
      if (ok && !open.isPending) open.mutate({ title: title.trim(), severity, tell, ...(link.trim() && { link: link.trim() }) }, { onSuccess: (d) => done(d.id) });
    }}>
      <h3 className={v.formTitle}>New incident</h3>
      <label className={v.field}>
        <span className={v.label}>What is wrong</span>
        <input className={v.input} maxLength={200} value={title} autoFocus onChange={(e) => setTitle(e.target.value)} />
      </label>
      <label className={v.field}>
        <span className={v.label}>How bad</span>
        <select className={v.input} value={severity} onChange={(e) => setSeverity(e.target.value as Severity)}>
          {(["critical", "warning", "info"] as const).map((x) => <option key={x} value={x}>{SEVERITY_WORDS[x]}</option>)}
        </select>
      </label>
      {draft.link && (
        <label className={v.field}>
          <span className={v.label}>Where it happens (optional)</span>
          <input className={v.input} maxLength={500} value={link} onChange={(e) => setLink(e.target.value)} />
        </label>
      )}
      {told && (
        <label className={s.check}>
          <input type="checkbox" checked={tell} onChange={(e) => setTell(e.target.checked)} />
          <span>Tell the person on call</span>
        </label>
      )}
      {open.isError && <p className={v.formError} role="alert">{open.error.message}</p>}
      <div className={v.actions}>
        <button type="button" className={v.secondary} onClick={() => done(null)}>Cancel</button>
        <button type="submit" className={v.primary} aria-disabled={!ok || open.isPending || undefined}>{open.isPending ? "Opening…" : "Open incident"}</button>
      </div>
    </form>
  );
}

export function IncidentsTab({ view, write }: IncidentsTabProps) {
  const operator = useCan("monitoring", "operator");
  const admin = useCan("monitoring", "admin");
  const openList = useIncidentList("open");
  const closedList = useIncidentList("closed");
  const [creating, setCreating] = useState(false);
  const [statusOpen, setStatusOpen] = useState(false);
  const [draft, setDraft] = useState<{ n: number; fill: IncidentDraft }>({ n: 0, fill: {} });
  const [older, setOlder] = useState<{ items: Incident[]; next: string | null; base: string | undefined } | null>(null);
  const [olderError, setOlderError] = useState<string | null>(null);
  const newRef = useRef<HTMLButtonElement>(null);
  const headRef = useRef<HTMLHeadingElement>(null);
  const settingsRef = useRef<HTMLDetailsElement>(null);
  const was = useRef<string | undefined>(undefined);
  // Back from an incident: focus its row, or the heading when it is gone.
  useEffect(() => {
    const last = was.current;
    was.current = view.incident ?? undefined;
    if (view.incident || !last) return;
    const row = [...document.querySelectorAll<HTMLElement>("[data-incident]")].find((e) => e.dataset.incident === last);
    (row ?? headRef.current)?.focus();
  }, [view.incident]);
  const now = Date.now();
  // Asked from Today: keep what the address said, then drop it so Back or a reload never asks again.
  useEffect(() => {
    const fill = view.newIncident;
    if (!fill) return;
    setDraft((d) => ({ n: d.n + 1, fill }));
    setCreating(true);
    write({ incident: null });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [view.newIncident]);

  if (view.incident) {
    return <IncidentPage id={view.incident} back={() => write({ incident: null })} ruleHref={(r) => `#/monitoring/alerts/${encodeURIComponent(r)}`} openCheck={(c) => write({ tab: "websites", check: c })} />;
  }

  const first: Page | undefined = closedList.data;
  // A refresh shifts the first page, so older pages are dropped rather than left with a gap or repeats.
  const keep = older && older.base === first?.items[0]?.id ? older : null;
  const closed = [...(first?.items ?? []), ...(keep?.items ?? [])];
  const next = keep ? keep.next : first?.next ?? null;
  const showOlder = async () => {
    if (!next) return;
    setOlderError(null);
    try {
      const page = await listIncidents("closed", next);
      setOlder({ items: [...(keep?.items ?? []), ...page.items], next: page.next, base: first?.items[0]?.id });
    } catch (err) { setOlderError(failure(err, "try again")); }
  };
  const failed = (q: { isError: boolean; data?: unknown }) => q.isError && q.data === undefined;
  const stale = (openList.isError && openList.data !== undefined) || (closedList.isError && closedList.data !== undefined);
  const staleAt = Math.min(...[openList, closedList].filter((q) => q.isError && q.data !== undefined).map((q) => q.dataUpdatedAt));
  const toldState = openList.data?.told ?? closedList.data?.told;
  const told = toldState === "on";
  const nobodyTold = toldState === "off";
  const items = [...(openList.data?.items ?? [])].sort(byOpen);
  const open = (i: Incident) => () => write({ incident: i.id });

  let body;
  if (failed(openList)) {
    body = (
      <div className={v.note} role="alert">
        <p>The incidents couldn't be read. {failure(openList.error, "try again")}</p>
        <div><button type="button" className={v.small} onClick={() => { void openList.refetch(); void closedList.refetch(); }}>Try again</button></div>
      </div>
    );
  } else if (!openList.data) {
    body = <p className={v.empty} role="status">Loading…</p>;
  } else if (items.length === 0 && closed.length === 0 && !closedList.isError) {
    body = <p className={v.empty}>{NO_INCIDENTS}</p>;
  } else {
    body = (
      <>
        {items.length > 0 ? <ul className={s.rows} aria-label="Open incidents">{items.map((i) => <Row key={i.id} i={i} now={now} open={open(i)} />)}</ul> : <p className={v.empty}>No open incidents.</p>}
        {closed.length > 0 && (
          <>
            <h3 className={s.group}>Lately closed</h3>
            <ul className={s.rows} aria-label="Closed incidents">{closed.map((i) => <Row key={i.id} i={i} now={now} open={open(i)} />)}</ul>
          </>
        )}
        {failed(closedList) && <p className={v.problem} role="alert">The closed incidents couldn't be read. {failure(closedList.error, "try again")}</p>}
        {next && <div><button type="button" className={v.small} onClick={() => void showOlder()}>Show older</button></div>}
        {olderError && <p className={v.problem} role="alert">{olderError}</p>}
      </>
    );
  }

  return (
    <section className={v.view} aria-label="Incidents">
      <div className={v.head}>
        <h2 ref={headRef} tabIndex={-1} className={v.headTitle}>Incidents</h2>
        <span className={v.spacer} />
        {operator && <button ref={newRef} type="button" className={v.secondary} aria-disabled={creating || undefined} onClick={() => { if (!creating) setDraft((d) => ({ n: d.n + 1, fill: {} })); setCreating(true); }}>New incident</button>}
      </div>
      {stale && <p className={v.problem} role="status">{staleWords(staleAt)}</p>}
      {nobodyTold && <p className={v.problem} role="status">{admin
        ? <>Nobody is told yet. <button type="button" className={v.small} onClick={() => { if (settingsRef.current) settingsRef.current.open = true; settingsRef.current?.scrollIntoView?.({ block: "nearest" }); settingsRef.current?.querySelector<HTMLElement>("select, input")?.focus(); }}>Choose how</button></>
        : NOBODY_TOLD_OTHERS}</p>}
      {operator && creating && <NewIncident key={draft.n} told={told} draft={draft.fill} done={(id) => { setCreating(false); if (id) write({ incident: id }); else newRef.current?.focus(); }} />}
      {body}
      {admin && (
        <details ref={settingsRef} className={v.fold}>
          <summary className={v.foldTitle}>Settings</summary>
          <IncidentSettings />
        </details>
      )}
      {admin && (
        <details className={v.fold} onToggle={(e) => setStatusOpen(e.currentTarget.open)}>
          <summary className={v.foldTitle}>Status page</summary>
          {statusOpen && <StatusPageSettings />}
        </details>
      )}
    </section>
  );
}
