import { useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { useInstalled } from "../../features/shell/installedApps";
import { failure } from "../../api/http";
import { Coverage, type Gap, type GapKind } from "../../design/Coverage";
import { SEVERITIES } from "../model";
import { Empty, Head, Sev } from "../parts";
import { KEY } from "../api";
import s from "../Secops.module.css";
import i from "../images/Images.module.css";
import d from "./Detections.module.css";
import { AuditSetup, InstallFalco, Pill, when } from "./Dialogs";
import { useDetection, useDetections, useRules, useSetRule, useSetState, useSources, type DetSource, type Detection, type DetState, type Filters, type Rule, type SourceRow } from "./api";

type View = "detections" | "rules" | "sources";
const VIEWS: [View, string][] = [["detections", "Found"], ["rules", "Rules"], ["sources", "Sources"]];
export const SOURCE_NAME: Record<DetSource, string> = { omnikrux: "OmniKrux audit log", cloud: "Cloud audit logs", events: "Kubernetes Events", falco: "Falco alerts", k8saudit: "Kubernetes API audit log" };
const SRC = Object.keys(SOURCE_NAME);
const STATE_NAME: Record<DetState, string> = { new: "New", looked: "Looked at", dismissed: "Dismissed" };
const RANGES: [string, string, number][] = [["1h", "Last hour", 1], ["24h", "24 hours", 24], ["7d", "7 days", 168], ["30d", "30 days", 720]];
const NO_FILTER: Filters = { source: "", rule: "", state: "open", severity: "", hours: 168 };

const where = (p: Detection["place"]) => [p.account, p.cluster && `cluster ${p.cluster}`, p.namespace && `namespace ${p.namespace}`].filter(Boolean).join(", ") || "OmniKrux";

/** The Detections page: what the built-in rules found, the rules themselves, and where the events come from. */
export function DetectionsScreen({ operator, admin }: { operator: boolean; admin: boolean }) {
  const [view, setView] = useState<View>("detections");
  const qc = useQueryClient();
  const src = useSources();
  const refresh = () => void qc.invalidateQueries({ queryKey: KEY });
  const sub = { detections: "What the built-in rules found in your audit logs, cloud logs, Kubernetes Events and Falco alerts.", rules: "The rules OmniKrux applies to those sources. Turn each on or off.", sources: "Where detections come from, and what is left to connect." }[view];
  return (
    <div className={d.root}>
      <div className={d.acts} style={{ justifyContent: "space-between", marginBottom: 12 }}>
        <div className={s.seg} role="group" aria-label="Detections view">{VIEWS.map(([v, l]) => <button key={v} aria-pressed={view === v} onClick={() => setView(v)}>{l}</button>)}</div>
        <button className="okx-btn okx-btn--sm" onClick={refresh}>Refresh</button>
      </div>
      <Head title={{ detections: "What was found", rules: "Rules", sources: "Sources" }[view]}>{sub}</Head>
      <StatusBar rows={src.data} view={view} onView={setView} />
      {view === "detections" && <List operator={operator} rows={src.data} onView={setView} />}
      {view === "rules" && <Rules admin={admin} />}
      {view === "sources" && <Sources rows={src.data} error={src.error} admin={admin} />}
    </div>
  );
}

/** What the rules could read: a source that is not set up or installed is not one of them. */
function sourceCoverage(rows: SourceRow[]) {
  // "not_read" without an error is a log left unread on purpose (a managed cluster's paid audit log).
  const used = rows.filter(r => r.state !== "not_installed" && r.state !== "not_set_up" && (r.state !== "not_read" || r.error));
  const gaps: Gap[] = used.flatMap((r): Gap[] => {
    const kind: GapKind | null = r.error ? "failed" : !r.last_read_at || r.state === "waiting" ? "never" : null;
    return kind ? [{ name: r.source === "omnikrux" ? SOURCE_NAME[r.source] : `${SOURCE_NAME[r.source]}, ${r.place}`, kind, why: r.error ?? r.note }] : [];
  });
  return { total: used.length, gaps };
}

function StatusBar({ rows, view, onView }: { rows?: SourceRow[]; view: View; onView: (v: View) => void }) {
  if (!rows) return null;
  const { total, gaps } = sourceCoverage(rows);
  const last = rows.map(r => r.last_read_at).filter(Boolean).sort().pop() ?? null;
  const falco = rows.filter(r => r.source === "falco");
  const without = falco.filter(r => r.state === "not_installed").length;
  return (
    <>
      {/* The Sources table names every source that failed, so the band only counts them and points there. */}
      <Coverage total={total} noun="source" when={last ? when(last) : null} gaps={gaps.map(g => ({ ...g, unlisted: true }))} />
      {gaps.length > 0 && view !== "sources" && <p className={s.tiny} style={{ margin: "6px 0 14px" }}><button type="button" className="okx-btn okx-btn--sm" onClick={() => onView("sources")}>See which, under Sources</button></p>}
      {without > 0 && <p className={s.tiny}>Falco is on {falco.length - without} of {falco.length} clusters.</p>}
    </>
  );
}

function List({ operator, rows, onView }: { operator: boolean; rows?: SourceRow[]; onView: (v: View) => void }) {
  const [f, setF] = useState<Filters>(NO_FILTER);
  const [range, setRange] = useState("7d");
  const [open, setOpen] = useState<string | null>(null);
  // After a state change the keyboard stays on the row it was on, or on the list when that row is gone.
  const [back, setBack] = useState<string | null>(null);
  const listRef = useRef<HTMLDivElement>(null);
  const q = useDetections(f);
  const rules = useRules();
  const shown = (q.data?.pages.flatMap(p => p.items) ?? []).filter(x => f.state !== "open" || x.state !== "dismissed");
  // The same thing found again and again (a token read every two minutes) is one row with a count.
  const groups = [...shown.reduce((m, x) => { const k = [x.rule_id, x.source, x.actor, x.place.resource, x.place.cluster, x.place.namespace, x.place.account, x.state].join("\u0000"); return m.set(k, [...(m.get(k) ?? []), x]); }, new Map<string, Detection[]>())];
  const { hasNextPage, isFetchingNextPage, fetchNextPage } = q;
  // "Not dismissed" is filtered here, so an all-dismissed page must not hide the next one.
  useEffect(() => { if (f.state === "open" && !shown.length && hasNextPage && !isFetchingNextPage) void fetchNextPage(); }, [f.state, shown.length, hasNextPage, isFetchingNextPage, fetchNextPage]);
  useEffect(() => { if (!back || q.isFetching) return; (document.querySelector<HTMLElement>(`[data-gid="${CSS.escape(back)}"]`) ?? listRef.current)?.focus(); setBack(null); }, [back, q.isFetching]);
  const set = (p: Partial<Filters>) => { setF({ ...f, ...p }); setOpen(null); };
  const pickRange = (r: string) => { setRange(r); set({ hours: RANGES.find(x => x[0] === r)![2] }); };
  const read = rows && sourceCoverage(rows);
  const whole = !!read && read.gaps.length === 0;
  const span = RANGES.find(x => x[0] === range)![1].toLowerCase().replace("last ", "");
  const none = !!rows && rows.length === 0;
  return (
    <>
      <div className={d.sevs} role="group" aria-label="Detections by severity">
        {SEVERITIES.map(k => <button key={k} aria-pressed={f.severity === k} onClick={() => set({ severity: f.severity === k ? "" : k })}>{k[0].toUpperCase() + k.slice(1)}</button>)}
        <button aria-pressed={f.state === "new"} onClick={() => set({ state: f.state === "new" ? "open" : "new" })}>New, not looked at</button>
      </div>
      <div className={i.tools} style={{ marginTop: 16 }}>
        <select className={d.sel} aria-label="Source" value={f.source} onChange={e => set({ source: e.target.value })}><option value="">All sources</option>{(Object.keys(SOURCE_NAME) as DetSource[]).map(k => <option key={k} value={k}>{SOURCE_NAME[k]}</option>)}</select>
        <select className={d.sel} aria-label="Rule" value={f.rule} onChange={e => set({ rule: e.target.value })}><option value="">All rules</option>{[...(rules.data ?? [])].sort((a, b) => SRC.indexOf(a.source) - SRC.indexOf(b.source)).map(r => <option key={r.id} value={r.id}>{r.title}</option>)}</select>
        <select className={d.sel} aria-label="State" value={f.state} onChange={e => set({ state: e.target.value })}><option value="open">Not dismissed</option><option value="new">New</option><option value="looked">Looked at</option><option value="dismissed">Dismissed</option><option value="all">All states</option></select>
        <span style={{ flex: 1 }} />
        <div className={s.seg} role="group" aria-label="Time range">{RANGES.map(([k, l]) => <button key={k} aria-pressed={range === k} onClick={() => pickRange(k)}>{l}</button>)}</div>
      </div>
      {none && <p className={d.note}><b>Not connected:</b> no source has been read yet. <a href="#/secops/detections" onClick={e => { e.preventDefault(); onView("sources"); }}>See Sources</a>.</p>}
      {q.error ? <Empty title="Security did not answer">{failure(q.error)}</Empty> : q.isPending ? <p role="status" className={s.tiny}>Loading...</p>
        : !shown.length && !hasNextPage && !f.source && !f.rule && f.state === "open" && !f.severity ? <Empty title={whole ? `Nothing matched in the last ${span}` : "Nothing matched in what was read"}>{whole ? `The rules read ${read.total} ${read.total === 1 ? "source" : "sources"} and found nothing to report.` : "Some sources were not read, so this is not a clean result for them."} New detections show here as they arrive.<span style={{ display: "block", marginTop: 12 }}><button className="okx-btn okx-btn--sm" onClick={() => onView("rules")}>See the rules</button></span></Empty>
        : !shown.length && hasNextPage ? <p role="status" className={s.tiny}>Looking further back...</p>
        : !shown.length ? <Empty title="No detection matches these filters">Widen the time range or clear the filters.<span style={{ display: "block", marginTop: 12 }}><button className="okx-btn okx-btn--sm" onClick={() => { setF(NO_FILTER); setRange("7d"); }}>Clear filters</button></span></Empty>
        : (
          <div>
            <div className={d.cols} aria-hidden="true"><span>Time</span><span>Detection</span><span>Source</span><span>Who</span><span>Where</span><span>State</span><span /></div>
            <div role="list" ref={listRef} tabIndex={-1}>{groups.map(([k, g]) => { const isOpen = g.some(y => y.id === open); return <Row key={k} g={g} more={!!hasNextPage} open={isOpen} operator={operator} onToggle={() => setOpen(isOpen ? null : g[0].id)} onSettled={() => setBack(g[0].id)} />; })}</div>
            <p className={s.tiny}>Showing {q.hasNextPage ? "the newest " : ""}{shown.length}{groups.length < shown.length ? ` in ${groups.length} rows` : ""}, newest first.{groups.length < shown.length && hasNextPage && " Counts are of what is loaded."}{q.hasNextPage && <> <button className="okx-btn okx-btn--sm" disabled={q.isFetchingNextPage} onClick={() => void q.fetchNextPage()}>Show more</button></>}</p>
          </div>
        )}
      <p className={d.foot}>High and critical detections also become findings and raise a bell notice. {!operator && "You can read detections but not change their state. "}OmniKrux helps you find these. It does not stop them.</p>
    </>
  );
}

/** A link into another app, gone when that app is not installed. */
const OpenIn = ({ app, href, children }: { app: string; href: string; children: React.ReactNode }) => (useInstalled().has(app) ? <a href={href}>{children}</a> : null);

/** A break point after each : / @ - so a long name wraps between words, never in the middle of one. */
const soft = (t: string) => t.split(/(?<=[:/@-])/).flatMap((p, k) => (k ? [<wbr key={k} />, p] : [p]));

function Row({ g, more, open, operator, onToggle, onSettled }: { g: Detection[]; more: boolean; open: boolean; operator: boolean; onToggle: () => void; onSettled: () => void }) {
  const x = g[0], at = new Date(x.time);
  return (
    <div className={i.item} role="listitem" style={{ borderBottom: "1px solid var(--okx-border)" }}>
      <button className={d.row} data-gid={x.id} aria-expanded={open} onClick={onToggle} data-hot={x.severity === "critical" && x.state === "new" ? "" : undefined} data-dim={x.state === "dismissed" ? "" : undefined}>
        <span className={d.sub}><span className={d.nw}>{at.toLocaleDateString([], { month: "short", day: "numeric" })}</span><span className={d.nw}>{at.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" })}</span></span>
        <span><b style={{ fontWeight: 550, display: "block" }}>{x.rule_title}</b><Sev v={x.severity} />{g.length > 1 && <span className={d.sub}>{more ? "At least " : "Found "}{g.length} times{more ? " in what is loaded" : ""}, newest shown</span>}</span>
        <span className={d.sub}>{SOURCE_NAME[x.source]}</span>
        <span className={d.mono}>{soft(x.actor ?? "unknown")}</span>
        <span><span className={d.mono}>{soft(x.place.resource ?? "")}</span><span className={d.sub}>{where(x.place)}</span></span>
        <span className={d.pill} data-t={x.state === "new" ? "info" : ""}>{STATE_NAME[x.state]}</span>
        <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true"><path d="M9 6l6 6-6 6" /></svg>
      </button>
      {open && <Detail g={g} more={more} operator={operator} onSettled={onSettled} />}
    </div>
  );
}

const DONE: Record<DetState, string> = { looked: "marked as looked at", dismissed: "dismissed", new: "reopened" };
const BATCH = 5;

function Detail({ g, more, operator, onSettled }: { g: Detection[]; more: boolean; operator: boolean; onSettled: () => void }) {
  const [pick, setPick] = useState<string | null>(null);
  const [run, setRun] = useState<{ done: number; msg: string | null } | null>(null);
  const [busy, setBusy] = useState(false);
  const x = g.find(y => y.id === pick) ?? g[0];
  const q = useDetection(x.id);
  const set = useSetState();
  const qc = useQueryClient();
  const f = q.data;
  // Writes go out a few at a time, so a failure is counted per event and never lost behind the last one.
  const change = async (state: DetState) => {
    setBusy(true); setRun({ done: 0, msg: null });
    const bad: string[] = []; let ok = 0;
    for (let n = 0; n < g.length; n += BATCH) {
      await Promise.all(g.slice(n, n + BATCH).map(y => set.mutateAsync({ id: y.id, state }).then(() => { ok++; }, e => { bad.push(failure(e)); })));
      setRun({ done: ok + bad.length, msg: null });
    }
    void qc.invalidateQueries({ queryKey: KEY });
    setBusy(false); onSettled();
    setRun(bad.length ? { done: g.length, msg: g.length === 1 ? bad[0] : `${ok} of ${g.length} ${ok === 1 ? "was" : "were"} ${DONE[state]}. ${bad.length} ${bad.length === 1 ? "was" : "were"} not: ${[...new Set(bad)].join("; ")} Try again.` } : null);
  };
  const btn = (state: DetState, label: string, ghost = false) => <button className={`okx-btn okx-btn--sm${ghost ? " okx-btn--ghost" : ""}`} disabled={!operator} aria-disabled={busy || undefined} title={operator ? undefined : "Only a Security Operator changes the state"} onClick={() => { if (!busy) void change(state); }}>{label}</button>;
  const list = g.length > 1 && (
    <div role="group" aria-label="Every time it was found">
      <h4>Found {more ? "at least " : ""}{g.length} times{more ? " in what is loaded" : ""}</h4>
      <p className={d.sub}>First seen {when(g[g.length - 1].time)}, last seen {when(g[0].time)}. They share a rule, a source, who and where, but the event itself can differ. Pick one to read it.</p>
      <div className={d.acts} style={{ flexWrap: "wrap" }}>{g.map(y => <button key={y.id} type="button" className="okx-chip" aria-pressed={y.id === x.id} onClick={() => setPick(y.id)}>{when(y.time)}{y.finding_id ? ", a finding" : ""}</button>)}</div>
    </div>
  );
  const fields = f && Object.entries(f.fields).filter(([, v]) => v !== null && v !== "").map(([k, v]) => `${k}: ${typeof v === "string" ? v : JSON.stringify(v)}`).join("\n").slice(0, 3000);
  const high = x.severity === "critical" || x.severity === "high";
  const found = g.filter(y => y.finding_id).length;
  // The list of times and the state buttons stay put while one event loads or fails: only the event part swaps.
  return (
    <div className={d.det}>
      <div className={d.stack}>
        {list}
        {q.error ? <p className={s.err} role="alert">{failure(q.error)}</p> : !f ? <p role="status" className={s.tiny}>Loading...</p> : <>
          <div><h4>Why this matters</h4><p>{f.why}</p></div>
          <div><h4>What to check</h4><p>{f.check}</p></div>
          <div><h4>Event as read from {SOURCE_NAME[f.source]}</h4><pre className={d.pre}>{fields || "No fields were kept."}</pre></div>
        </>}
      </div>
      <div className={d.stack}>
        {g.length > 1 && <span className={d.sub}>A state change applies to all {g.length}{more ? " loaded" : ""}{more ? ", not to older ones not loaded yet" : ""}.{found > 0 && ` ${found} of them ${found === 1 ? "is a finding" : "are findings"}.`}</span>}
        {f && <dl className={d.dl}><dt>Time</dt><dd>{when(f.time)}</dd><dt>Who</dt><dd className={d.mono}>{f.actor ?? "unknown"}</dd><dt>Where</dt><dd>{where(f.place)}</dd><dt>Resource</dt><dd className={d.mono}>{f.place.resource ?? "none"}</dd><dt>Rule</dt><dd>{f.rule_title}</dd></dl>}
        {x.finding_id ? <div className={d.box}><span><b>Also a finding.</b> A bell notice was raised for it.</span><div><a className="okx-btn okx-btn--sm" href={`#/secops/finding/${encodeURIComponent(x.finding_id)}`}>Open finding</a></div></div>
          : <span className={d.sub}>{high ? "The finding for this detection is made on the next read." : "Medium and low detections stay on this page. They do not become findings or notices."}</span>}
        <div className={d.acts}>{x.state !== "looked" && btn("looked", "Mark as looked at")}{x.state !== "dismissed" ? btn("dismissed", "Dismiss", true) : btn("new", "Reopen")}</div>
        {busy && run && <p className={s.tiny} role="status">Working, {run.done} of {g.length} done.</p>}
        {!busy && run?.msg && <p className={s.err} role="alert">{run.msg}</p>}
      </div>
    </div>
  );
}

const HOURS = (from: number) => Array.from({ length: 4 }, (_, n) => `${String(from + n).padStart(2, "0")}:00`);
function Rules({ admin }: { admin: boolean }) {
  const q = useRules();
  const set = useSetRule();
  if (q.error) return <Empty title="Security did not answer">{failure(q.error)}</Empty>;
  if (!q.data) return <p role="status" className={s.tiny}>Loading...</p>;
  const rules = q.data;
  // Only what was changed is sent, so a save never puts back what another Admin set meanwhile.
  const change = (r: Rule, over: { on?: boolean; settings?: Omit<Partial<Rule["settings"]>, "night"> & { night?: { from?: string; to?: string } } }) => set.mutate({ id: r.id, ...over });
  return (
    <>
      <div className={d.bar}><span><b>{rules.filter(r => r.on).length} of {rules.length}</b> rules on</span><span>Built in. There is no rule builder.</span>{!admin && <span className="w"><b>Read only.</b> Only an Admin turns rules on or off.</span>}</div>
      {set.error && <p className={s.err} role="alert">{failure(set.error)}</p>}
      {(Object.keys(SOURCE_NAME) as DetSource[]).map(k => {
        const list = rules.filter(r => r.source === k);
        return list.length === 0 ? null : (
          <section key={k} aria-label={SOURCE_NAME[k]}>
            <div className={d.rg}><b>{SOURCE_NAME[k]}</b><span>{list.length} {list.length === 1 ? "rule" : "rules"}</span></div>
            {list.map(r => (
              <div key={r.id} className={d.ri} data-off={r.on ? undefined : ""}>
                <button className={d.sw} role="switch" aria-checked={r.on} aria-label={r.title} disabled={!admin || set.isPending} title={admin ? undefined : "Only an Admin changes this"} onClick={() => change(r, { on: !r.on })} />
                <div><div className={d.rn}>{r.title}</div><div className={d.rd}>{r.why}</div>
                  {r.settings.night && (
                    <div className={d.ro}>
                      <label>From <select className={d.sel} aria-label={`${r.title}: night from`} disabled={!admin || set.isPending} value={r.settings.night.from} onChange={e => change(r, { settings: { night: { from: e.target.value } } })}>{HOURS(20).map(h => <option key={h}>{h}</option>)}</select></label>
                      <label>to <select className={d.sel} aria-label={`${r.title}: night to`} disabled={!admin || set.isPending} value={r.settings.night.to} onChange={e => change(r, { settings: { night: { to: e.target.value } } })}>{HOURS(4).map(h => <option key={h}>{h}</option>)}</select></label>
                      <span>Server time, {r.tz ?? "UTC"}</span>
                      <label><input type="checkbox" disabled={!admin || set.isPending} checked={r.settings.production_only !== false} onChange={e => change(r, { settings: { production_only: e.target.checked } })} />Production only</label>
                    </div>
                  )}
                  {r.settings.leave_out_trivy !== undefined && (
                    <div className={d.ro}><label><input type="checkbox" disabled={!admin || set.isPending} checked={r.settings.leave_out_trivy} onChange={e => change(r, { settings: { leave_out_trivy: e.target.checked } })} />Leave out the Trivy operator's own calls</label></div>
                  )}
                </div>
                <div><Sev v={r.severity} /></div>
              </div>
            ))}
          </section>
        );
      })}
    </>
  );
}

const PLACE_KIND = (r: SourceRow) => r.key.slice(r.key.indexOf(":") + 1);
function Sources({ rows, error, admin }: { rows?: SourceRow[]; error: unknown; admin: boolean }) {
  const [dlg, setDlg] = useState<{ kind: "install" | "audit"; key: string; audit?: boolean } | null>(null);
  const qc = useQueryClient(), kube = useInstalled().has("kubernetes");
  if (error) return <Empty title="Security did not answer">{failure(error)}</Empty>;
  if (!rows) return <p role="status" className={s.tiny}>Loading...</p>;
  const general = rows.filter(r => r.source === "omnikrux" || r.source === "cloud" || r.source === "events");
  const falcos = rows.filter(r => r.source === "falco");
  const audit = (id: string) => rows.find(r => r.key === `k8saudit:${id}`);
  const row = dlg ? rows.find(r => r.key === dlg.key) : undefined;
  const has = (src: DetSource) => general.some(r => r.source === src);
  const link = (name: string, note: string, action: string, app: string, href: string) => (
    <div className={d.sx}><span><b style={{ fontWeight: 550, display: "block" }}>{name}</b><span className={d.sub}>{note}</span></span><span><span className={d.pill}>Not connected</span></span><span className={d.sub}>No read yet</span><span className={d.sub}><OpenIn app={app} href={href}>{action}</OpenIn></span></div>
  );
  return (
    <>
      <div className={`${d.sx} ${d.sxh}`}><span>Source</span><span>State</span><span>Last read</span><span>Action</span></div>
      {general.map(r => (
        <div key={r.key} className={d.sx} data-bad={r.error ? "" : undefined}>
          <span><b style={{ fontWeight: 550, display: "block" }}>{r.source === "omnikrux" ? SOURCE_NAME.omnikrux : `${SOURCE_NAME[r.source]}, ${r.place}`}</b><span className={d.sub}>{r.error ?? (r.source === "omnikrux" ? "Always on, built in." : "Read from the " + (r.source === "events" ? "Kubernetes" : "Cloud") + " app.")}</span></span>
          <span><Pill row={r} /></span><span className={d.sub}>{r.last_read_at ? `Last read ${when(r.last_read_at)}` : "No read yet"}</span>
          <span className={d.sub}>{r.source === "omnikrux" ? "Built in" : <OpenIn app={r.source === "events" ? "kubernetes" : "infra"} href={r.source === "events" ? "#/kubernetes" : "#/infra"}>Open {r.source === "events" ? "Kubernetes" : "Cloud"}</OpenIn>}</span>
        </div>
      ))}
      {!has("cloud") && link("Cloud audit logs", "No cloud account is linked in the Cloud app, or its logs cannot be read yet.", "Link in the Cloud app", "infra", "#/infra")}
      {!has("events") && link("Kubernetes Events", "No cluster is linked in the Kubernetes app.", "Link a cluster", "kubernetes", "#/kubernetes")}
      {(kube || falcos.length > 0) && <><h3 className={d.h3}>Falco and the API audit log, by cluster</h3>
      <p className={s.tiny} style={{ maxWidth: "80ch", margin: "0 0 12px" }}>Falco is optional. It adds alerts from inside the nodes: shells in containers, writes below system folders, sensitive files and miners. On self-run clusters it can also receive the Kubernetes API audit log through its k8saudit webhook. {admin ? "" : "Only an Admin installs Falco."}</p>
      {falcos.length === 0 ? <Empty title="No cluster for Falco yet">Security found no linked cluster to install Falco on. Link one in the Kubernetes app first. The number on the Clusters menu counts findings, not clusters.</Empty> : falcos.map(r => {
        const id = PLACE_KIND(r), a = audit(id), self = r.falco?.self_run === true;
        const none = r.state === "not_installed";
        return (
          <div key={r.key}>
            <div className={d.sx} data-bad={r.error ? "" : undefined}>
              <span><b className={d.mono} style={{ display: "block" }}>{r.place}</b><span className={d.sub}>{r.error ?? (r.falco?.installed ? `Falco ${r.falco.version ?? ""}, ${r.falco.nodes_running} of ${r.falco.nodes_total} nodes running` : "Falco is not installed.")}</span></span>
              <span><Pill row={r} /></span><span className={d.sub}>{r.falco?.last_alert_at ? `Last alert ${when(r.falco.last_alert_at)}` : ""}</span>
              <span>{none && <button className="okx-btn okx-btn--primary okx-btn--sm" disabled={!admin} title={admin ? undefined : "Only an Admin changes this"} onClick={() => setDlg({ kind: "install", key: r.key })}>Install Falco</button>}</span>
            </div>
            <div className={d.sx} data-sub="">
              <span className={d.sub}>API audit log</span>
              {a?.state === "not_read" || (!a && !self) ? <><span className={d.sub} style={{ gridColumn: "span 3" }}>{a?.note ?? (r.error ? "Not read, this cluster could not be reached." : "Not available. The cloud runs this control plane, so its audit log arrives through the Cloud audit logs source.")}</span></>
                : <><span>{a ? <Pill row={a} /> : null}<span className={d.sub}>{none ? "Needs Falco on this cluster first" : ""}</span></span><span className={d.sub}>{a?.k8saudit?.last_event_at ? `Last event ${when(a.k8saudit.last_event_at)}` : ""}</span>
                  <span>{a && !none && <button className="okx-btn okx-btn--sm" onClick={() => setDlg({ kind: "audit", key: a.key })}>{a.state === "not_set_up" ? "Set up" : "Steps"}</button>}</span></>}
            </div>
          </div>
        );
      })}</>}
      {dlg && row && dlg.kind === "install" && <InstallFalco row={row} k8saudit={dlg.audit ?? false} onClose={() => { setDlg(null); void qc.invalidateQueries({ queryKey: KEY }); }} />}
      {dlg && row && dlg.kind === "audit" && <AuditSetup row={row} onClose={() => setDlg(null)} onCheck={() => void qc.invalidateQueries({ queryKey: KEY })}
        onInstall={() => setDlg({ kind: "install", key: `falco:${PLACE_KIND(row)}`, audit: true })} />}
    </>
  );
}
