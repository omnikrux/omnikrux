import { useState } from "react";
import { useInstalled } from "../../features/shell/installedApps";
import { Empty, Head } from "../parts";
import s from "../Secops.module.css";
import i from "./Images.module.css";
import { SIGNATURE, type ImageRow, type ImagesView, type SigState } from "./model";

export const SigBadge = ({ v }: { v: SigState }) => <span className={`okx-badge okx-badge--${SIGNATURE[v][0]}`}>{SIGNATURE[v][1]}</span>;
const KEYS = ["critical", "high", "medium", "low"] as const;
const SCOPES = [["all", "All"], ["run", "Running"], ["reg", "Registry only"]] as const;

/** The count cell: a zero is dimmed, a running scan is a dash, never a made-up number. */
const Num = ({ n, k }: { n: number | null; k?: (typeof KEYS)[number] }) =>
  <td className={i.num}>{n === null ? <span className={i.dim} title="Not scanned yet">-</span> : <span className={i.n} data-z={n ? undefined : 1} data-s={n ? k : undefined}>{n}</span>}</td>;
const where = (r: ImageRow) => r.workloads ? <>{r.workloads} {r.workloads === 1 ? "workload" : "workloads"}</> : <span className={i.dim}>Registry only, {r.registry}</span>;
const total = (r: ImageRow) => (r.counts ? KEYS.reduce((a, k) => a + r.counts![k], 0) : 0);

/** One row per image, worst first. Filters stay on the page. */
export function ImagesPage({ view, onOpen, onWhere, onConnect }: { view: ImagesView; onOpen: (id: string) => void; onWhere: () => void; onConnect: () => void }) {
  const kube = useInstalled().has("kubernetes");
  const [scope, setScope] = useState<(typeof SCOPES)[number][0]>("all");
  const [crit, setCrit] = useState(false);
  const [uns, setUns] = useState(false);
  const rows = view.rows
    .filter(r => scope === "all" || (scope === "run" ? r.workloads > 0 : r.workloads === 0))
    .filter(r => !crit || (r.counts?.critical ?? 0) > 0).filter(r => !uns || r.sig === "unsigned")
    .sort((a, b) => (b.counts?.critical ?? 0) - (a.counts?.critical ?? 0) || (b.counts?.high ?? 0) - (a.counts?.high ?? 0));
  const whereBtn = <button className="okx-btn okx-btn--sm" onClick={onWhere}>Where is it running?</button>;
  if (!view.hasSources)
    return (
      <>
        <Head title="Images">{kube ? "Running images from each cluster's Trivy Operator reports, and registry images that are not deployed yet." : "Images in your container registries."}</Head>
        <Empty title="Nothing to read images from yet">
          Connect a container registry here{kube ? ", or install Trivy Operator on a cluster in the Kubernetes app" : ""}. Image numbers show after the next scan.
          <br /><button className="okx-btn okx-btn--primary" onClick={onConnect}>Connect a registry</button>
        </Empty>
      </>
    );
  return (
    <>
      <Head title="Images" action={<span className={s.chips}><button className="okx-btn okx-btn--sm" onClick={onConnect}>Add a registry</button>{whereBtn}</span>}>{kube ? "Running images from each cluster's Trivy Operator reports, and registry images that are not deployed yet." : "Images in your container registries."}</Head>
      {view.databaseNote && <p className={`${s.tiny} ${i.dbnote}`} role="status">{view.databaseNote}</p>}
      <div className={i.boxes}>
        {kube && <div className={s.box}><h3>Clusters read</h3><p className={s.tiny}>{view.clustersRead}</p></div>}
        <div className={s.box}><h3>Registries read</h3><p className={s.tiny}>{view.registriesRead} ECR comes later through the Cloud app.</p></div>
        <div className={`${s.box} ${i.gap}`}><h3>Not checked</h3>
          {view.gaps.length === 0 ? <p className={s.tiny}>Everything connected was read.</p> : <ul>{view.gaps.map(g => <li key={g.name + g.reason}><b>{g.name}</b><span>{g.reason}</span></li>)}</ul>}
        </div>
      </div>
      <div className={i.tools}>
        <div className={s.seg} role="group" aria-label="Scope">{SCOPES.map(([k, l]) => <button key={k} aria-pressed={scope === k} onClick={() => setScope(k)}>{l}</button>)}</div>
        <span className={i.sep} />
        <button className="okx-chip" aria-pressed={crit} onClick={() => setCrit(!crit)}>Has critical</button>
        <button className="okx-chip" aria-pressed={uns} onClick={() => setUns(!uns)}>Unsigned</button>
        <span className={s.grow} /><span className={s.tiny}>Worst first. Counts are findings, not images.</span>
      </div>
      {rows.length === 0 ? <Empty title="No image matches">{uns && view.rows.every(r => r.sig === "not_checked") ? "No signature has been checked yet, so this is not a sign that everything is signed. Clear the filter to see the images." : "Clear a filter to see the rest."}</Empty> : (
        <div className={s.tablewrap}>
          <table className={s.tbl}>
            <thead><tr><th>Image and tags</th><th className={s.hm}>Where it runs</th>{KEYS.map(k => <th key={k} className={i.num}>{k[0].toUpperCase() + k.slice(1)}</th>)}<th className={`${i.num} ${s.hm}`}>Fix exists</th><th className={s.hm}>Signed</th><th className={s.hm}>Provenance</th><th className={s.hm}>Last scanned</th></tr></thead>
            <tbody>
              {rows.map(r => (
                <tr key={r.id} onClick={() => onOpen(r.id)}>
                  <td><div className={i.imgn}><button className={s.link} onClick={e => { e.stopPropagation(); onOpen(r.id); }}><b>{r.image}</b></button><small>{r.digest}</small><span className={s.nr}>{where(r)} <span className={`okx-badge okx-badge--${SIGNATURE[r.sig][0]}`}>{r.sig === "not_checked" ? "Signature not checked" : SIGNATURE[r.sig][1]}</span></span></div></td>
                  <td className={s.hm}>{where(r)}</td>
                  {KEYS.map(k => <Num key={k} n={r.counts ? r.counts[k] : null} k={k} />)}
                  <td className={`${i.num} ${s.hm}`}>{r.counts ? `${r.fixable} of ${total(r)}` : <span className={i.dim}>-</span>}</td>
                  <td className={s.hm}><SigBadge v={r.sig} /></td>
                  <td className={`${s.hm} ${i.dim}`}>{r.provenance}</td>
                  <td className={`${s.hm} ${s.age}`}>{r.scanned ?? <span className={i.dim}>Not scanned yet</span>}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </>
  );
}
