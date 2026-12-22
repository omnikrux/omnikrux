import { SEVERITIES, type RepoScore } from "./model";
import { Empty, Head, Score } from "./parts";
import s from "./Secops.module.css";

export function Repositories({ repos, failed }: { repos: RepoScore[]; failed?: string | null }) {
  return (
    <>
      <Head title="Repositories">Score is 0 to 100. Each open finding lowers it by its severity.</Head>
      {failed && <p className={s.err} role="alert">The last scan failed. {failed} Press Scan now to try again.</p>}
      {repos.length === 0 && !failed && <Empty title="No repositories read yet">Repos show up here after the first scan.</Empty>}
      <div className={s.cards3}>
        {repos.map(r => (
          <a className={`${s.card} ${s.repoCard}`} key={r.id} href={`#/secops/findings?repo=${encodeURIComponent(r.name)}`}>
            <div className={s.head}>
              <span className={s.plat}>{r.platform[0]}</span>
              <div className={s.rname}><b title={r.name}>{r.name}</b><small>{r.platform}</small></div>
              {r.unread ? <span className={s.faint}>No score</span> : <span style={{ marginLeft: "auto", fontSize: 20 }}><Score n={r.score} /></span>}
            </div>
            <div className={s.chips}>
              {r.unread === "nothing" && <span className={s.tiny} style={{ margin: 0 }}>Nothing to check here: no Dockerfile, pipeline or Kubernetes file.</span>}
              {r.unread === "unreadable" && <span className={s.tiny} style={{ margin: 0 }}>Could not be read. The next scan tries again.</span>}
              {r.unread === "never" && <span className={s.tiny} style={{ margin: 0 }}>Not read yet.</span>}
              {!r.unread && SEVERITIES.filter(k => r.counts[k]).map(k => <span key={k} className={s.sev} data-s={k}><i />{r.counts[k]} {k}</span>)}
              {!r.unread && SEVERITIES.every(k => !r.counts[k]) && !r.partly && <span className="okx-badge okx-badge--success">No open findings</span>}
              {!r.unread && r.partly && <span className="okx-badge okx-badge--warning">Partly checked</span>}
            </div>
          </a>
        ))}
      </div>
    </>
  );
}
