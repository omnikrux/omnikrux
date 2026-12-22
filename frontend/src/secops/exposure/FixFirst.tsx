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

const row = (f: FixItem, loaded: boolean, fx: ReactNode, names?: Map<string, string>) => {
  const place = f.place && placeName(f.place, names ?? new Map());
  return (
  <>
    <Sev v={f.severity} />
    <span><span className={e.t}>{f.title}</span><span className={`${e.sub} ${e.mono}`}>{place ?? f.repo?.full_name ?? ""}{f.path && !f.check?.startsWith("det.") ? `${place || f.repo ? ", " : ""}${f.path}${f.line ? `:${f.line}` : ""}` : ""}</span></span>
    <span className={e.chips}>{whyChips(f, loaded)}{f.reason && !f.why.length && <span className={e.sub}>{f.reason}</span>}</span>
    <span className={c.fx}>{fx}</span>
  </>
  );
};

/** Overview's top block: the few findings that matter most, each opens to the fix. */
export function FixFirst({ data, read, canFix, busy, error, detail, onExpand, onOpenFix, names }: Props) {
  const [open, setOpen] = useState<string | null>(null);
  const line = exploitLine(data.exploit_data);
  const toggle = (id: string) => { const n = open === id ? null : id; setOpen(n); onExpand(n); };
  return (
    <section className={e.fh} aria-label="Fix first">
      <div className={e.hd}><h3>Fix first</h3>
        <span>{data.items.length ? (line.ok ? "Reachable from the internet and known exploited, then exposed admin ports, then sign in problems." : "Sorted by severity.") : line.ok ? `Nothing reachable and exploited found. ${read}` : `Nothing found in what was read. ${read}`}</span></div>
      {data.items.length > 0 && (
        <div role="list">
          <div className={e.fcols} aria-hidden="true"><span>Severity</span><span>What and where</span><span>Why first</span><span style={{ textAlign: "right" }}>Fix</span></div>
          {data.items.map(f => (
            <div className={e.item} role="listitem" key={f.id}>
              {f.check?.startsWith("cloud.") ? <a className={e.frow} href="#/infra">{row(f, line.ok, "In Cloud", names)}</a> : <button className={e.frow} aria-expanded={open === f.id} aria-controls={open === f.id ? `d-${f.id}` : undefined} onClick={() => toggle(f.id)}>{row(f, line.ok, f.fixable ? <b>Open PR</b> : "Steps", names)}</button>}
              {open === f.id && <FixDetail id={f.id} d={detail(f.id)} fixable={f.fixable} canFix={canFix} busy={busy} onOpenFix={onOpenFix} />}
            </div>
          ))}
        </div>
      )}
      {error && <p className={s.err} role="alert" style={{ padding: "0 12px" }}>{error}</p>}
      <div className={e.xl} role="status">{line.ok ? `Exploit data: ${line.text}` : line.text}</div>
    </section>
  );
}
