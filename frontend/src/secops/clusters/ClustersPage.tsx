import { useState } from "react";
import { SEVERITIES } from "../model";
import { Empty, Head, Sev } from "../parts";
import s from "../Secops.module.css";
import i from "../images/Images.module.css";
import c from "./Clusters.module.css";
import { KyvTab } from "./KyvTab";
import { TOPICS, type CisCluster, type ClusterDetail, type ClusterFinding, type ClustersView, type KyvSuggestion, type Topic } from "./model";

type Props = {
  view: ClustersView; canFix: boolean; busy: boolean; error: string | null;
  detail: (id: string) => ClusterDetail | null; onExpand: (id: string | null) => void; // null: still loading
  onOpenFix: (id: string) => void; onConnectCluster: () => void; onConnectRepo: () => void; onTurnOn: (item: KyvSuggestion) => void;
};
type Tab = Topic | "kyverno";

const NEED_CLUSTER: Partial<Record<Topic, string>> = {
  cis: "The CIS benchmark comes from Trivy Operator reports inside a cluster. Connect a cluster to see pass and fail per section. Repo files have no CIS result.",
  access: "Live checks for who can do what need a cluster. Roles in repo files still show above.",
  workloads: "Live checks for privileged and root containers need a cluster.",
  network: "Live checks for namespaces without a NetworkPolicy need a cluster. Repo files still show above.",
  secrets: "Certificate ages, Secret ages and External Secrets status need a cluster. Repo files still show above.",
};

/** Cluster findings by topic: live objects and repo manifests in one list, a Live or Repo chip on each row. */
export function ClustersPage({ view, canFix, busy, error, detail, onExpand, onOpenFix, onConnectCluster, onConnectRepo, onTurnOn }: Props) {
  const [tab, setTab] = useState<Tab>("gitops");
  const [src, setSrc] = useState("all");
  const [place, setPlace] = useState("all");
  const [open, setOpen] = useState<string | null>(null);
  const none = view.clusters.length === 0;
  const connect = <button className="okx-btn okx-btn--sm okx-btn--primary" onClick={onConnectCluster}>Connect cluster</button>;
  if (none && !view.hasRepos) {
    return (
      <>
        <Head title="Clusters">Live clusters and the manifests in your Git repos, checked by topic.</Head>
        <Empty title="Nothing to read clusters from yet">Connect a cluster in the Kubernetes app, or a code platform to check the Kubernetes, Argo CD and Flux files in your repos.
          <span className={s.chips} style={{ marginTop: 12 }}>{connect}<button className="okx-btn okx-btn--sm" onClick={onConnectRepo}>Connect a code platform</button></span></Empty>
      </>
    );
  }
  const unread = view.cis.filter(x => x.state === "error");
  const count = (t: Topic) => view.findings.filter(f => f.topic === t).length;
  const nothingRead = !none && !view.hasRepos && view.cis.every(x => x.state === "error"); // a 0 here would look like a clean result
  const dash = (t: Topic) => nothingRead || (t === "cis" && !none && view.cis.every(x => x.state !== "read"));
  const places = [...new Set(view.findings.filter(f => tab === f.topic).map(f => f.place))].sort();
  const rows = tab === "kyverno" ? [] : view.findings.filter(f => f.topic === tab && (src === "all" || f.source === src) && (place === "all" || f.place === place))
    .sort((a, b) => SEVERITIES.indexOf(a.severity) - SEVERITIES.indexOf(b.severity));
  const toggle = (id: string) => { const n = open === id ? null : id; setOpen(n); onExpand(n); };
  const pick = (t: Tab) => { setTab(t); setSrc("all"); setPlace("all"); setOpen(null); onExpand(null); };
  return (
    <>
      <Head title="Clusters" action={none ? connect : undefined}>Live clusters and the manifests in your Git repos, checked by topic.</Head>
      <div className={c.src}><span>{view.sources}</span></div>
      {(view.gaps.length > 0 || unread.length > 0) && (
        <div className={s.warnnote} role="status"><b>Not checked</b>
          {view.gaps.map(g => <span key={g.name + g.reason}>{g.name}: {g.reason}</span>)}
          {unread.length > 0 && <span>{view.gaps.length === 0 && `Not read: ${unread.map(x => x.cluster).join(", ")}. `}Live findings for these clusters may be missing, so a count here is not a clean result.</span>}
        </div>
      )}
      <div className={c.tabs} role="group" aria-label="Topics">
        {TOPICS.map(([t, l]) => (
          <button key={t} aria-pressed={tab === t} onClick={() => pick(t)}>{l}
            {t === "cis" && none ? <b data-nc="">No cluster connected</b> : dash(t) ? <b title="Not read, see the note above" data-nc="">Not read</b> : <b>{count(t)}</b>}</button>
        ))}
        <button aria-pressed={tab === "kyverno"} onClick={() => pick("kyverno")}>Kyverno suggestions<b>{view.kyverno.items.length}</b></button>
      </div>
      {error && <p className={s.err} role="alert">{error}</p>}
      {tab === "kyverno" ? <KyvTab view={view.kyverno} canTurnOn={canFix} onTurnOn={onTurnOn} /> : (
        <>
          {tab === "gitops" && view.gitopsNote && <p className={c.note}>{view.gitopsNote}</p>}
          {tab === "cis" && !none && view.cis.map(x => <CisCard key={x.cluster} c={x} />)}
          {(rows.length > 0 || src !== "all" || place !== "all") && (
            <div className={i.tools}>
              {["all", ...(none ? [] : ["live"]), "repo"].map(v => <button key={v} className="okx-chip" aria-pressed={src === v} onClick={() => setSrc(v)}>{v === "all" ? "All sources" : v === "live" ? "Live" : "Repo"}</button>)}
              <span className={i.sep} />
              {["all", ...places].map(p => <button key={p} className="okx-chip" aria-pressed={place === p} onClick={() => setPlace(p)}>{p === "all" ? "All places" : p}</button>)}
            </div>
          )}
          {rows.length > 0 ? (
            <div role="list">
              <div className={c.cols} aria-hidden="true"><span>Severity</span><span>Finding</span><span>Where</span><span>Source</span><span style={{ textAlign: "right" }}>Fix</span></div>
              {rows.map(f => <Row key={f.id} f={f} d={open === f.id ? detail(f.id) : null} open={open === f.id} canFix={canFix} busy={busy} onToggle={() => toggle(f.id)} onOpenFix={onOpenFix} />)}
            </div>
          ) : tab === "cis" ? null : (
            dash(tab) ? <Empty title="Not read">The cluster could not be read, so there is no result for this topic. It is not a clean result.</Empty> : <Empty title="Nothing here">{view.findings.some(f => f.topic === tab) ? "No finding matches this filter." : "The scan found nothing for this topic in what it read."}</Empty>
          )}
          {none && NEED_CLUSTER[tab as Topic] && <Empty title="No cluster connected">{NEED_CLUSTER[tab as Topic]}<span className={s.chips} style={{ marginTop: 12 }}>{connect}</span></Empty>}
          <p className={s.tiny}>Helm charts and Kustomize overlays are not rendered, so only plain manifests are read. Secret values and environment values are never read.</p>
        </>
      )}
    </>
  );
}

function Row({ f, d, open, canFix, busy, onToggle, onOpenFix }: { f: ClusterFinding; d: ClusterDetail | null; open: boolean; canFix: boolean; busy: boolean; onToggle: () => void; onOpenFix: (id: string) => void }) {
  return (
    <div className={c.item} role="listitem">
      <button className={c.row} aria-expanded={open} aria-controls={open ? `d-${f.id}` : undefined} onClick={onToggle}>
        <Sev v={f.severity} /><span className={c.t}>{f.title}</span><span className={c.loc}>{f.place}: {f.where}</span>
        <span className={c.pill} data-s={f.source}>{f.source === "live" ? "Live" : "Repo"}</span>
        <span className={c.fx}>{f.fixable ? <b>Open PR</b> : "Steps"}</span>
      </button>
      {open && <FixDetail id={f.id} d={d} fixable={f.fixable} canFix={canFix} busy={busy} onOpenFix={onOpenFix} />}
    </div>
  );
}

/** The opened part of a finding row: why, the change or the steps, and the PR button. Shared with Fix first and Identity. */
export function FixDetail({ id, d, fixable, canFix, busy, onOpenFix }: { id: string; d: ClusterDetail | null; fixable: boolean; canFix: boolean; busy: boolean; onOpenFix: (id: string) => void }) {
  return (
    <div className={c.det} id={`d-${id}`}>
      {!d ? <p role="status">Loading...</p> : d.error ? <p role="alert">This could not be read: {d.error}</p> : <>
      <p>{d.why}</p>
      {d.edits.length > 0 ? d.edits.map((e, n) => (
        <div key={n}><p className={s.fpath}>{e.path}</p><div className={s.ba}><div><h4>Now</h4><pre className={s.code} data-k="old">{e.old}</pre></div><div><h4>After the fix</h4><pre className={s.code} data-k="new">{e.new}</pre></div></div></div>
      )) : <ol>{d.steps.map(t => <li key={t}>{t}</li>)}</ol>}
      {fixable && <div className={c.acts}>{d.pr
        ? <a className="okx-btn okx-btn--sm" href={/^https:\/\//.test(d.pr.url) ? d.pr.url : undefined} target="_blank" rel="noreferrer">Pull request {d.pr.number} is open</a>
        : <button className="okx-btn okx-btn--sm okx-btn--primary" disabled={!canFix || busy} onClick={() => onOpenFix(id)}>{busy ? "Opening pull request..." : "Open PR"}</button>}</div>}
      </>}
    </div>
  );
}

function CisCard({ c: x }: { c: CisCluster }) {
  if (x.state !== "read") return <div className={c.cis}><div><b>{x.cluster}</b><br /><span style={{ color: "var(--sev-m)" }}>Not checked.</span> <span className={i.dim}>{x.note}</span></div></div>;
  const warn = x.warn ?? 0, t = x.pass + warn + x.fail, pct = (n: number) => `${t ? (n / t) * 100 : 0}%`;
  const counts = `${x.pass} pass, ${x.warn === null ? "" : `${x.warn} warn, `}${x.fail} fail`;
  return (
    <div className={c.cis}>
      <div><b>{x.cluster}</b> <span className={i.dim}>{x.standard}, Trivy Operator report from {x.read}</span>
        <div className={c.bar} role="img" aria-label={counts}>
          <span style={{ width: pct(x.pass), background: "var(--okx-success)" }} /><span style={{ width: pct(warn), background: "var(--sev-m)" }} /><span style={{ width: pct(x.fail), background: "var(--okx-danger)" }} />
        </div></div>
      <div><span className={c.pct}>{t ? Math.round((x.pass / t) * 100) : 0}%</span> <span className={c.loc}>{counts}</span></div>
    </div>
  );
}
