// One server that reports itself: its facts, disks, temperatures and failed services, charts for
// 1 hour to 30 days, the incidents it holds, and for someone who can change Monitoring its limits,
// pause, a new key and removal (the name typed to confirm).

import { lazy, Suspense, useMemo, useState } from "react";
import { useCan } from "../../api/useCan";
import { failure } from "../../api/http";
import { newPanel, type Unit } from "../dashboards/schema";
import type { ChartSeries } from "../dashboards/runPanel";
import { clockTime } from "../alerts/page/words";
import { useChangeServer, useHistory, useNewKey, useRemoveServer, useServer, type HistoryPoint, type ServerCreated } from "./api";
import { KeyWindow } from "./KeyWindow";
import { ServerLimits } from "./ServerLimits";
import { RANGE_HOURS, RANGE_NAMES, bytes, load, percent, stateWords } from "./words";
import v from "../alerts/silences/Silences.module.css";
import s from "../incidents/Incidents.module.css";

const ChartView = lazy(() => import("../charts")); // the chart chunk loads only when a chart is shown

const CHARTS: { title: string; unit: Unit; lines: [keyof HistoryPoint, string][] }[] = [
  { title: "Processor and memory", unit: "percent", lines: [["cpu", "Processor"], ["memory", "Memory"], ["disk", "Fullest disk"]] },
  { title: "Load", unit: "short", lines: [["load1", "Load, 1 minute"]] },
  { title: "Network", unit: "Bps", lines: [["rx", "Received"], ["tx", "Sent"]] },
  { title: "Disk traffic", unit: "Bps", lines: [["read", "Read"], ["written", "Written"]] },
  { title: "Temperature", unit: "none", lines: [["temperature", "Hottest, °C"]] },
];

function Chart({ title, unit, lines, points, range }: { title: string; unit: Unit; lines: [keyof HistoryPoint, string][]; points: HistoryPoint[]; range: { start: number; end: number } }) {
  const panel = useMemo(() => {
    const p = newPanel("timeseries", "p-1", { x: 0, y: 0, w: 24, h: 8 });
    if (p.type === "timeseries") p.options.unit = unit;
    return p;
  }, [unit]);
  const series: ChartSeries[] = lines.map(([k, name]) => ({
    key: k, name, labels: { series: k }, queryRef: "A", projectName: null,
    points: points.map((p) => [Date.parse(p.at) / 1000, p[k] as number | null]),
  }));
  if (series.every((x) => x.points.every((p) => p[1] === null))) return null;
  return (
    <figure style={{ margin: 0 }}>
      <figcaption className={v.label}>{title}</figcaption>
      <div style={{ height: 200 }}>
        <Suspense fallback={null}><ChartView panel={panel} data={{ state: "ready", series, logs: [], problems: [], summary: { series: series.length, points: 0, tookMs: 0 }, editId: 0 }} range={range} animate={false} changeId={0} /></Suspense>
      </div>
    </figure>
  );
}

export function ServerPage({ id, back, openIncident }: { id: string; back(): void; openIncident(incident: string): void }) {
  const operator = useCan("monitoring", "operator");
  const q = useServer(id);
  const [hours, setHours] = useState<number>(24);
  const hist = useHistory(id, hours);
  const change = useChangeServer();
  const fresh = useNewKey();
  const remove = useRemoveServer();
  const [key, setKey] = useState<ServerCreated | null>(null);
  const [limits, setLimits] = useState(false);
  const [typed, setTyped] = useState<string | null>(null);
  const sv = q.data;
  if (!sv) {
    return (
      <section className={v.view} aria-label="Server">
        <div className={v.head}><button type="button" className={v.small} onClick={back}>Back</button></div>
        {q.isError ? <p className={v.formError} role="alert">The server couldn't be read. {failure(q.error, "try again")}</p> : <p className={v.empty} role="status">Loading…</p>}
      </section>
    );
  }
  const problem = change.error?.message ?? fresh.error?.message ?? remove.error?.message;
  const f = sv.facts;
  const l = sv.latest;
  const end = Math.floor(Date.now() / 1000);
  const range = { start: end - hours * 3600, end };
  const incidents = Object.entries(sv.incidents);
  return (
    <section className={v.view} aria-label="Server">
      <div className={v.head} style={{ flexWrap: "wrap" }}>
        <button type="button" className={v.small} onClick={back}>Back</button>
        <h2 className={v.headTitle}>{sv.name}</h2>
        <span className={s.pill} data-state={sv.state === "silent" ? "nobody" : sv.state === "ok" && !sv.paused ? "fixed" : "taken"}>{stateWords(sv)}</span>
        <span className={v.spacer} />
        {operator && <button type="button" className={v.secondary} onClick={() => change.mutate({ id, body: { name: sv.name, limits: sv.limits, paused: !sv.paused } })}>{sv.paused ? "Resume" : "Pause"}</button>}
        {operator && <button type="button" className={v.secondary} onClick={() => setLimits(true)}>Limits</button>}
        {operator && <button type="button" className={v.secondary} onClick={() => fresh.mutate(id, { onSuccess: setKey })}>Make a new key</button>}
        {operator && <button type="button" className={v.secondary} onClick={() => setTyped("")}>Delete</button>}
      </div>
      {problem && <p className={v.formError} role="alert">{problem}</p>}
      {key && <KeyWindow made={key} close={() => setKey(null)} />}
      {sv.state === "waiting" && !key && <p className={v.note}>No report has arrived yet. If the key was lost, make a new key and install again.</p>}
      {limits && <ServerLimits server={sv} done={() => setLimits(false)} />}
      {typed !== null && (
        <form className={v.form} onSubmit={(e) => { e.preventDefault(); if (typed === sv.name) remove.mutate(id, { onSuccess: back }); }}>
          <label className={v.field}>
            <span className={v.label}>Type {sv.name} to delete it and its history</span>
            <input className={v.input} value={typed} onChange={(e) => setTyped(e.target.value)} />
          </label>
          <div className={v.actions}>
            <button type="submit" className={v.primary} aria-disabled={typed !== sv.name || undefined}>Delete server</button>
            <button type="button" className={v.secondary} onClick={() => setTyped(null)}>Cancel</button>
          </div>
        </form>
      )}
      <p className={s.meta}>
        {[f.host, f.os, f.kernel, f.cores != null && `${f.cores} cores`, f.program && `program ${f.program}`, f.boot_at && `up since ${clockTime(f.boot_at)}`, sv.last_at && `last report ${clockTime(sv.last_at)}`].filter(Boolean).join(", ")}
      </p>
      <p className={s.meta}>
        {sv.state === "silent" && sv.last_at && <>From the last report, at {clockTime(sv.last_at)}: </>}Processor {percent(l.cpu)}, memory {percent(l.memory?.[0] != null && l.memory[1] ? (100 * l.memory[0]) / l.memory[1] : null)}, load {load(l.load?.[0])}
        {l.net && <>, network in {bytes(l.net[0])}/s, out {bytes(l.net[1])}/s</>}
      </p>
      {(l.disks?.length ?? 0) > 0 && (
        <ul className={s.rows} aria-label="Disks">
          {l.disks!.map((d) => <li key={d.mount} className={s.row}><span className={s.open} style={{ cursor: "default" }}>{d.mount}</span><p className={s.meta}>{bytes(d.used)} of {bytes(d.total)}, {percent(d.used != null && d.total ? (100 * d.used) / d.total : null)}</p></li>)}
        </ul>
      )}
      {(l.temperatures?.length ?? 0) > 0 && <p className={s.meta}>Temperatures: {l.temperatures!.map((t) => `${t.name} ${Math.round(t.c)} °C`).join(", ")}</p>}
      {(l.failed_services?.length ?? 0) > 0 && <p className={v.formError} role="status">Failed services: {l.failed_services!.join(", ")}</p>}
      {incidents.length > 0 && (
        <p className={s.meta}>Open incidents: {incidents.map(([kind, inc]) => <button key={inc} type="button" className={v.small} onClick={() => openIncident(inc)}>{kind.replace(/_/g, " ")}</button>)}</p>
      )}
      <div className={v.actions} role="group" aria-label="Time range">
        {RANGE_HOURS.map((h, i) => <button key={h} type="button" className={h === hours ? v.primary : v.secondary} aria-pressed={h === hours} onClick={() => setHours(h)}>{RANGE_NAMES[i]}</button>)}
      </div>
      {hist.isError && <p className={v.formError} role="alert">The history couldn't be read. {failure(hist.error, "try again")}</p>}
      {hist.data && CHARTS.map((c) => <Chart key={c.title} {...c} points={hist.data.points} range={range} />)}
    </section>
  );
}
