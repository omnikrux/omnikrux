import { useEffect, useMemo, useRef, useState, type KeyboardEvent } from "react";
import { failure } from "../api/http";
import { ago, useAccess, useChanges, useHealth, type Grant, type Live } from "./api";
import styles from "./Infra.module.css";

export const TABS = [["overview", "Overview"], ["changes", "What changed"], ["health", "Health"], ["access", "Access"]] as const;
export type TabId = (typeof TABS)[number][0];

/** ARIA tabs: arrows, Home and End move between them. The panel is rendered by the caller. */
export function TabRow<T extends string = TabId>({ tab, onTab, tabs }: { tab: T; onTab(t: NoInfer<T>): void; tabs?: readonly (readonly [T, string])[] }) {
  const list = tabs ?? (TABS as unknown as readonly (readonly [T, string])[]);
  const refs = useRef<(HTMLButtonElement | null)[]>([]);
  const onKey = (e: KeyboardEvent) => {
    const i = list.findIndex(t => t[0] === tab);
    const to = e.key === "ArrowRight" ? (i + 1) % list.length : e.key === "ArrowLeft" ? (i + list.length - 1) % list.length : e.key === "Home" ? 0 : e.key === "End" ? list.length - 1 : -1;
    if (to < 0) return;
    e.preventDefault();
    onTab(list[to][0]);
    refs.current[to]?.focus();
  };
  return (
    <div role="tablist" aria-label="Resource" className={styles.tabs} onKeyDown={onKey}>
      {list.map(([id, label], i) => (
        <button key={id} ref={el => { refs.current[i] = el; }} type="button" role="tab" id={`infra-tab-${id}`} aria-selected={tab === id} aria-controls={`infra-tp-${id}`}
          tabIndex={tab === id ? 0 : -1} className={styles.tab} onClick={() => onTab(id)}>{label}</button>
      ))}
    </div>
  );
}

/** For a drawer or dialog: closing it puts the focus back where it was opened from. */
export function useReturnFocus() {
  const [back] = useState(() => document.activeElement as HTMLElement | null);
  useEffect(() => () => { setTimeout(() => { if (document.activeElement === document.body && back?.isConnected) back.focus(); }, 0); }, [back]);
}

const Retry = ({ onRetry }: { onRetry?(): void }) => (onRetry ? <button type="button" className={styles.btn} onClick={onRetry}>Try again</button> : null);

/** The note, the error and the age of a live read. An error with a kept answer shows both, the kept one with its age. */
export function Meta({ d, now, onRetry }: { d: Live; now: Date; onRetry?(): void }) {
  return (
    <>
      {d.note && <p className={styles.hint}>{d.note}</p>}
      {d.error && <p className={styles.alert} data-tone="warn" role="alert"><span>{d.error.message}</span><Retry onRetry={onRetry} /></p>}
      {d.fetched_at && <p className={styles.hint}>Updated {ago(d.fetched_at, now)}</p>}
    </>
  );
}

const Loading = ({ what }: { what: string }) => <p className={styles.hint} role="status"><span className={styles.spin} aria-hidden="true" /> {what}</p>;
const Failed = ({ err, onRetry }: { err: unknown; onRetry(): void }) => <p className={styles.alert} data-tone="bad" role="alert"><span>{failure(err)}</span><Retry onRetry={onRetry} /></p>;

export function OpenLink({ id, label, onOpen }: { id: string | null; label: string; onOpen(id: string): void }) {
  return id ? <button type="button" className={`${styles.link} ${styles.inline}`} aria-label={`Open ${label}`} onClick={() => onOpen(id)}>Open</button> : null;
}

export function ChangesTab({ id, now }: { id: string; now: Date }) {
  const q = useChanges(id, true);
  const [raw, setRaw] = useState<unknown>(undefined);
  const pages = q.data?.pages ?? [];
  const rows = useMemo(() => [
    ...pages.flatMap(p => p.events.map(e => ({ at: e.at, e, seen: null as string | null }))),
    // The seen entries come with the first page only.
    ...(pages[0]?.seen ?? []).map(s => ({ at: s.at, e: null, seen: s.text })),
  ].sort((a, b) => (a.at < b.at ? 1 : a.at > b.at ? -1 : 0)), [pages]);
  const first = pages[0], last = pages[pages.length - 1];
  return (
    <>
      {q.isPending && <Loading what="Reading the change history from the cloud…" />}
      {q.isError && <Failed err={q.error} onRetry={() => void q.refetch()} />}
      {last && <Meta d={last} now={now} onRetry={() => void q.refetch()} />}
      {first && rows.length === 0 && !last?.error && <p className={styles.hint}>{first.window ? `No changes recorded in the last ${first.window}` : "No changes recorded"}</p>}
      <ul className={styles.plain}>
        {rows.map((r, i) => (
          <li key={i} className={styles.chg}>
            <time dateTime={r.at} title={new Date(r.at).toLocaleString()}>{ago(r.at, now)}</time>
            {r.e ? (
              <span>
                <b>{r.e.who ?? "Unknown actor"}</b> {r.e.action}
                {r.e.failed && <span className={styles.badge} data-tone="bad">Failed</span>}
                <small>{r.e.source_ip ? `from ${r.e.source_ip}` : "no source address"}{" "}
                  <button type="button" className={`${styles.link} ${styles.inline}`} aria-label={`Raw event: ${r.e.action}`} onClick={() => setRaw(r.e!.raw)}>Raw event</button>
                </small>
              </span>
            ) : <span><small className={styles.seen}>Seen by OmniKrux</small>{r.seen}</span>}
          </li>
        ))}
      </ul>
      {q.hasNextPage && <button type="button" className={styles.btn} disabled={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>{q.isFetchingNextPage ? "Loading…" : "Load more"}</button>}
      {raw !== undefined && <RawPanel raw={raw} onClose={() => setRaw(undefined)} />}
    </>
  );
}

function RawPanel({ raw, onClose }: { raw: unknown; onClose(): void }) {
  const root = useRef<HTMLElement>(null);
  useEffect(() => { root.current?.focus(); }, []);
  return (
    <aside ref={root} className={`${styles.panel} ${styles.raw}`} role="dialog" aria-label="Raw event" tabIndex={-1} onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <div className={styles.panelHead}><h2>Raw event</h2><button type="button" className={`${styles.btn} ${styles.btnGhost}`} onClick={onClose}>Close</button></div>
      <div className={styles.panelBody}><pre className={styles.pre}>{JSON.stringify(raw, null, 2)}</pre></div>
    </aside>
  );
}

const CHECK: Record<string, string> = { ok: "OK", bad: "Problem", wait: "Waiting", unknown: "Unknown" };

export function HealthTab({ id, now }: { id: string; now: Date }) {
  const q = useHealth(id, true);
  const d = q.data;
  return (
    <>
      {q.isPending && <Loading what="Reading the health from the cloud…" />}
      {q.isError && <Failed err={q.error} onRetry={() => void q.refetch()} />}
      {d && (
        <>
          <Meta d={d} now={now} onRetry={() => void q.refetch()} />
          {d.state && <p>State <span className={styles.badge} data-tone="info">{d.state}</span></p>}
          <ul className={styles.plain}>
            {d.checks.map((c, i) => (
              <li key={i} className={styles.check}>
                <span className={styles.badge} data-tone={c.status === "ok" ? "ok" : c.status === "bad" ? "bad" : c.status === "wait" ? "warn" : "info"}>{CHECK[c.status] ?? c.status}</span>
                <span><b>{c.name}</b> <small className={styles.hint}>{c.text}</small></span>
              </li>
            ))}
          </ul>
          {!d.error && !d.note && d.checks.length === 0 && !d.state && <p className={styles.hint}>The cloud gave no status checks for this resource.</p>}
          <p className={styles.hint}>These are the status checks the cloud itself reports. No metrics or graphs are shown here.</p>
        </>
      )}
    </>
  );
}

const TONE: Record<string, string> = { allow: "Allows", deny: "Denies", unsure: "Not sure", info: "Note" };
const SHOWN = 50;

function Grants({ grants, onOpen }: { grants: Grant[]; onOpen(id: string): void }) {
  return (
    <ul className={styles.plain}>
      {grants.map((g, i) => (
        <li key={i} className={styles.check}>
          <span className={styles.badge} data-tone={g.deny ? "bad" : g.unsure ? "warn" : "ok"}>{g.deny ? "Deny" : g.unsure ? "Not sure" : "Allow"}</span>
          <span>
            <b>{g.who}</b> {g.can}, via {g.via} <OpenLink id={g.resource_id} label={g.who} onOpen={onOpen} />
            {g.unsure && <small className={styles.hint}>Not sure: {g.unsure}</small>}
          </span>
        </li>
      ))}
    </ul>
  );
}

export function AccessTab({ id, now, onOpen }: { id: string; now: Date; onOpen(id: string): void }) {
  const q = useAccess(id, true);
  const [all, setAll] = useState(false);
  const { reach, act } = q.data ?? {};
  return (
    <>
      {q.isPending && <Loading what="Reading who has access from the cloud…" />}
      {q.isError && <Failed err={q.error} onRetry={() => void q.refetch()} />}
      {reach && (
        <section className={styles.sect} aria-labelledby="infra-reach">
          <h3 id="infra-reach">Who can reach it</h3>
          <Meta d={reach} now={now} onRetry={() => void q.refetch()} />
          <ul className={styles.plain}>
            {reach.lines.map((l, i) => (
              <li key={i} className={styles.check}>
                <span className={styles.badge} data-tone={l.tone === "allow" ? "ok" : l.tone === "deny" ? "bad" : l.tone === "unsure" ? "warn" : "info"}>{TONE[l.tone]}</span>
                <span>{l.text} <OpenLink id={l.resource_id} label={l.text} onOpen={onOpen} /></span>
              </li>
            ))}
          </ul>
        </section>
      )}
      {act && (
        <section className={styles.sect} aria-labelledby="infra-act">
          <h3 id="infra-act">Can act on it</h3>
          <Meta d={act} now={now} onRetry={() => void q.refetch()} />
          {act.notes.map((n, i) => <p key={i} className={styles.hint}>{n}</p>)}
          <Grants grants={all ? act.grants : act.grants.slice(0, SHOWN)} onOpen={onOpen} />
          {act.grants.length > SHOWN && !all && <button type="button" className={styles.btn} onClick={() => setAll(true)}>Show all {act.total.toLocaleString()}</button>}
          {!act.error && !act.note && act.grants.length === 0 && <p className={styles.hint}>OmniKrux found nobody with access to this resource in what it reads.</p>}
        </section>
      )}
    </>
  );
}
