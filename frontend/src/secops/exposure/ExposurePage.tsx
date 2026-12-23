import { useState } from "react";
import { SEVERITIES, type Severity } from "../model";
import { Empty, Head, Sev } from "../parts";
import s from "../Secops.module.css";
import i from "../images/Images.module.css";
import e from "./Exposure.module.css";
import { exploitLine, type EntryPoint, type ExposureApi } from "./api";
import { Chip, pct, type ChipKind } from "./parts";

type Props = {
  data: ExposureApi; canMark: boolean; busy: boolean; error: string | null;
  onPublic: (id: string, reason: string | null, done?: () => void) => void; onConnect: (what: "repo" | "cluster" | "cloud") => void;
};
const SRC = { repo: "Repo", live: "Live", cloud: "Cloud" } as const;
const KIND: Record<EntryPoint["kind"], string> = {
  ingress: "Ingress", load_balancer: "Load balancer", node_port: "NodePort", external_ip: "External IP", security_group: "Security group",
  database: "Database", storage: "Storage", kubernetes_api: "Kubernetes API", other: "Entry point",
};
const label = (p: EntryPoint) => (p.port && !p.address.endsWith(`:${p.port}`) ? `${p.address}:${p.port}` : p.address);
const sevOf = (p: EntryPoint): Severity | null => p.severity ?? p.worst?.severity ?? null;

/** Ranked entry points first (rank 1 is worst), then EPSS, then severity; unranked last. */
export function sortEntries(l: EntryPoint[]) {
  return [...l].sort((a, b) => (a.rank ?? 99) - (b.rank ?? 99) || (b.worst?.epss ?? 0) - (a.worst?.epss ?? 0)
    || SEVERITIES.indexOf(sevOf(a) ?? "low") - SEVERITIES.indexOf(sevOf(b) ?? "low") || a.address.localeCompare(b.address));
}

/** Every way in from outside, one dense table; a row opens to the chain and the public on purpose control. */
export function ExposurePage({ data, canMark, busy, error, onPublic, onConnect }: Props) {
  const [src, setSrc] = useState("all");
  const [place, setPlace] = useState("all");
  const [kev, setKev] = useState(false);
  const [open, setOpen] = useState<string | null>(null);
  const line = exploitLine(data.exploit_data);
  const { repos, clusters, clouds } = data.sources;
  const nothing = data.entry_points.length === 0 && repos.read === 0 && clusters.length === 0 && clouds.length === 0 && repos.not_checked.length === 0;
  if (nothing)
    return (
      <>
        <Head title="Exposure">What an attacker on the internet can reach.</Head>
        <Empty title="No entry points found yet">Exposure reads Ingress and Service files in your repos, live clusters, and cloud accounts. Connect at least one source to see what is public.
          <span className={s.chips} style={{ marginTop: 12 }}>
            <button className="okx-btn okx-btn--sm okx-btn--primary" onClick={() => onConnect("repo")}>Connect repo</button>
            <button className="okx-btn okx-btn--sm" onClick={() => onConnect("cluster")}>Connect cluster</button>
            <button className="okx-btn okx-btn--sm" onClick={() => onConnect("cloud")}>Connect cloud account</button></span></Empty>
      </>
    );
  const places = [...new Set(data.entry_points.map(p => p.place.name))].sort();
  const rows = sortEntries(data.entry_points.filter(p => (src === "all" || p.sources.includes(src as "repo")) && (place === "all" || p.place.name === place) && !(kev && line.ok && !p.worst?.kev)));
  const bad = (x: { read: boolean; reason: string | null }) => !x.read;
  const cloudOrCluster = (l: typeof clusters) => l.map(x => <span key={x.id}>{x.name}{bad(x) && <> <span className={e.nc}>Not checked{x.reason ? `: ${x.reason}` : ""}</span></>}</span>);
  return (
    <>
      <Head title="Exposure">Every way in from the internet, with the worst weakness behind it.</Head>
      <div style={{ display: "grid", gap: 4, marginBottom: 12, fontSize: 13 }}>
        <span><b>Repo files:</b> {repos.read} {repos.read === 1 ? "repo" : "repos"} read{repos.not_checked.map(r => <span key={r.name}>, {r.name} <span className={e.nc}>Not checked: {r.reason}</span></span>)}</span>
        <span><b>Live:</b> {clusters.length ? cloudOrCluster(clusters).flatMap((x, n) => (n ? [", ", x] : [x])) : <span className={e.nc}>Not checked: no cluster connected</span>}</span>
        <span><b>Cloud:</b> {clouds.length ? cloudOrCluster(clouds).flatMap((x, n) => (n ? [", ", x] : [x])) : <span className={e.nc}>Not checked: no cloud account connected</span>}</span>
      </div>
      {!line.ok && <p className={s.tiny} role="status" style={{ marginBottom: 12 }}>{line.text}</p>}
      {error && <p className={s.err} role="alert">{error}</p>}
      <div className={i.tools}>
        {["all", "repo", "live", "cloud"].map(v => <button key={v} className="okx-chip" aria-pressed={src === v} onClick={() => setSrc(v)}>{v === "all" ? "All sources" : SRC[v as "repo"]}</button>)}
        <span className={i.sep} />
        {["all", ...places].map(p => <button key={p} className="okx-chip" aria-pressed={place === p} onClick={() => setPlace(p)}>{p === "all" ? "All places" : p}</button>)}
        {line.ok && <><span className={i.sep} /><button className="okx-chip" aria-pressed={kev} title="Only entry points with a weakness that attackers are already using in real attacks" onClick={() => setKev(!kev)}>Known exploited only</button></>}
      </div>
      {line.ok && kev && <p className={s.tiny}>Showing only entry points that have a weakness attackers are already using in real attacks.</p>}
      {rows.length === 0 ? <Empty title="Nothing here">{data.entry_points.length ? "No entry points for this filter." : (repos.read || clusters.some(x => x.read) || clouds.some(x => x.read) ? "The scan found no entry point in what it read." : "Nothing could be read yet, so this is not a clean result. The sources above say why.")}</Empty> : (
        <div role="list">
          <div className={e.ecols} aria-hidden="true"><span>Priority</span><span>Entry point</span><span>Source</span><span>Behind it</span><span>Worst weakness</span></div>
          {rows.map(p => <Row key={p.id} p={p} line={line.ok} open={open === p.id} canMark={canMark} busy={busy} onToggle={() => setOpen(open === p.id ? null : p.id)} onPublic={onPublic} />)}
        </div>
      )}
    </>
  );
}

function Row({ p, line, open, canMark, busy, onToggle, onPublic }: { p: EntryPoint; line: boolean; open: boolean; canMark: boolean; busy: boolean; onToggle: () => void; onPublic: (id: string, reason: string | null, done?: () => void) => void }) {
  const [ask, setAsk] = useState(false);
  const [reason, setReason] = useState("");
  const [err, setErr] = useState(false);
  const w = p.worst, b = p.behind[0];
  const save = () => { if (!reason.trim()) return setErr(true); setErr(false); onPublic(p.id, reason.trim(), () => { setAsk(false); setReason(""); }); };
  return (
    <div className={e.item} role="listitem">
      <button className={e.erow} aria-expanded={open} aria-controls={open ? `e-${p.id}` : undefined} onClick={onToggle}>
        <span>{sevOf(p) ? <Sev v={sevOf(p)!} /> : <span className={e.sub}>{p.rank ? `Rank ${p.rank}` : "Listed"}</span>}
          {p.public && <><br /><Chip k="pop">Public on purpose</Chip><span className={e.sub}>Lower priority: {p.public.reason}</span></>}</span>
        <span><span className={e.t}>{label(p)}</span><span className={e.sub}>{KIND[p.kind]}, {p.place.name}{p.reach === "may_be_reachable" && " (may be reachable)"}</span></span>
        <span className={e.chips}>{p.sources.map(x => <Chip key={x} k={x as ChipKind}>{SRC[x]}</Chip>)}</span>
        <span>{b ? <><span className={e.t} style={{ fontWeight: 550 }}>{b.workload}{p.behind.length > 1 && ` +${p.behind.length - 1}`}</span><span className={`${e.sub} ${e.mono}`}>{b.image.split(/(?<=[/:@])/).map((x, n) => <span key={n}>{x}<wbr /></span>)}</span></> : <span className={e.sub}>Nothing read behind it</span>}</span>
        <span>{w ? <span className={e.chips}><span className={e.mono}>{w.vuln_id}</span>{line && w.kev && <Chip k="kev">Known exploited</Chip>}{line && w.epss !== null && <Chip k="epss">{pct(w.epss)}</Chip>}</span> : <span className={e.sub}>No known weakness</span>}</span>
      </button>
      {open && (
        <div className={e.det} id={`e-${p.id}`}>
          <div className={e.crumbs}>
            <span>Internet</span>
            <span aria-hidden="true">&rsaquo;</span><span><i>Entry</i>{KIND[p.kind]} {label(p)}</span>
            {p.behind.map(x => <span key={`${x.namespace}/${x.workload}/${x.image}`} style={{ display: "contents" }}><span aria-hidden="true">&rsaquo;</span><span><i>Workload</i>{x.namespace}/{x.workload}</span><span aria-hidden="true">&rsaquo;</span><span><i>Image</i>{x.image}</span></span>)}
          </div>
          {p.advice && <><p style={{ margin: 0 }}>{p.advice.why}</p><p className={e.sub}>What to do: {p.advice.steps}</p></>}
          {p.repo_file && <span className={`${e.sub} ${e.mono}`}>Found in {p.repo_file.path}{p.repo_file.line ? `:${p.repo_file.line}` : ""}</span>}
          {p.finding_ids.length > 0 && <span className={e.sub}>{p.finding_ids.map((id, n) => <a key={id} href={`#/secops/finding/${encodeURIComponent(id)}`} style={{ marginRight: 12 }}>Open the finding{p.finding_ids.length > 1 ? ` ${n + 1} of ${p.finding_ids.length}` : ""}</a>)}</span>}
          <div className={e.pub}>
            {p.public ? <>
              <Chip k="pop">Public on purpose</Chip>
              <span className={e.sub} style={{ display: "inline" }}>{p.public.reason}, by {p.public.by}. {w?.kev && line ? "Priority stays because a known exploited vulnerability is behind it." : "Still listed, priority lowered."}</span>
              {canMark && <button className="okx-btn okx-btn--sm" disabled={busy} onClick={() => onPublic(p.id, null)}>Undo</button>}
            </> : ask ? <>
              <form style={{ display: "contents" }} onSubmit={x => { x.preventDefault(); save(); }}>
              <input autoFocus aria-label="Reason" placeholder="Reason, for example: public website by design" value={reason} onChange={x => setReason(x.target.value)} />
              <button type="submit" className="okx-btn okx-btn--sm okx-btn--primary" disabled={busy}>Save</button></form>
              <button type="button" className="okx-btn okx-btn--sm" onClick={() => { setAsk(false); setErr(false); }}>Cancel</button>
              {err && <span className={s.err} role="alert">A reason is needed.</span>}
            </> : canMark && <button className="okx-btn okx-btn--sm" onClick={() => setAsk(true)}>Public on purpose</button>}
          </div>
        </div>
      )}
    </div>
  );
}
