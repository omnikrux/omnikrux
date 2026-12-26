import { useState } from "react";
import type { ResourceRow } from "../../api/types";
import { useKindCounts } from "../../api/useKindCounts";
import { ClusterLock, ProductionChip } from "../actions/ClusterLock";
import { bandLocation } from "../territories/ClusterBand";
import { ProviderBadge, knownProvider } from "../territories/ProviderBadge";
import { clusterPoolSummary, countFilters, rowKey, statusClass, textColumn, type Territory } from "../territories/model";
import pc from "../territories/provider.module.css";
import { connectionDetails, connectionProblem } from "./incidentHealth";
import s from "./ClusterTile.module.css";

const SHOWN = 3;

const REASONS: [RegExp, string][] = [
  [/timed? ?out|deadline|did not respond|no response/i, "did not answer in time"],
  [/refused/i, "refused the connection"],
  [/no such host|not known|name resolution|getaddrinfo|not found|nodename/i, "was not found by name"],
  [/certificate|x509|ssl|tls/i, "did not present a certificate we accept"],
  [/unauthori[sz]ed|forbidden|\b40[13]\b|credentials|token/i, "refused the sign-in"],
  [/can.t reach this cluster at/i, "could not be reached"],
];

/** One plain sentence for a kubeconfig cluster that does not answer; the raw text stays behind Details. */
export function whyUnreachable(t: Territory): string | null {
  if (t.cluster.source === "cloud") return null;
  const host = bandHost(t.cluster);
  const phrase = REASONS.find(([re]) => re.test(t.message ?? ""))?.[1];
  if (!phrase) return "The connection failed.";
  return host ? `${host} ${phrase}.` : `The cluster ${phrase}.`;
}
function bandHost(c: Territory["cluster"]): string | null {
  try { return c.server ? new URL(c.server).host : null; } catch { return null; }
}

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

function Vitals({ t, now, go, nodes, events }: { t: Territory; now: Date; go: TileActions; nodes: number | null; events: number | null }) {
  const { cluster } = t;
  const warnings = t.rows.filter(r => statusClass(r) === "warn").length;
  const restarted = countFilters([t], now).restartedToday ?? 0;
  const pods = worstPods(t);
  return <>
    <p className={s.big}><b className={t.failing > 0 ? s.bad : undefined}>{t.failing}</b> failing of {t.total} pods</p>
    <div className={s.bar} aria-hidden="true"><i className={s.okBar} style={{ flexGrow: t.total - t.failing - warnings }} /><i className={s.warnBar} style={{ flexGrow: warnings }} /><i className={s.badBar} style={{ flexGrow: t.failing }} /></div>
    {warnings > 0 && <p className={s.muted}>{warnings} more {warnings === 1 ? "needs" : "need"} attention.</p>}
    {pods.length > 0 && <div className={s.pods}>
      {pods.map(row => <button type="button" key={row.uid} className={s.pod} data-attention-target={rowKey(cluster.id, row.uid)} onClick={() => go.openPod(row)}>
        <b>{row.name}</b><small>{row.namespace ?? "No namespace"}</small><span className={s.bad}>{textColumn(row, "status") ?? "Failing"}</span>
      </button>)}
      {t.failing > pods.length && <button type="button" className={s.all} data-attention-target={`all:${cluster.id}`} aria-label={`View all ${t.failing} failing Pods in ${cluster.name}`} onClick={() => go.openFailing(t)}>View all {t.failing} failing Pods</button>}
    </div>}
    <p className={s.muted}>{restarted > 0 ? `${restarted} ${restarted === 1 ? "Pod" : "Pods"} restarted today` : "No Pod restarted today"}</p>
    <div className={s.actions}>
      <button type="button" className={s.primary} data-attention-target={`cluster:${cluster.id}`} aria-label={`Open ${cluster.name}`} onClick={() => go.open(t)}>Open</button>
      <button type="button" aria-label={`Nodes${nodes !== null ? ` ${nodes}` : ""} in ${cluster.name}`} onClick={() => go.open(t, "nodes")}>Nodes{nodes !== null && ` ${nodes}`}</button>
      <button type="button" aria-label={`Events${events !== null ? ` ${events}` : ""} in ${cluster.name}`} onClick={() => go.open(t, "events")}>Events{events !== null && ` ${events}`}</button>
    </div>
  </>;
}

function Unreachable({ t, go }: { t: Territory; go: TileActions }) {
  const [details, setDetails] = useState(false);
  const [retry, setRetry] = useState<"idle" | "busy" | "failed">("idle");
  const raw = connectionDetails(t);
  const why = whyUnreachable(t);
  return <>
    <p className={s.reason}><span aria-hidden="true">◆ </span>{connectionProblem(t)}</p>
    {why && <p className={s.why}>{why}</p>}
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
  // One request per cluster covers both counts; a count that cannot be read shows no number, never 0.
  const counts = useKindCounts([cluster.id], ["events", "nodes"], t.state === "ready");
  const nodes = counts["nodes"] ?? cluster.node_count;
  const nodeText = nodes !== null ? `${nodes} ${nodes === 1 ? "node" : "nodes"}` : null;
  const pools = cluster.source === "cloud" ? clusterPoolSummary(cluster) ?? nodeText : nodeText;
  const where = bandLocation(cluster);
  const version = cluster.kubernetes_version && `v${cluster.kubernetes_version.replace(/^v/, "")}`;
  return <article aria-label={cluster.name} className={`${s.tile} ${pc[provider]}${down ? ` ${s.unhealthy}` : ""}`}>
    <header><b className={s.name}>{cluster.name}</b><ProviderBadge provider={provider} /></header>
    <p className={`${s.muted} ${s.meta}`}>
      {cluster.environment === "production" ? <ProductionChip /> : cluster.environment === "development" && <span>Development</span>}
      {version && <span>{version}</span>}{pools && <span>{pools}</span>}{where && <span>{where}</span>}
      <ClusterLock cluster={cluster} />
    </p>
    {t.state === "ready" ? <Vitals t={t} now={now} go={go} nodes={nodes} events={counts["events"]} /> : down ? <Unreachable t={t} go={go} />
      : <><p role="status" className={s.muted}>{t.state === "unknown" ? "Not checked yet" : "Connecting…"}</p>
        <div className={s.actions}><button type="button" data-attention-target={`cluster:${cluster.id}`} aria-label={`Open ${cluster.name}`} onClick={() => go.open(t)}>Open</button></div></>}
  </article>;
}
