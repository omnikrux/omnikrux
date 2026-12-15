import { Sev } from "../parts";
import s from "../Secops.module.css";
import i from "./Images.module.css";
import { SigBadge } from "./ImagesPage";
import type { ImageDetail } from "./model";

type Props = { d: ImageDetail; canFix: boolean; busy: boolean; error: string | null; onBack: () => void; onOpenFix: (findingId: string) => void; onFind: () => void };

/** One image: the fix first, then every vulnerability, signature, and where it runs. */
export function ImagePage({ d, canFix, busy, error, onBack, onOpenFix, onFind }: Props) {
  const c = d.counts;
  const name = d.image.split("/").slice(1).join("/");
  const f = d.fix;
  return (
    <>
      <nav className={s.crumb} aria-label="Breadcrumb"><button onClick={onBack}>&lsaquo; Images</button><span>/</span><span>{name}</span></nav>
      <div className={s.pg}>
        <div>
          <SigBadge v={d.sig} />
          <h2 style={{ overflowWrap: "anywhere" }}>{name}</h2>
          <p className={s.file}>{d.image.split("/")[0]}, {d.digest}</p>
          <div className={i.kpis} role="group" aria-label="Vulnerabilities">
            {(["critical", "high", "medium", "low"] as const).map(k => <div key={k}><b>{c ? c[k] : "..."}</b>{k[0].toUpperCase() + k.slice(1)}</div>)}
            <div><b>{c ? `${d.fixable} of ${d.vulnTotal}` : "..."}</b>Have a fix</div>
          </div>
          {f && (
            <section>
              <h3>The fix</h3>
              <div className={i.fix} data-none={f.edits.length ? undefined : ""}>
                <h4>{f.title}</h4>
                {f.note && <p className={s.tiny} style={{ margin: 0 }}>{f.note}</p>}
                {f.edits.map((e, n) => (
                  <div key={n}>
                    <p className={s.fpath}>{e.repo}, {e.path}</p>
                    <div className={s.ba}><div><h4>Now</h4><pre className={s.code} data-k="old">{e.old}</pre></div><div><h4>After the fix</h4><pre className={s.code} data-k="new">{e.new}</pre></div></div>
                  </div>
                ))}
                {f.edits.length === 0 && <ol className={s.steps}>{f.steps.map(t => <li key={t}>{t}</li>)}</ol>}
                {f.pr ? <a className="okx-btn" href={/^https:\/\//.test(f.pr.url) ? f.pr.url : undefined} target="_blank" rel="noreferrer">Pull request {f.pr.number} is open</a>
                  : f.edits.length > 0 && f.findingId ? <div><button className="okx-btn okx-btn--primary" disabled={!canFix || busy} onClick={() => onOpenFix(f.findingId!)}>{busy ? "Opening pull request..." : "Open fix PR"}</button>
                    <p className={s.tiny}>{canFix ? "Opens one pull request per repo with only the image line changed. Nothing is merged." : "Operators can open fix pull requests."}</p></div>
                    : <p className={s.tiny}>There is no pull request to open for this one.</p>}
                {error && <p className={s.err} role="alert">{error}</p>}
              </div>
            </section>
          )}
          <section>
            <h3>Vulnerabilities</h3>
            {d.vulns.length === 0 ? <p>{c ? "No vulnerability was listed." : "The scan is still running."}</p> : (
              <div className={s.tablewrap}>
                <table className={s.tbl}>
                  <thead><tr><th>CVE</th><th>Package</th><th>Installed</th><th>Fixed in</th><th>Severity</th></tr></thead>
                  <tbody>{d.vulns.map(v => <tr key={`${v.id}-${v.package}-${v.installed}`}><td className={i.mono}>{v.id}</td><td>{v.package}</td><td className={i.mono}>{v.installed}</td>
                    <td className={`${i.mono} ${v.fixed ? i.ok : ""}`}>{v.fixed ?? "none yet"}</td><td><Sev v={v.severity} /></td></tr>)}</tbody>
                </table>
              </div>
            )}
            <p className={s.tiny}>Showing {d.vulns.length} of {d.vulnTotal}, worst first.</p>
          </section>
          <section>
            <h3>Signature and provenance</h3>
            {d.signature ? (
              <dl className={i.kvl}><dt>Signed by</dt><dd className={i.mono}>{d.signature.signer}</dd><dt>Issuer</dt><dd className={i.mono}>{d.signature.issuer}</dd><dt>Signed at</dt><dd>{d.signature.signedAt}</dd><dt>Transparency log</dt><dd>{d.signature.log}</dd><dt>Provenance</dt><dd>{d.signature.provenance}</dd></dl>
            ) : <div className={s.empty}><b>{d.sig === "not_checked" ? "The signature was not checked" : "This image is not signed"}</b>{d.sigNote}</div>}
          </section>
          <section>
            <h3>Where it runs</h3>
            {d.runs.length === 0 ? <p>No cluster runs this tag. It is in {d.registry}.</p> : (
              <table className={s.tbl}><thead><tr><th>Cluster</th><th>Namespace</th><th>Workload</th></tr></thead>
                <tbody>{d.runs.map(r => <tr key={`${r.cluster}/${r.namespace}/${r.workload}`}><td>{r.cluster}</td><td>{r.namespace}</td><td>{r.workload}</td></tr>)}</tbody></table>
            )}
          </section>
        </div>
        <aside className={s.rail2} aria-label="Actions">
          <div className={s.box}>
            <h3>This image</h3>
            <div className={s.kv}><span>Runs in</span><b>{d.clusters.length} {d.clusters.length === 1 ? "cluster" : "clusters"}</b></div>
            <div className={s.kv}><span>Last scanned</span><span>{d.scanned ?? "Scanning now"}</span></div>
            <div className={s.kv}><span>Scanner</span><span>{d.scanner}</span></div>
          </div>
          <div className={s.box}>
            <h3>SBOM</h3>
            <p className={s.tiny}>Every package in this image, as CycloneDX.</p>
            <a className="okx-btn" href={d.sbomUrl} download>Download SBOM</a>
          </div>
          <button className="okx-btn" onClick={onFind}>Find a package everywhere</button>
        </aside>
      </div>
    </>
  );
}
