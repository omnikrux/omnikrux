import { useState } from "react";
import { Empty, Head } from "../parts";
import s from "../Secops.module.css";
import i from "./Images.module.css";
import type { Hit, SearchView } from "./model";

const KIND: Record<Hit["kind"], string> = { cluster: "Running in clusters", registry: "Registry images, not deployed", repo: "Repos, lockfiles and SBOMs" };
const TRY = ["openssl 3.0.7", "log4j-core <2.17.1", "lodash"];

type Props = { query: string; result: SearchView | null; loading: boolean; error: string | null; onSearch: (q: string) => void; onImage: (id: string) => void };

/** "Where is it running?": a package, with or without a version, across clusters, registries and repos. */
export function WherePage({ query, result, loading, error, onSearch, onImage }: Props) {
  const [q, setQ] = useState(query);
  const go = (v: string) => { setQ(v); if (v.trim()) onSearch(v.trim()); };
  return (
    <>
      <Head title="Where is it running?">Find a package, with or without a version, across clusters, registries and repos.</Head>
      <form className={i.where} onSubmit={e => { e.preventDefault(); go(q); }}>
        <input className="okx-input" value={q} onChange={e => setQ(e.target.value)} placeholder="openssl 3.0.7" aria-label="Package and version" autoComplete="off" />
        <button className="okx-btn okx-btn--primary" disabled={!q.trim()}>Search</button>
      </form>
      <div className={i.try}><span className={s.tiny} style={{ margin: 0 }}>Try</span>{TRY.map(t => <button key={t} className={i.chip} onClick={() => go(t)}>{t}</button>)}</div>
      {error ? <p className={s.err} role="alert">{error}</p> : loading ? <p role="status" className={s.tiny}>Searching...</p> : !query || !result ? (
        <div style={{ marginTop: 14 }}><Empty title="Type a package">Add a version to narrow it, for example openssl 3.0.7 or log4j-core &lt;2.17.1. It looks in running images, registry images, lockfiles and SBOMs.</Empty></div>
      ) : result.hits.length === 0 ? (
        <Empty title={`No match for ${query}`}>Nothing found in {result.read}.{result.notChecked.length > 0 && ` Not checked: ${result.notChecked.join(", ")}.`}</Empty>
      ) : (
        <>
          <p className={s.tiny}>{result.hits.length} {result.hits.length === 1 ? "match" : "matches"}.{result.notChecked.length > 0 && ` Not checked: ${result.notChecked.join(", ")}.`}</p>
          {(Object.keys(KIND) as Hit["kind"][]).map(k => {
            const g = result.hits.filter(h => h.kind === k);
            return (
              <div key={k}>
                <div className={i.group}>{KIND[k]}, {g.length}</div>
                {g.length === 0 ? <p className={s.tiny}>No match here.</p> : (
                  <div className={s.tablewrap}><table className={s.tbl}>
                    <thead><tr><th>Where</th><th>{k === "repo" ? "File" : "Image"}</th><th>Package</th><th>Version found</th></tr></thead>
                    <tbody>{g.map((h, n) => (
                      <tr key={n} tabIndex={h.imageId ? 0 : undefined} style={h.imageId ? undefined : { cursor: "default" }}
                        onClick={() => h.imageId && onImage(h.imageId)} onKeyDown={e => { if (e.key === "Enter" && h.imageId) onImage(h.imageId); }}>
                        <td>{h.where}</td><td className={s.file}>{h.detail}</td><td>{h.package}</td><td className={i.mono}>{h.version}</td></tr>
                    ))}</tbody></table></div>
                )}
              </div>
            );
          })}
        </>
      )}
    </>
  );
}
