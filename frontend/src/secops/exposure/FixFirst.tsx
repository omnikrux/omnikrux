import { useState, type ReactNode } from "react";
import type { ClusterDetail } from "../clusters/model";
import { FixDetail } from "../clusters/ClustersPage";
import { placeName } from "../api";
import { Sev } from "../parts";
import s from "../Secops.module.css";
import c from "../clusters/Clusters.module.css";
import e from "./Exposure.module.css";
import { exploitLine, type FixFirstApi, type FixItem } from "./api";
import { Chip, pct } from "./parts";

type Props = {
  data: FixFirstApi; read: string; canFix: boolean; busy: boolean; error: string | null;
  detail: (id: string) => ClusterDetail | null; onExpand: (id: string | null) => void; onOpenFix: (id: string) => void; names?: Map<string, string>;
};

/** The chips that say why a finding is first. EPSS and Known exploited only show while exploit data is loaded. */
export function whyChips(f: FixItem, loaded: boolean) {
  const w = new Set(f.why);
  return [
    w.has("internet_facing") && <Chip key="i" k="inet">Internet facing</Chip>,
    w.has("may_be_reachable") && <Chip key="m" k="may">May be reachable</Chip>,
    loaded && w.has("known_exploited") && <Chip key="k" k="kev">Known exploited</Chip>,
    loaded && w.has("epss") && f.epss !== null && <Chip key="e" k="epss">{pct(f.epss)}</Chip>,
    w.has("admin_port") && <Chip key="a" k="adm">Admin port</Chip>,
    w.has("public_database") && <Chip key="d" k="adm">Public database</Chip>,
    w.has("open_api") && <Chip key="o" k="adm">Open Kubernetes API</Chip>,
    w.has("identity") && <Chip key="y" k="idb">Identity</Chip>,
  ];
}

/** What a grouped row says under its title: the cluster, then its namespaces. */
const groupLine = (g: FixItem[], names?: Map<string, string>) => {
  if (g[0].check?.startsWith("code.") || g[0].check?.startsWith("docker.")) return g[0].repo?.full_name ?? "A repo that is gone";
  const spots = g.map(f => f.place ?? "");
  const detection = spots[0].includes(", ");
  const cl = detection ? spots[0].split(", ")[0] : spots[0].split("/")[0];
  const ns = [...new Set(spots.map(p => (detection ? p.split(", ")[1]?.split(" / ")[0] : p.split("/")[1]) ?? ""))].filter(Boolean);
  return `${(!detection && names?.get(cl)) || cl}${ns.length ? `, ${ns.length === 1 ? ns[0] : `${ns.length} namespaces`}` : ""}`;
};
const noun = (g: FixItem[]) => (g[0].check?.startsWith("code.") || g[0].check?.startsWith("docker.") ? "files" : g.every(f => f.place?.split("/")[2] === "Pod") ? "pods" : "places");

const row = (f: FixItem, loaded: boolean, fx: ReactNode, names?: Map<string, string>, title = f.title, line?: string) => {
  const place = line ?? (f.place && placeName(f.place, names ?? new Map()));
  return (
  <>
    <Sev v={f.severity} />
    <span><span className={e.t}>{title}</span><span className={`${e.sub} ${line ? "" : e.mono}`}>{place ?? f.repo?.full_name ?? ""}{f.path && !line && !/^(det|exposure)\./.test(f.check ?? "") ? `${place || f.repo ? ", " : ""}${f.path}${f.line ? `:${f.line}` : ""}` : ""}</span></span>
    <span className={e.chips}>{whyChips(f, loaded)}{f.reason && !f.why.length && <span className={e.rs}>{f.reason}</span>}</span>
    <span className={c.fx}>{fx}</span>
  </>
  );
};

/** Overview's top block: the few findings that matter most, each opens to the fix. */
export function FixFirst({ data, read, canFix, busy, error, detail, onExpand, onOpenFix, names }: Props) {
  const [open, setOpen] = useState<string | null>(null);
  const [openGroup, setGroup] = useState<string | null>(null);
  const line = exploitLine(data.exploit_data);
  const toggle = (id: string) => { const n = open === id ? null : id; setOpen(n); onExpand(n); };
  return (
    <section className={e.fh} aria-label="Fix first">
      <div className={e.hd}><h3>Fix first</h3>
        <span>{data.items.length ? (line.ok ? "Reachable from the internet and known exploited first, then exposed admin ports, sign in problems and the rest by severity, then due date." : "Worst severity first, then due date.") : line.ok ? `Nothing reachable and exploited found. ${read}` : `Nothing found in what was read. ${read}`}</span></div>
      {data.items.length > 0 && (
        <div role="list">
          <div className={e.fcols} aria-hidden="true"><span>Severity</span><span>What and where</span><span>Why first</span><span style={{ textAlign: "right" }}>Fix</span></div>
          {data.items.map(f => {
            const g = f.members ?? [f];
            const one = (m: FixItem, nested = false) => (
              <div className={nested ? e.member : e.item} role="listitem" key={m.id}>
                {m.check?.startsWith("cloud.") ? <a className={e.frow} href="#/infra">{row(m, line.ok, "In Cloud", names)}</a> : <button className={e.frow} aria-expanded={open === m.id} aria-controls={open === m.id ? `d-${m.id}` : undefined} onClick={() => toggle(m.id)}>{row(m, line.ok, "Steps", names, m.title)}</button>}
                {open === m.id && <FixDetail id={m.id} d={detail(m.id)} fixable={m.fixable} canFix={canFix} busy={busy} onOpenFix={onOpenFix} />}
              </div>
            );
            if (g.length === 1) return one(f);
            const all = openGroup === f.id;
            return (
              <div className={e.item} role="listitem" key={f.id}>
                <button className={e.frow} aria-expanded={all} onClick={() => setGroup(all ? null : f.id)}>{row(f, line.ok, `${all ? "Hide" : "Show"} ${g.length}`, names, `${f.title}, ${noun(g) === "files" ? "in " : ""}${g.length} ${noun(g)}`, groupLine(g, names))}</button>
                {all && <div role="list" aria-label={`${f.title}, every one`}>{g.map(m => one(m, true))}</div>}
              </div>
            );
          })}
        </div>
      )}
      {error && <p className={s.err} role="alert" style={{ padding: "0 12px" }}>{error}</p>}
      <div className={e.xl} role="status">{line.ok ? `Exploit data: ${line.text}` : line.text}</div>
    </section>
  );
}
