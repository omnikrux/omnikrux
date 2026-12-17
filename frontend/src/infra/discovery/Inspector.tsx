import { useEffect, useRef, useState, type ReactNode } from "react";
import { Across } from "../../design/Across";
import { useQueryClient } from "@tanstack/react-query";
import { failure } from "../../api/http";
import { useCan } from "../../api/useCan";
import { CopyButton } from "../../features/inspector/CopyButton";
import { ago, daysLeft, providerOf, RELATION, useDetail, type Detail, type Resource } from "../api";
import ResourceCode from "../code/ResourceCode";
import { consoleUrl } from "../console";
import { mapHash } from "./Discovery";
import { AccessTab, ChangesTab, HealthTab, TabRow } from "../DebugTabs";
import GradeSection from "../grade/Inspector";
import { useColumns, useInspected, type Row } from "./api";
import { useAdopt, useWritable } from "./codify";
import EditAsPlan from "./EditAsPlan";
import { Coded, Failed, Looks, Ownership, regionLabel, Skeleton } from "./parts";
import Properties from "./Properties";
import { useSplit } from "./split";
import { cellText, valueOf } from "./cells";
import base from "../Infra.module.css";
import styles from "./Discovery.module.css";

const TABS = [["details", "Details"], ["changes", "Changes"], ["health", "Health"], ["network", "Networking and security"], ["tags", "Tags"], ["related", "Related"], ["ownership", "Ownership"]] as const;
type Tab = (typeof TABS)[number][0];
const when = (iso: string | null) => (iso ? new Date(iso).toLocaleString() : "Not given by the cloud");

// Columns the header, the Tags tab or the lines below already show.
const ABOVE = ["name", "native_id", "region", "account", "tags", "created", "state"];

// A cloud reader may send a time as it got it; show it like the other dates.
const ISO = /^\d{4}-\d\d-\d\d[T ]\d\d:\d\d/;
const value = (v: string) => (ISO.test(v) && !Number.isNaN(Date.parse(v)) ? new Date(v).toLocaleString() : v);

function DetailBody({ d }: { d: Detail }) {
  return (
    <>
      {d.fields.length > 0 && <dl className={base.dl}>{d.fields.map((f, i) => <div key={i}><dt>{f.label}</dt><dd>{value(f.value)}</dd></div>)}</dl>}
      {d.sections.map((s, i) => (
        <section key={i} className={base.sect}>
          <h3>{s.title}</h3>
          <div className={base.scrollX}>
            <table className={base.table}>
              <thead><tr>{s.columns.map((c, j) => <th key={j} scope="col">{c}</th>)}</tr></thead>
              <tbody>{s.rows.map((r, j) => <tr key={j}>{r.map((c, k) => <td key={k}>{c}</td>)}</tr>)}</tbody>
            </table>
          </div>
        </section>
      ))}
    </>
  );
}

/** One resource into an accepted state of its account; that state's code is then written again. */
function Adopt({ id, name, account, onDone }: { id: string; name: string; account: string; onDone(): void }) {
  const states = useWritable(useSplit().data?.states ?? []).filter(s => s.account_id === account);
  const [state, setState] = useState("");
  const job = useAdopt(id, name);
  if (!states.length) return null;
  return (
    <div className={styles.badges}>
      <select className={styles.select} aria-label="State to adopt it into" value={state} onChange={e => setState(e.target.value)}>
        <option value="">Adopt into a state…</option>
        {states.map(s => <option key={s.id} value={s.id}>{s.name}</option>)}
      </select>
      <button type="button" className={`${base.btn} ${base.btnSm}`} disabled={!state || job.isPending} onClick={() => job.mutate(states.find(s => s.id === state)!, { onSuccess: onDone })}>Adopt</button>
      {job.isError && <p className={base.alert} data-tone="bad" role="alert"><span>{failure(job.error)} {name} is not in code yet.</span></p>}
    </div>
  );
}

/** The one resource panel: docked beside a table or the map, or (`overlay`) on top of the other views. `row` is the table row it was opened from, if any. */
export default function Inspector({ id, now, row, tileLooks, extra, onOpen, onClose, onCheckPath, onCanvas, overlay }: {
  id: string; now: Date; row?: Row; tileLooks?: Row["looks"]; extra?: ReactNode; overlay?: boolean; onOpen(id: string): void; onClose(): void; onCheckPath(r: Resource): void; onCanvas(r: Resource): void;
}) {
  const [tab, setTab] = useState<Tab>("details");
  const viewer = useCan("infra", "viewer");
  const operator = useCan("infra", "operator");
  const root = useRef<HTMLElement>(null);
  const q = useInspected(id);
  useEffect(() => { root.current?.focus(); }, []);
  const r = q.data?.resource;
  // Opening is what reads the live detail; the table cells that wait for it are then read again.
  const live = useDetail(id, q.isSuccess);
  const client = useQueryClient();
  const type = r?.type;
  useEffect(() => {
    if (!live.dataUpdatedAt || !type) return;
    void client.invalidateQueries({ queryKey: ["infra", "type", type] });
    void client.invalidateQueries({ queryKey: ["infra", "resource", id] });
    void client.invalidateQueries({ queryKey: ["infra", "access", id] }); // a bucket's answer waits for the read
  }, [live.dataUpdatedAt, type, id, client]);
  const columns = useColumns(r?.type).data?.columns ?? [];
  // The live read answered, or (when the cloud could not be asked) what was read before.
  const detail = live.data?.rich && (!live.data.error || live.data.fetched_at) ? live.data : q.data?.detail?.rich ? q.data.detail : null;
  // Said once: the header has the name and state, the expiry has its own line, and a related resource goes by its name.
  const attached = r?.related?.filter(x => x.type === "ec2:instance") ?? [];
  const fields = (detail?.fields ?? []).filter(f => f.label !== "Name" && f.label !== "State" && !(r?.expires && f.label === "Expires")).map(f => ({
    label: f.label === "Type" && r?.type === "ec2:volume" ? "Volume type" : f.label,
    value: f.label === "Attached to" && attached.length === 1 ? attached[0].name : f.value,
  }));
  const below = new Set(fields.map(f => f.label));
  // The row's values add what the server works out when asked, such as an age.
  const cells = { ...r?.cells, ...row?.cells };
  const own = r?.ownership ?? row?.ownership;
  const looks = r?.looks ?? row?.looks ?? tileLooks ?? [];
  const related = r?.related ?? [];
  // The parent is known from the ownership even when no related list came.
  const parent = own?.parent_id && !related.some(x => x.id === own.parent_id) ? own.parent_id : null;
  const cloud = r ? consoleUrl(r) : null;
  const link = (to: string, text: ReactNode) => <button type="button" className={`${base.link} ${styles.inlineLink}`} onClick={() => onOpen(to)}>{text}</button>;

  return (
    <aside ref={root} className={overlay ? `${styles.insp} ${base.panel}` : styles.insp} role={overlay ? "dialog" : undefined} aria-label={r ? `Resource ${r.name}` : "Resource"} tabIndex={-1}
      onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <div className={styles.inspTop}>
        <div className={styles.inspTitle}>
          <h2>{r?.name ?? row?.name ?? "Resource"}</h2>
          <button type="button" className={`${base.btn} ${base.btnGhost} ${base.btnSm}`} onClick={onClose}>Close</button>
        </div>
        {r && (
          <>
            <div className={styles.ids}><span className="mono">{r.native_id}</span><CopyButton text={r.native_id} className={styles.copy} /></div>
            <p className={base.hint}>{[r.type, r.type === "s3:bucket" && !r.region ? "" : regionLabel(r.region), r.account, r.state].filter(Boolean).join(", ")}</p>
            {!r.current && <p className={base.alert} data-tone="warn">{r.account} is not current, so this may be out of date.</p>}
            <div className={styles.badges}>
              {own && <Ownership own={own.status} code={r.status} />}
              {!own && r.status && <Coded status={r.status} />}
              {operator && r.writable && <EditAsPlan key={r.id} resource={r} />}
              {viewer && r.status === "needs_you" && <a className={`${base.btn} ${base.btnSm}`} href="#/infra/code" onClick={onClose}>Answer its question</a>}
              <Looks looks={looks} />
              {["vm", "database", "lb"].includes(r.kind ?? "") && <button type="button" className={`${base.btn} ${base.btnSm}`} onClick={() => onCheckPath(r)}>Check a path</button>}
              {r.kind === "network" && <button type="button" className={`${base.btn} ${base.btnSm}`} onClick={() => onCanvas(r)}>Canvas</button>}
              <a className={`${base.btn} ${base.btnSm}`} href={mapHash(undefined, r.id)}>Show on map</a>
              {cloud && <a className={`${base.btn} ${base.btnSm}`} href={cloud.url} target="_blank" rel="noopener noreferrer">{cloud.label}</a>}
            </div>
          </>
        )}
        {operator && r?.status === "not_yet" && own?.status === "codable" && <Adopt id={r.id} name={r.name} account={r.account_id} onDone={onClose} />}
        {r?.exception_reason && <p className={base.alert}><span><b>Exception.</b> {r.exception_reason}</span></p>}
        {extra}
      </div>
      <TabRow tabs={TABS} tab={tab} onTab={setTab} />
      <div className={styles.inspBody} role="tabpanel" id={`infra-tp-${tab}`} aria-labelledby={`infra-tab-${tab}`}>
        {q.isPending && <Skeleton what="the resource" />}
        {q.isError && <Failed error={q.error} kept={!!r} retry={() => void q.refetch()} />}
        {r && tab === "details" && (
          <>
            <dl className={base.dl}>
              {r.expires && <div><dt>Expires</dt><dd><span className={base.badge} data-tone={daysLeft(r.expires, now).tone}>{daysLeft(r.expires, now).text}</span> {new Date(r.expires).toLocaleDateString()}</dd></div>}
              {columns.map(c => ({ ...c, label: c.label === "Type" && r.type === "ec2:volume" ? "Volume type" : c.label })).filter(c => !ABOVE.includes(c.key) && !below.has(c.label) && cellText(cells[c.key]) !== "").map(c => <div key={c.key}><dt>{c.label}</dt><dd>{cellText(valueOf(r.type, c.key, cells[c.key]))}</dd></div>)}
              <div><dt>Cloud</dt><dd>{providerOf(r.provider).label}</dd></div>
              <div><dt>Scope</dt><dd>{r.scope}</dd></div>
              <div><dt>Service</dt><dd>{r.service ?? "Not in a service"}</dd></div>
              <div><dt>Environment</dt><dd>{r.environment ?? "None"}</dd></div>
              {r.ips.length > 0 && <div><dt>IP addresses</dt><dd className="mono">{r.ips.join(", ")}</dd></div>}
              <div><dt>Created</dt><dd>{when(r.created_at)}</dd></div>
              <div><dt>First seen</dt><dd>{when(r.first_seen)}</dd></div>
              <div><dt>Last seen</dt><dd>{when(r.last_seen)}</dd></div>
            </dl>
            <Across from="infra" object={{ kind: "cloud_resource", account: r.account_id, resource: r.native_id }} />
            <GradeSection id={id} cloudMade={own?.status === "cloud_made"} onClose={onClose} />
            <ResourceCode key={r.id} environmentId={own?.environment_id} resourceId={r.id} />
            {live.isFetching && <p className={base.hint} role="status"><span className={base.spin} aria-hidden="true" /> Reading the details from the cloud…</p>}
            {live.isError && <p className={base.alert} data-tone="warn" role="alert">Could not read the details from the cloud. {failure(live.error)}</p>}
            {live.data?.error && <p className={base.alert} data-tone="warn" role="alert">Could not read the details from the cloud: {live.data.error.message}{detail?.fetched_at ? ` Showing what was read ${ago(detail.fetched_at, now)}.` : ""}</p>}
            {live.data?.rich === false && !live.isFetching && <p className={base.hint}>OmniKrux shows the common fields and tags for this type.</p>}
            {detail && (
              <section className={base.sect}>
                <h3>Read from the cloud{detail.fetched_at ? ` ${ago(detail.fetched_at, now)}` : ""}</h3>
                <DetailBody d={{ ...detail, fields }} />
              </section>
            )}
            <section className={base.sect}>
              <h3>All properties</h3>
              {q.data?.properties == null ? <p className={base.hint}>Not read yet. The next scan fills this in.</p> : (
                <>
                  <p className={base.hint}>Read {ago(q.data.properties_read_at ?? null, now)}. Secret values are removed before they are stored.</p>
                  <Properties document={q.data.properties} />
                </>
              )}
            </section>
          </>
        )}
        {r && tab === "health" && <HealthTab id={id} now={now} />}
        {r && tab === "network" && <AccessTab id={id} now={now} onOpen={onOpen} />}
        {r && tab === "tags" && (Object.keys(r.tags).length === 0 ? <p className={base.hint}>No tags.</p>
          : <ul className={base.tags}>{Object.entries(r.tags).map(([k, v]) => <li key={k}><b>{k}</b><span>{v}</span></li>)}</ul>)}
        {r && tab === "changes" && <ChangesTab id={id} now={now} />}
        {r && tab === "related" && (
          <>
            {!parent && related.length === 0 && <p className={base.hint}>OmniKrux found nothing linked to this resource.</p>}
            <ul className={base.plain}>
              {parent && <li className={styles.rel}><span>Parent</span>{link(parent, parent)}</li>}
              {related.map(x => <li key={`${x.relation}:${x.id}`} className={styles.rel}><span>{RELATION[x.relation]}</span>{link(x.id, x.name)}<small className={base.hint}>{x.type}</small></li>)}
            </ul>
          </>
        )}
        {r && tab === "ownership" && (!own ? <p className={base.hint}>Not decided yet. The next scan decides it.</p> : (
          <>
            <p><Ownership own={own.status} code={r.status} /></p>
            {own.reason && <p>{own.reason}</p>}
            {own.parent_id && <p>Part of {link(own.parent_id, related.find(x => x.id === own.parent_id)?.name ?? own.parent_id)}</p>}
            {own.environment_id && <p><a href={`#/infra/build/${encodeURIComponent(own.environment_id)}`}>Open its environment</a></p>}
          </>
        ))}
      </div>
    </aside>
  );
}
