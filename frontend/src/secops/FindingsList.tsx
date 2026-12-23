import { useMemo } from "react";
import { failure } from "../api/http";
import { toFinding } from "./api";
import { useFindings, useRepos } from "./api";
import { useClusters } from "./clusters/api";
import { SEVERITIES, type Finding } from "./model";
import { Empty, Head, Sev, plain } from "./parts";
import s from "./Secops.module.css";

export const STATUSES = ["open", "accepted", "fixed", "gone"] as const;
type Status = (typeof STATUSES)[number];
/** The areas by the words of the menu; Pipelines holds both the setup and the runs. */
const AREAS: [string, string, string[]][] = [
  ["pipelines", "Pipelines", ["cicd", "runs"]], ["dockerfile", "Dockerfiles", ["dockerfile"]], ["platform", "Repository settings", ["platform"]],
  ["code", "Code", ["code"]], ["images", "Images", ["images"]], ["clusters", "Clusters", ["clusters"]], ["exposure", "Exposure", ["exposure"]],
  ["identity", "Identity", ["identity"]], ["siem", "SIEM", ["siem"]], ["detections", "Detections", ["detections"]],
];
const COLUMN: Record<Status, string> = { open: "Open for", accepted: "Accepted until", fixed: "Fixed on", gone: "Closed on" };
const day = (iso: string | null | undefined) => (iso ? new Date(iso).toLocaleDateString("en-GB", { day: "numeric", month: "short", year: "numeric" }) : "");

const write = (p: URLSearchParams, replace = false) => {
  const q = p.toString(), to = `#/secops/findings${q ? `?${q}` : ""}`;
  if (replace) location.replace(to); else location.hash = to; // typing never adds a step to the way back
};
const set = (p: URLSearchParams, key: string, value: string) => { const n = new URLSearchParams(p); if (value) n.set(key, value); else n.delete(key); write(n, key === "q"); };

const text = (f: Finding) => [f.title, f.repo, f.spot, f.path, f.also?.rule].join(" ").toLowerCase();

/** Findings with every filter in one row, all kept in the address so a link or the way back keeps them. */
export function AllFindings({ poll, params }: { poll: boolean; params: URLSearchParams }) {
  const status = (STATUSES.find(x => x === params.get("status")) ?? "open") as Status;
  const severity = SEVERITIES.find(x => x === params.get("severity"));
  const q = params.get("q") ?? "", area = params.get("area") ?? "", repo = params.get("repo") ?? "", owner = params.get("owner") ?? "";
  const res = useFindings(status, poll);
  const repos = useRepos(false).data;
  const unread = (res.data?.partial?.length ?? 0) > 0 || (!!repos && repos.every(r => r.unread)); // a place not read, or nothing read at all
  const names = new Map(useClusters().data?.clusters?.map(c => [c.id, c.name]));
  const all = useMemo(() => (res.data?.findings ?? []).map(f => toFinding(f, Date.now(), names)), [res.data]); // eslint-disable-line react-hooks/exhaustive-deps
  const wanted = AREAS.find(a => a[0] === area)?.[2];
  const rows = all.filter(f => (!severity || f.severity === severity) && (!wanted || (f.area && wanted.includes(f.area))) && (!repo || f.repo === repo)
    && (!owner || (owner === "none" ? !f.owner : f.owner === owner)) && (!q || text(f).includes(q.toLowerCase())));
  const places = [...new Set(all.map(f => f.repo).filter(Boolean))].sort();
  const owners = [...new Set(all.map(f => f.owner).filter((x): x is string => !!x))].sort();
  const hidden = all.some(f => f.namesHidden);
  const filtered = !!(q || severity || area || repo || owner) ;
  return (
    <>
      <Head title="Findings">Everything Security found, worst first.</Head>
      <form className={s.filters} role="search" aria-label="Filter findings" onSubmit={e => e.preventDefault()}>
        <input className="okx-input" type="search" aria-label="Search findings" placeholder="Search title, place, repo or rule" value={q} onChange={e => set(params, "q", e.target.value)} />
        <select className="okx-select" aria-label="Severity" value={severity ?? ""} onChange={e => set(params, "severity", e.target.value)}>
          <option value="">Any severity</option>{SEVERITIES.map(k => <option key={k} value={k}>{k[0].toUpperCase() + k.slice(1)}</option>)}
        </select>
        <select className="okx-select" aria-label="Status" value={status} onChange={e => set(params, "status", e.target.value === "open" ? "" : e.target.value)}>
          {STATUSES.map(x => <option key={x} value={x}>{x[0].toUpperCase() + x.slice(1)}</option>)}
        </select>
        <select className="okx-select" aria-label="Area" value={area} onChange={e => set(params, "area", e.target.value)}>
          <option value="">Any area</option>{AREAS.map(a => <option key={a[0]} value={a[0]}>{a[1]}</option>)}
        </select>
        <select className="okx-select" aria-label="Repo or cluster" value={repo} onChange={e => set(params, "repo", e.target.value)}>
          <option value="">Any repo or cluster</option>{places.map(p => <option key={p} value={p}>{p}</option>)}
          {repo && !places.includes(repo) && <option value={repo}>{repo}</option>}
        </select>
        {hidden ? <span className={s.tiny} role="note">Owners: hidden for Viewers</span> : (
          <select className="okx-select" aria-label="Owner" value={owner} onChange={e => set(params, "owner", e.target.value)}>
            <option value="">Any owner</option><option value="none">No owner</option>{owners.map(o => <option key={o} value={o}>{o}</option>)}
            {owner && owner !== "none" && !owners.includes(owner) && <option value={owner}>{owner}</option>}
          </select>
        )}
        <span className={s.count} role="status">{res.data ? `${rows.length} of ${all.length}` : ""}</span>
        {filtered && <button type="button" className="okx-btn okx-btn--sm" onClick={() => write(new URLSearchParams(status === "open" ? "" : `status=${status}`))}>Clear filters</button>}
      </form>
      {res.error ? <Empty title="Security did not answer">{failure(res.error)}</Empty>
        : res.isPending ? <p role="status" className={s.tiny}>Loading...</p>
        : rows.length ? <FindingsTable findings={rows} status={status} onOpen={id => (location.hash = `#/secops/finding/${id}`)} />
        : all.length === 0 ? <Empty title={status === "open" ? (unread ? "Not read yet" : "Nothing found") : `No ${status} findings`}>{status !== "open" ? "Nothing is in this state." : unread ? "Not everything was read yet, so this is not a clean result. See the places that were not read on the overview." : "The last scan found no open finding in what it read."}</Empty>
        : <Empty title="Nothing for these filters">{all.length} {status} finding{all.length === 1 ? " exists" : "s exist"}, but none match. <button className="okx-btn okx-btn--sm" onClick={() => write(new URLSearchParams(status === "open" ? "" : `status=${status}`))}>Clear filters</button></Empty>}
      {res.data?.truncated && <p className={s.tiny}>Only the first 2000 are shown.</p>}
    </>
  );
}

/** The dense table: worst first, a row opens the finding. At phone width a row stacks. */
export function FindingsTable({ findings, onOpen, status = "open" }: { findings: Finding[]; onOpen: (id: string) => void; status?: Status }) {
  const worst = [...findings].sort((a, b) => SEVERITIES.indexOf(a.severity) - SEVERITIES.indexOf(b.severity));
  return (
    <div className={s.tablewrap}>
      <table className={`${s.tbl} ${s.stack}`}>
        <thead><tr><th>Severity</th><th>Finding</th><th>Where</th><th>Owner</th><th>{COLUMN[status]}</th></tr></thead>
        <tbody>
          {worst.map(f => (
            <tr key={f.id} onClick={() => onOpen(f.id)}>
              <td><Sev v={f.severity} /></td>
              <td>
                <a className={s.link} href={`#/secops/finding/${f.id}`} onClick={e => e.stopPropagation()}>{plain(f.title)}</a>
                {f.also && <span className={s.also}>Also found by {f.also.tool} ({f.also.rule}), rated {f.also.severity[0].toUpperCase() + f.also.severity.slice(1)}</span>}
              </td>
              <td><b className={s.wh}>{f.repo}</b>{f.spot && <span className={s.file}>{f.spot}</span>}</td>
              <td className={s.own}>{f.namesHidden ? <span className={s.faint}>Hidden for Viewers</span> : f.owner ?? <span className={s.faint}>No owner</span>}{f.owner && f.due && !f.namesHidden && <span className={s.file}>Due {day(f.due)}</span>}</td>
              <td className={s.age}>{status === "open" ? f.openFor : day(f.ends) || "-"}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
