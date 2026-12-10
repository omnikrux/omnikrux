import { useEffect, useRef, useState } from "react";
import { failure } from "../api/http";
import { CopyButton } from "../features/inspector/CopyButton";
import { ago, daysLeft, providerOf, RELATION, useDetail, useResource, type Detail, type Resource } from "./api";
import ResourceCode from "./code/ResourceCode";
import { consoleUrl } from "./console";
import { AccessTab, ChangesTab, HealthTab, TabRow, type TabId } from "./DebugTabs";
import { Coded } from "./discovery/parts";
import GradeSection from "./grade/Inspector";
import styles from "./Infra.module.css";
import disc from "./discovery/Discovery.module.css";

const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "unknown");

// A cloud reader may send a time as it got it; show it like the other dates.
const ISO = /^\d{4}-\d\d-\d\d[T ]\d\d:\d\d/;
const value = (v: string) => (ISO.test(v) && !Number.isNaN(Date.parse(v)) ? new Date(v).toLocaleString() : v);

export function DetailBody({ d }: { d: Detail }) {
  return (
    <>
      {d.fields.length > 0 && <dl className={styles.dl}>{d.fields.map((f, i) => <div key={i}><dt>{f.label}</dt><dd>{value(f.value)}</dd></div>)}</dl>}
      {d.sections.map((s, i) => (
        <section key={i} className={styles.sect}>
          <h3>{s.title}</h3>
          <div className={styles.scrollX}>
            <table className={styles.table}>
              <thead><tr>{s.columns.map((c, j) => <th key={j} scope="col">{c}</th>)}</tr></thead>
              <tbody>{s.rows.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}>{c}</td>)}</tr>)}</tbody>
            </table>
          </div>
        </section>
      ))}
    </>
  );
}

/** The side panel of one resource: the local copy at once, then the live detail. Escape closes. */
export default function ResourcePanel({ id, now, onClose, onOpen, onCheckPath, onCanvas }: {
  id: string; now: Date; onClose(): void; onOpen(id: string): void; onCheckPath(r: Resource): void; onCanvas(r: Resource): void;
}) {
  const [tab, setTab] = useState<TabId>("overview");
  const root = useRef<HTMLElement>(null);
  const one = useResource(id);
  const live = useDetail(id, one.isSuccess);
  useEffect(() => { root.current?.focus(); }, []);
  const r = one.data?.resource;
  const cloud = r ? consoleUrl(r) : null;
  // The live read answered, or (when it could not even be asked) the cached detail.
  const detail = live.data ?? one.data?.detail ?? null;
  const rich = detail ? detail.rich : null;
  return (
    <aside ref={root} className={styles.panel} role="dialog" aria-label={r ? `Resource ${r.name}` : "Resource"} tabIndex={-1}
      onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <div className={`${styles.panelHead} ${styles.panelWrap}`}>
        <h2>{r?.name ?? "Resource"}</h2>
        {r && ["vm", "database", "lb"].includes(r.kind ?? "") && <button type="button" className={`${styles.btn} ${styles.btnSm}`} onClick={() => onCheckPath(r)}>Check a path</button>}
        {r?.kind === "network" && <button type="button" className={`${styles.btn} ${styles.btnSm}`} onClick={() => onCanvas(r)}>Canvas</button>}
        {r && <a className={`${styles.btn} ${styles.btnSm}`} href={`#/infra/map?focus=${encodeURIComponent(r.id)}`}>Show on map</a>}
        {cloud && <a className={`${styles.btn} ${styles.btnSm}`} href={cloud.url} target="_blank" rel="noopener noreferrer">{cloud.label}</a>}
        <button type="button" className={`${styles.btn} ${styles.btnGhost}`} onClick={onClose}>Close</button>
      </div>
      <TabRow tab={tab} onTab={setTab} />
      <div className={styles.panelBody} role="tabpanel" id={`infra-tp-${tab}`} aria-labelledby={`infra-tab-${tab}`}>
        {r && tab === "changes" && <ChangesTab id={id} now={now} />}
        {r && tab === "health" && <HealthTab id={id} now={now} />}
        {r && tab === "access" && <AccessTab id={id} now={now} onOpen={onOpen} />}
        {tab === "overview" && <>
        {one.isPending && <p className={styles.hint} role="status">Loading…</p>}
        {one.isError && <p className={styles.alert} data-tone="bad" role="alert">{failure(one.error)}</p>}
        {r && (
          <>
            {!r.current && <p className={styles.alert} data-tone="warn">{r.account} is not current, so this may be out of date.</p>}
            <dl className={styles.dl}>
              {r.expires && <div><dt>Expires</dt><dd><span className={styles.badge} data-tone={daysLeft(r.expires, now).tone}>{daysLeft(r.expires, now).text}</span> {new Date(r.expires).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" })}</dd></div>}
              <div><dt>Type</dt><dd>{r.type}{r.kind ? ` (${r.kind})` : ""}</dd></div>
              <div><dt>Cloud</dt><dd>{providerOf(r.provider).label}</dd></div>
              <div><dt>Account</dt><dd>{r.account}</dd></div>
              <div><dt>Scope</dt><dd>{r.scope}</dd></div>
              {r.region && <div><dt>Region</dt><dd>{r.region}</dd></div>}
              {r.state && <div><dt>State</dt><dd>{r.state}</dd></div>}
              {r.status && <div><dt>Code</dt><dd><Coded status={r.status} />{r.exception_reason && ` ${r.exception_reason}`}</dd></div>}
              <div><dt>Service</dt><dd>{r.service ? <>{r.service} <small className={styles.hint}>suggested from tags</small></> : "Not in a service"}</dd></div>
              <div><dt>Environment</dt><dd>{r.environment ? <>{r.environment} <small className={styles.hint}>suggested from tags</small></> : "None"}</dd></div>
              {r.ips.length > 0 && <div><dt>IP addresses</dt><dd className="mono">{r.ips.join(", ")}</dd></div>}
              <div><dt>Native id</dt><dd className={`mono ${styles.wrap}`}>{r.native_id} <CopyButton text={r.native_id} className={disc.copy} /></dd></div>
              <div><dt>Created</dt><dd>{r.created_at ? when(r.created_at) : "Not given by the cloud"}</dd></div>
              <div><dt>First seen</dt><dd>{when(r.first_seen)}</dd></div>
              <div><dt>Last seen</dt><dd>{when(r.last_seen)}</dd></div>
            </dl>
            <GradeSection id={id} onClose={onClose} />
            {r.ownership?.environment_id && <ResourceCode key={r.id} environmentId={r.ownership.environment_id} resourceId={r.id} />}
            {!!r.related?.length && (
              <section className={styles.sect}>
                <h3>Related</h3>
                <ul className={styles.plain}>
                  {r.related.map(x => (
                    <li key={`${x.relation}:${x.id}`} className={disc.rel}>
                      <span>{RELATION[x.relation]}</span>
                      <button type="button" className={`${styles.link} ${disc.inlineLink}`} onClick={() => onOpen(x.id)}>{x.name}</button>
                      <small className={styles.hint}>{x.type}</small>
                    </li>
                  ))}
                </ul>
              </section>
            )}
            <section className={styles.sect}>
              <h3>Tags</h3>
              {Object.keys(r.tags).length === 0 ? <p className={styles.hint}>No tags.</p>
                : <ul className={styles.tags}>{Object.entries(r.tags).map(([k, v]) => <li key={k}><b>{k}</b><span>{v}</span></li>)}</ul>}
            </section>
            {live.isFetching && <p className={styles.hint} role="status"><span className={styles.spin} aria-hidden="true" /> Reading the details from the cloud…</p>}
            {live.isError && <p className={styles.alert} data-tone="warn" role="alert">Could not read the details from the cloud. {failure(live.error)}</p>}
            {live.data?.error && (
              <p className={styles.alert} data-tone="warn" role="alert">
                Could not read the details from the cloud: {live.data.error.message}{" "}
                {detail && detail.fetched_at ? `Showing what was read ${ago(detail.fetched_at, now)}.` : "Nothing was read before."}
              </p>
            )}
            {detail && rich && <DetailBody d={r?.expires ? { ...detail, fields: detail.fields.filter(f => f.label !== "Expires") } : detail} />}
            {detail && rich && detail.fetched_at && !live.data?.error && !live.isFetching && <p className={styles.hint}>Updated {ago(detail.fetched_at, now)}</p>}
            {detail && rich === false && !live.isFetching && <p className={styles.hint}>OmniKrux shows the common fields and tags for this type.</p>}
          </>
        )}
        </>}
      </div>
    </aside>
  );
}
