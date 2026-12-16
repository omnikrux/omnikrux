import { useState } from "react";
import s from "../Secops.module.css";
import { Empty } from "../parts";
import { ago, clock, useAlerts, type Host, type Hosts as HostsData, type Status } from "./api";
import i from "./Siem.module.css";

type Filter = "all" | "high" | "covered" | "disconnected" | "no_agent";
const FILTERS: [Filter, string][] = [["all", "All machines"], ["high", "Level 12 and up"], ["covered", "Covered"], ["disconnected", "Agent not active"], ["no_agent", "No agent"]];
const hot = (h: Host) => h.alerts_24h.critical + h.alerts_24h.high;
const match = (h: Host, f: Filter) => f === "all" || (f === "high" ? hot(h) > 0 : h.coverage === f);
const COV = { covered: "Covered", no_agent: "No agent", disconnected: "Not active" } as const;

function Alerts({ k }: { k: string }) {
  const a = useAlerts(k);
  if (a.isPending) return <p className={s.tiny}>Reading alerts</p>;
  if (a.error) return <p className={s.err} role="alert">Alerts could not be read.</p>;
  if (!a.data.items.length) return <p className={s.tiny}>No alerts from this machine in the last 24 hours.</p>;
  return (
    <table className={s.tbl}><caption className={s.lbl}>Latest alerts from this machine</caption>
      <thead><tr><th>Time</th><th>Level</th><th>Rule</th><th>Where</th></tr></thead>
      <tbody>{a.data.items.map(x => <tr key={x.id}><td>{clock(x.timestamp)}</td><td>{x.level}</td><td>{x.rule_id} {x.description}</td><td>{x.location ?? x.agent}</td></tr>)}</tbody></table>
  );
}

function Row({ h, open, onOpen, ticked, onTick, admin, onInstall }: { h: Host; open: boolean; onOpen: () => void; ticked: boolean; onTick: () => void; admin: boolean; onInstall: () => void }) {
  const l = h.alerts_24h, can = h.coverage === "no_agent" && h.one_click;
  return (
    <li className={i.hrow} data-cov={h.coverage}>
      <div className={i.hline}>
        {can ? <input type="checkbox" aria-label={`Select ${h.name}`} checked={ticked} onChange={onTick} /> : <span />}
        <button className={i.hname} aria-expanded={open} onClick={onOpen}><b>{h.name}</b><small>{h.provider} {h.place}{h.os ? `, ${h.os}` : ""}</small></button>
        <span className={i.cov}>{COV[h.coverage]}{h.agent?.version ? <small> {h.agent.version}</small> : null}</span>
        <span className={i.lv} aria-label={`Alerts in 24 hours: ${hot(h)} level 12 and up, ${l.medium} level 7 to 11, ${l.low} level 0 to 6`}><b data-hot={hot(h) > 0}>{hot(h)}</b><b>{l.medium}</b><b>{l.low}</b></span>
        <span className={i.fnd}>{h.findings ? `${h.findings} ${h.findings === 1 ? "finding" : "findings"}` : "None"}</span>
      </div>
      {open && (
        <div className={i.det}>
          {h.agent ? <Alerts k={h.key} /> : <p className={s.tiny}>No agent, so no alerts are read from this machine.</p>}
          {h.findings > 0 && <p className={s.tiny}><a href="#/secops/findings">Open in Findings</a></p>}
          {h.coverage !== "covered" && (
            <div>
              {can && <button className="okx-btn okx-btn--sm" disabled={!admin} title={admin ? undefined : "Only an Admin installs agents"} onClick={onInstall}>Install agent</button>}
              {!can && h.why_not && <p className={i.note}>{h.why_not}</p>}
              {h.coverage === "disconnected" && <p className={s.tiny}>Last seen {ago(h.agent?.last_seen ?? null)}.</p>}
            </div>
          )}
        </div>
      )}
    </li>
  );
}

export function HostsView({ data, status, admin, onInstall, onNodes }: { data: HostsData; status: Status; admin: boolean; onInstall: (ids: string[]) => void; onNodes: (cluster: string) => void }) {
  const [f, setF] = useState<Filter>("all"), [prov, setProv] = useState(""), [open, setOpen] = useState<string | null>(null), [ticks, setTicks] = useState<string[]>([]);
  const cov = status.coverage ?? { machines: data.items.length, covered: 0, no_agent: 0, disconnected: 0 };
  const providers = [...new Set(data.items.map(h => h.provider))];
  const shown = data.items.filter(h => match(h, f) && (!prov || h.provider === prov));
  const bulk = data.items.filter(h => h.coverage === "no_agent" && h.one_click);
  const install = (ids: string[]) => { setTicks([]); onInstall(ids); };
  const tick = (k: string) => setTicks(t => (t.includes(k) ? t.filter(x => x !== k) : [...t, k]));
  const groups = new Map<string, Host[]>();
  for (const h of shown) { const g = h.kind === "agent" ? "unmatched" : h.kind === "node" && h.cluster_id ? `cluster:${h.cluster_id}` : ""; groups.set(g, [...(groups.get(g) ?? []), h]); }
  if (!data.items.length) return <Empty title="No machines found">Add a cloud account or a cluster, then read again.</Empty>;
  const tiles: [Filter, string, number][] = [["all", "Machines", cov.machines], ["covered", "Covered", cov.covered], ["no_agent", "No agent", cov.no_agent], ["disconnected", "Disconnected", cov.disconnected]];
  const row = (h: Host) => <Row key={h.key} h={h} open={open === h.key} onOpen={() => setOpen(open === h.key ? null : h.key)} ticked={ticks.includes(h.key)} onTick={() => tick(h.key)} admin={admin} onInstall={() => install([h.key])} />;
  return (
    <>
      <div className={i.tiles}>{tiles.map(([k, l, n]) => <button key={k} className={i.tile} aria-pressed={f === k} onClick={() => setF(k)}><b>{n}</b>{l}</button>)}</div>
      <div className={i.chips} role="group" aria-label="Filter">
        {FILTERS.map(([k, l]) => <button key={k} className={i.chip} aria-pressed={f === k} onClick={() => setF(k)}>{l}</button>)}
        <select className="okx-select" aria-label="Provider" value={prov} onChange={e => setProv(e.target.value)}><option value="">All providers</option>{providers.map(p => <option key={p}>{p}</option>)}</select>
      </div>
      {bulk.length > 0 && (
        <div className={i.bulk}>
          <button className="okx-btn okx-btn--sm" onClick={() => setTicks(bulk.map(h => h.key))}>Tick all {bulk.length} machines with no agent</button>
          {ticks.length > 0 && <><button className="okx-btn okx-btn--sm okx-btn--primary" disabled={!admin} title={admin ? undefined : "Only an Admin installs agents"} onClick={() => install(ticks.filter(k => bulk.some(h => h.key === k)))}>Install agent on {ticks.length} {ticks.length === 1 ? "machine" : "machines"}</button>
            <button className="okx-btn okx-btn--sm" onClick={() => setTicks([])}>Clear ticks</button></>}
        </div>
      )}
      {shown.length === 0 ? <p className={s.tiny}>No machines match this filter.</p> : (
        <>
          <div className={i.hhead}><span /><span>Machine</span><span>Wazuh agent</span><span>Alerts in 24 h: 12+, 7 to 11, 0 to 6</span><span>Other Security findings</span></div>
          <ul className={i.list}>
            {[...groups].sort(([a], [b]) => Number(a === "unmatched") - Number(b === "unmatched") || Number(a !== "") - Number(b !== "")).map(([g, hs]) => g === "" ? hs.map(row) : g === "unmatched" ? (
              <li key={g}><div className={i.cluster}><b>Not matched to a machine</b><span className={s.tiny}>{hs.length} {hs.length === 1 ? "agent" : "agents"}, not in the counts above</span></div>
                <ul className={i.list}>{hs.map(row)}</ul></li>
            ) : (
              <li key={g}><div className={i.cluster}><b>{hs[0].place}</b><span className={s.tiny}>{hs.length} {hs.length === 1 ? "node" : "nodes"}</span><span className={s.grow} />
                <button className="okx-btn okx-btn--sm" disabled={!admin} title={admin ? "Runs one agent on every node as a DaemonSet" : "Only an Admin installs agents"} onClick={() => onNodes(hs[0].cluster_id!)}>Add agent to every node</button></div>
                <ul className={i.list}>{hs.map(row)}</ul></li>
            ))}
          </ul>
        </>
      )}
      {data.not_checked.map(n => <p key={n} className={s.tiny}>Not checked: {n}</p>)}
      <p className={s.tiny}>Alerts of level 12 or higher, agents disconnected for more than a day, and machines with no Wazuh agent for more than a day also become Security findings. <a href="#/secops/findings">Open Findings</a></p>
      <p className={s.tiny}>Destinations for findings and the audit log are in <a href="#/secops/settings">Settings</a>.</p>
    </>
  );
}
