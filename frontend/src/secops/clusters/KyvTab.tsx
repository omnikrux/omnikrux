import { useState } from "react";
import s from "../Secops.module.css";
import i from "../images/Images.module.css";
import c from "./Clusters.module.css";
import type { KyvSuggestion, KyvView } from "./model";

const STATE = { on: "On", audit: "Audit", pr: "PR open", merged: "PR merged", off: "" } as const;

/** Suggested policies, each tried against the repo manifests and the live resources before anything is turned on. */
export function KyvTab({ view, canTurnOn, onTurnOn }: { view: KyvView; canTurnOn: boolean; onTurnOn: (item: KyvSuggestion) => void }) {
  const [open, setOpen] = useState<string | null>(null);
  return (
    <>
      {view.clusterNote && <p className={c.note}>{view.clusterNote}</p>}
      {view.items.map(k => {
        const n = k.failing?.length ?? null;
        return (
          <div className={c.kc} key={k.id}>
            <button className={c.head} aria-expanded={open === k.id} aria-controls={open === k.id ? `kd-${k.id}` : undefined} onClick={() => setOpen(open === k.id ? null : k.id)}>
              <span><span className={c.nm}>{k.name}</span><span className={c.ds}>{k.why}</span></span>
              <span className={i.dim}>{STATE[k.state]}{k.stateWhere ? `: ${k.stateWhere}` : ""}</span>
              <span className={c.wf} data-z={n === 0 ? "" : undefined} data-n={n === null ? "" : undefined}>{n === null ? "Not tried" : `would fail: ${n}`}</span>
            </button>
            {open === k.id && (
              <div className={c.kd} id={`kd-${k.id}`}>
                {k.note && <p className={c.note} style={{ margin: 0 }}>Dry run not done: {k.note}</p>}
                {n === 0 && <p className={s.tiny} style={{ margin: 0 }}>Nothing the dry run read would fail this policy.</p>}
                {n ? <ul>{k.failing!.map(r => <li key={`${r.source}${r.where}`}><span className={c.pill} data-s={r.source}>{r.source === "live" ? "Live" : "Repo"}</span><span className={c.loc}>{r.where}</span></li>)}</ul> : null}
              </div>
            )}
            <div className={c.kact}>
              {k.pr ? <a className="okx-btn okx-btn--sm" href={/^https:\/\//.test(k.pr.url) ? k.pr.url : undefined} target="_blank" rel="noreferrer">Pull request {k.pr.number} is {k.state === "merged" ? "merged" : "open"}</a>
                : k.state === "off" ? <button className="okx-btn okx-btn--sm okx-btn--primary" disabled={!canTurnOn || view.repos.length === 0} title={view.repos.length === 0 ? "Connect a code platform first" : undefined} onClick={() => onTurnOn(k)}>Turn on</button> : null}
            </div>
          </div>
        );
      })}
    </>
  );
}
