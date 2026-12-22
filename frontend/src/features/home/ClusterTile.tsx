import { useState } from "react";
import type { ResourceRow } from "../../api/types";
import { useKindCounts } from "../../api/useKindCounts";
import { bandLocation } from "../territories/ClusterBand";
import { ProviderBadge, knownProvider } from "../territories/ProviderBadge";
import { clusterPoolSummary, countFilters, rowKey, statusClass, textColumn, type Territory } from "../territories/model";
import pc from "../territories/provider.module.css";
import { connectionDetails, connectionProblem } from "./incidentHealth";
import s from "./ClusterTile.module.css";

const SHOWN = 3;

export interface TileActions {
  open: (t: Territory, kind?: string) => void;
  openFailing: (t: Territory) => void;
  openPod: (row: ResourceRow) => void;
  retry: (t: Territory) => Promise<void>;
}

/** The worst Pods first: most restarts, then name. */
function worstPods(t: Territory): ResourceRow[] {
  const restarts = (r: ResourceRow) => Number(r.columns.restarts) || 0;
  return t.rows.filter(r => statusClass(r) === "bad").sort((a, b) => restarts(b) - restarts(a) || a.name.localeCompare(b.name)).slice(0, SHOWN);
}

function Vitals({ t, now, go }: { t: Territory; now: Date; go: TileActions }) {
  const { cluster } = t;
  const events = useKindCounts([cluster.id], ["events"])["events"];
  const warnings = t.rows.filter(r => statusClass(r) === "warn").length;
  const restarted = countFilters([t], now).restartedToday ?? 0;
  const pods = worstPods(t);
  return <>
    <p className={s.big}><b className={t.failing > 0 ? s.bad : undefined}>{t.failing}</b> failing of {t.total} pods</p>
    <div className={s.bar} aria-hidden="true"><i className={s.okBar} style={{ flexGrow: t.total - t.failing - warnings }} /><i className={s.warnBar} style={{ flexGrow: warnings }} /><i className={s.badBar} style={{ flexGrow: t.failing }} /></div>
    {warnings > 0 && <p className={s.muted}>{warnings} more need attention.</p>}
    {pods.length > 0 && <div className={s.pods}>
      {pods.map(row => <button type="button" key={row.uid} className={s.pod} data-attention-target={rowKey(cluster.id, row.uid)} onClick={() => go.openPod(row)}>
        <b>{row.name}</b><small>{row.namespace ?? "No namespace"}</small><span className={s.bad}>{textColumn(row, "status") ?? "Failing"}</span>
      </button>)}
      {t.failing > pods.length && <button type="button" className={s.all} data-attention-target={`all:${cluster.id}`} aria-label={`View all ${t.failing} failing Pods in ${cluster.name}`} onClick={() => go.openFailing(t)}>View all {t.failing} failing Pods</button>}
    </div>}
    <p className={s.muted}>{restarted > 0 ? `${restarted} Pods restarted today` : "No Pod restarted today"}</p>
    <div className={s.actions}>
      <button type="button" className={s.primary} data-attention-target={`cluster:${cluster.id}`} aria-label={`Open ${cluster.name}`} onClick={() => go.open(t)}>Open</button>
      <button type="button" onClick={() => go.open(t, "nodes")}>Nodes{cluster.node_count !== null && ` ${cluster.node_count}`}</button>
      <button type="button" onClick={() => go.open(t, "events")}>Events{typeof events === "number" && ` ${events}`}</button>
    </div>
  </>;
}

function Unreachable({ t, go }: { t: Territory; go: TileActions }) {
  const [details, setDetails] = useState(false);
  const [retry, setRetry] = useState<"idle" | "busy" | "failed">("idle");
  const raw = connectionDetails(t);
  return <>
    <p className={s.reason}><span aria-hidden="true">◆ </span>{connectionProblem(t)}</p>
    <div className={s.actions}>
      <button type="button" data-attention-target={`cluster:${t.cluster.id}`} aria-label={`Open ${t.cluster.name}`} onClick={() => go.open(t)}>Open</button>
      <button type="button" disabled={retry === "busy"} onClick={() => { setRetry("busy"); go.retry(t).then(() => setRetry("idle"), () => setRetry("failed")); }}>Retry</button>
      {raw && <button type="button" aria-expanded={details} onClick={() => setDetails(!details)}>Details</button>}
    </div>
    {retry === "failed" && <p role="alert" className={s.reason}>Could not retry. Try again.</p>}
    {details && <code className={s.code}>{raw}</code>}
  </>;
}

export function ClusterTile({ territory: t, now, go }: { territory: Territory; now: Date; go: TileActions }) {
  const { cluster } = t;
  const provider = knownProvider(cluster.provider);
  const down = connectionProblem(t) !== null;
  const pools = clusterPoolSummary(cluster);
  const where = bandLocation(cluster);
  const version = cluster.kubernetes_version && `v${cluster.kubernetes_version.replace(/^v/, "")}`;
  return <article aria-label={cluster.name} className={`${s.tile} ${pc[provider]}${down || t.failing > 0 ? ` ${s.unhealthy}` : ""}`}>
    <header><b className={s.name}>{cluster.name}</b><ProviderBadge provider={provider} /></header>
    <p className={`${s.muted} ${s.meta}`}>
      {cluster.environment !== "unknown" && <span>{cluster.environment === "production" ? "Production" : "Development"}</span>}
      {version && <span>{version}</span>}{pools && <span>{pools}</span>}{where && <span>{where}</span>}
    </p>
    {t.state === "ready" ? <Vitals t={t} now={now} go={go} /> : down ? <Unreachable t={t} go={go} />
      : <><p role="status" className={s.muted}>{t.state === "unknown" ? "Not checked yet" : "Connecting…"}</p>
        <div className={s.actions}><button type="button" data-attention-target={`cluster:${cluster.id}`} aria-label={`Open ${cluster.name}`} onClick={() => go.open(t)}>Open</button></div></>}
  </article>;
}
