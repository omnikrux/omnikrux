// Servers: every machine in one list, the ones that report themselves and the ones a connected
// Prometheus knows, each with where it comes from. A source that does not answer says so and never
// holds up the rest. Problems first, then by name.

import { useDeferredValue, useRef, useState, type MutableRefObject } from "react";
import { useCan } from "../../api/useCan";
import { failure } from "../../api/http";
import type { MonitoringPageProps } from "../MonitoringApp";
import type { ServersView } from "../shell/tabState";
import { usePromServers, useServers, type PromServer, type PromSource } from "./api";
import { AddServer } from "./AddServer";
import { ServerPage } from "./ServerPage";
import { NO_SERVERS_YET, SELF, byTrouble, load, ownRow, percent, promRow, type Row } from "./words";
import v from "../alerts/silences/Silences.module.css";
import s from "../incidents/Incidents.module.css";
import c from "./Servers.module.css";

export default function ServersPage({ view, nav }: MonitoringPageProps) {
  const here = view as ServersView;
  const go = (next: ServersView) => nav.navigate(next, "push");
  const direct = useRef(false); // the empty page already asked which way: the add view does not ask again
  if (here.add) return <AddServer start={direct.current ? "install" : null} back={() => go({ page: "servers" })} open={(id) => nav.navigate({ page: "servers", server: id }, "replace")} sources={() => nav.navigate({ page: "sources" }, "push")} />;
  if (here.server) return <ServerPage id={here.server} back={() => go({ page: "servers" })} openIncident={(incident) => nav.navigate({ page: "alerts", tab: "incidents", incident }, "push")} />;
  return <List go={go} nav={nav} direct={direct} />;
}

function Links({ p, nav }: { p: PromServer; nav: MonitoringPageProps["nav"] }) {
  return (
    <>
      {p.dashboard && <button type="button" className={v.small} onClick={() => nav.navigate({ page: "dashboard", id: p.dashboard!.id, vars: { node: [p.dashboard!.node] } }, "push")}>Dashboard</button>}
      {p.logs && <button type="button" className={v.small} onClick={() => nav.navigate({ page: "explore", source: p.logs!.source_id, logs: p.logs!.expr }, "push")}>Logs</button>}
      {p.grafana && <a className={v.small} href={p.grafana} target="_blank" rel="noopener noreferrer">Grafana</a>}
    </>
  );
}

function List({ go, nav, direct }: { go(v: ServersView): void; nav: MonitoringPageProps["nav"]; direct: MutableRefObject<boolean> }) {
  const operator = useCan("monitoring", "operator");
  const [typed, setTyped] = useState("");
  const [from, setFrom] = useState("");
  const find = useDeferredValue(typed.trim());
  const own = useServers();
  const prom = usePromServers(find);
  const sources: PromSource[] = prom.data?.sources ?? [];
  const needle = find.toLowerCase();

  const rows: { row: Row; link?: PromServer; id?: string }[] = [];
  for (const o of own.data ?? []) {
    const row = ownRow(o);
    if (!needle || row.name.toLowerCase().includes(needle)) rows.push({ row, id: o.id });
  }
  for (const src of sources) for (const p of src.servers) rows.push({ row: promRow(p, src.name, src.source_id), link: p });
  rows.sort((a, b) => byTrouble(a.row, b.row));
  const names = [SELF, ...sources.map((x) => x.name)];
  const shown = rows.filter((r) => !from || r.row.source === from);

  const cut = sources.filter((x) => x.total > x.servers.length);
  const nothing = own.isSuccess && own.data.length === 0 && prom.isSuccess && sources.every((x) => x.total === 0 && !x.error) && !find;
  const add = (kind: "install" | "prom") => (kind === "install" ? go({ page: "servers", add: true }) : nav.navigate({ page: "sources" }, "push"));

  return (
    <section className={v.view} aria-label="Servers">
      <div className={v.head} style={{ flexWrap: "wrap" }}>
        <h2 className={v.headTitle}>Servers</h2>
        <span className={v.spacer} />
        {operator && !nothing && <button type="button" className={v.primary} onClick={() => { direct.current = false; add("install"); }}>Add a server</button>}
      </div>
      {own.isError && <p className={v.formError} role="alert">The servers that report themselves couldn't be read. {failure(own.error, "try again")}</p>}
      {prom.isError && <p className={v.formError} role="alert">The connected sources couldn't be asked. {failure(prom.error, "try again")}</p>}
      {sources.filter((x) => x.error).map((x) => <p key={x.source_id} className={v.formError} role="status">{x.error}</p>)}
      {nothing ? (
        <div className={v.empty}>
          <p>{NO_SERVERS_YET}</p>
          {operator ? (
            <div className={v.actions}>
              <button type="button" className={v.primary} onClick={() => { direct.current = true; add("install"); }}>Install a small program</button>
              <button type="button" className={v.secondary} onClick={() => add("prom")}>I already use Prometheus</button>
            </div>
          ) : <p>Ask someone who can change Monitoring to add one.</p>}
        </div>
      ) : (
        <>
          <div className={c.bar}>
            <input className={v.input} type="search" aria-label="Search servers" placeholder="Search by name" value={typed} onChange={(e) => setTyped(e.target.value)} />
            {names.length > 2 && (
              <select className={v.input} aria-label="Where it comes from" value={from} onChange={(e) => setFrom(e.target.value)}>
                <option value="">All sources</option>
                {names.map((n) => <option key={n} value={n}>{n}</option>)}
              </select>
            )}
          </div>
          {(own.isPending || prom.isPending) && <p className={v.empty} role="status">Loading…</p>}
          <ul className={s.rows} aria-label="Servers">
            {shown.map(({ row, link, id }) => (
              <li key={row.key} className={s.row} data-state={row.tone === "bad" ? "nobody" : row.tone === "ok" ? "fixed" : "taken"}>
                {id ? <button type="button" className={s.open} onClick={() => go({ page: "servers", server: id })}>{row.name}</button> : <span className={s.open} style={{ cursor: "default" }}>{row.name}</span>}
                <p className={s.meta}>
                  <span className={s.pill}>{row.source}</span> processor {percent(row.cpu)}, memory {percent(row.memory)}, fullest disk {percent(row.disk)}, load {load(row.load)}
                </p>
                <div className={s.side}>
                  {link && <Links p={link} nav={nav} />}
                  <span className={s.pill} data-state={row.tone === "bad" ? "nobody" : row.tone === "ok" ? "fixed" : "taken"}>{row.state}</span>
                </div>
              </li>
            ))}
          </ul>
          {shown.length === 0 && (own.isSuccess && prom.isSuccess) && <p className={v.empty}>No server matches.</p>}
          {cut.map((x) => <p key={x.source_id} className={v.note}>{x.name}: showing the first {x.servers.length} of {x.total}. Search to find the rest.</p>)}
        </>
      )}
    </section>
  );
}
