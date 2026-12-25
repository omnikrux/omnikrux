import { useQuery } from "@tanstack/react-query";
import type { CSSProperties } from "react";
import { getJson } from "../../api/http";
import type { ContainerUsage, NodeMetrics, PodMetrics } from "../../api/types";
import { hiddenWhy, METRICS_POLL_MS, useJudged } from "../../api/useMetrics";
import { formatCpu, formatMemory, formatWindow, fraction, HOT_AT } from "../metrics/format";
import { formatAge } from "../territories/model";
import { ResizableInspectorTable } from "./ResizableInspectorTable";
import { useCan } from "../../api/useCan";
import { useHubApps } from "../shell/hubApps";
import { podExploreHash } from "../../podExplore";
import { podPath } from "./useDescribe";
import k from "./MetricsView.module.css";
import s from "./Inspector.module.css";

const POD_COLUMNS = [
  { key: "container", label: "Container" },
  { key: "cpu", label: "CPU" },
  { key: "memory", label: "Memory" },
];

const NODE_COLUMNS = [
  { key: "resource", label: "Resource" },
  { key: "used", label: "Used" },
];

function usePodMetrics(clusterId: string, ns: string, name: string) {
  return useQuery({
    queryKey: ["pod-metrics", clusterId, ns, name],
    queryFn: () => getJson<PodMetrics>(`${podPath(clusterId, ns, name)}/metrics`),
    refetchInterval: METRICS_POLL_MS,
    retry: false,
  });
}

/**
 * One resource: the number on the right, a 160px bar against the limit with a tick where the
 * request sits, and the request and limit named under it. Without a limit there is nothing to
 * measure against, so no bar, only the number and "No limit set".
 */
function Gauge({
  used, request, limit, fmt, stale, title, limitWord = "limit", none = "No limit set",
}: {
  used: number; request: number | null; limit: number | null; fmt: (n: number) => string;
  stale: boolean; title?: string; limitWord?: string; none?: string;
}) {
  const frac = fraction(used, limit);
  const hot = frac !== null && frac >= HOT_AT;
  const mark = request && limit ? Math.min(97, Math.round((request / limit) * 100)) : null;
  const named = [request ? `request ${fmt(request)}` : null, limit ? `${limitWord} ${fmt(limit)}` : null].filter(Boolean).join(" · ");
  return (
    <div className={`${k.gauge}${hot ? ` ${k.hot}` : ""}${stale ? ` ${k.stale}` : ""}`} title={title}>
      <div className={k.gaugeRow}>
        <span className={k.num}>{fmt(used)}</span>
        {frac === null ? (
          <span className={k.none}>{none}</span>
        ) : (
          <i
            className={k.bar}
            style={{ "--v": `${Math.min(100, Math.round(frac * 100))}%`, "--m": mark === null ? undefined : `${mark}%` } as CSSProperties}
            role={hot ? "img" : undefined}
            aria-label={hot ? "near its limit" : undefined}
            aria-hidden={hot ? undefined : true}
          />
        )}
      </div>
      {named && <div className={k.ctx}>{named}</div>}
    </div>
  );
}

function ContainerRow({ c, stale, staleTitle }: { c: ContainerUsage; stale: boolean; staleTitle: string }) {
  const title = stale ? staleTitle : undefined;
  return (
    <tr>
      <td className={k.name}>{c.name}</td>
      <td><Gauge used={c.cpu_m} request={c.cpu_request_m} limit={c.cpu_limit_m} fmt={formatCpu} stale={stale} title={title} /></td>
      <td><Gauge used={c.memory_b} request={c.memory_request_b} limit={c.memory_limit_b} fmt={(n) => formatMemory(n)} stale={stale} title={title} /></td>
    </tr>
  );
}

/** A pod's usage per container, against each container's request and limit; polls while it is open. */
export function MetricsView({ clusterId, ns, name, uid, podStatus }: { clusterId: string; ns: string; name: string; uid?: string; podStatus?: string }) {
  const q = usePodMetrics(clusterId, ns, name);
  // Only for someone who can look at Monitoring, and only where it is installed.
  const mayLook = useCan("monitoring", "viewer");
  const installed = useHubApps().data?.apps.some((a) => a.id === "monitoring");
  const explore = mayLook && !!installed;
  const { snap, now } = useJudged(q, `${clusterId}/${ns}/${name}`);
  // A failed poll or an old answer hides the numbers: the query keeps the last good data around.
  const hidden = hiddenWhy(snap, now);
  if (hidden) return <div className={s.state} role="alert"><span className={s.err}>{hidden}</span></div>;
  const m = q.data;
  if (m === undefined || snap.awaiting) return <div className={s.state} role="status">Loading metrics…</div>;
  const link = explore && <> <a href={podExploreHash({ cluster: clusterId, namespace: ns, name, uid })}>Open in Monitoring</a></>;
  if (m.state !== "ok") {
    if (podStatus && podStatus !== "Running") {
      return <div className={s.state} role="status"><span>This pod is not running ({podStatus}), so it has no metrics.{link}</span></div>;
    }
    return <div className={s.state} role="status"><span>{m.message ?? "Metrics aren't available for this pod."}{link}</span></div>;
  }
  const staleTitle = `Measured ${formatAge(m.at, new Date(now))} ago; metrics-server has nothing newer.`;
  return (
    <div className={k.mv}>
      <div className={`${k.foot}${m.stale ? ` ${k.stale}` : ""}`} title={m.stale ? staleTitle : undefined}>
        <b className={k.hd}>Usage</b>
        Measured {formatAge(m.at, new Date(now))} ago over {formatWindow(m.window_s)}
        {m.stale && ". metrics-server has nothing newer."}
        {link}
      </div>
      <ResizableInspectorTable tableKey="inspector:pod-metrics" columns={POD_COLUMNS} className={k.t} view={`${clusterId}/${ns}/${name}`}>
        <tbody>
          {m.containers.map((c) => <ContainerRow key={c.name} c={c} stale={m.stale} staleTitle={staleTitle} />)}
        </tbody>
      </ResizableInspectorTable>
    </div>
  );
}

function useNodeMetrics(clusterId: string, name: string) {
  return useQuery({
    queryKey: ["node-metrics", clusterId, name],
    queryFn: () => getJson<NodeMetrics>(`/api/clusters/${encodeURIComponent(clusterId)}/nodes/${encodeURIComponent(name)}/metrics`),
    refetchInterval: METRICS_POLL_MS,
    retry: false,
  });
}

/**
 * A node's usage against what it can allocate, polled while the tab is open; hidden, like the
 * pod's, the moment a poll fails or the last answer is 45 s old.
 */
export function NodeMetricsView({ clusterId, name }: { clusterId: string; name: string }) {
  const q = useNodeMetrics(clusterId, name);
  const { snap, now } = useJudged(q, `${clusterId}/node/${name}`);
  const hidden = hiddenWhy(snap, now);
  if (hidden) return <div className={s.state} role="alert"><span className={s.err}>{hidden}</span></div>;
  const m = q.data;
  if (m === undefined || snap.awaiting) return <div className={s.state} role="status">Loading metrics…</div>;
  if (m.state !== "ok" || m.cpu_m === null || m.memory_b === null) {
    return <div className={s.state} role="status"><span>{m.message ?? "Metrics aren't available for this node."}</span></div>;
  }
  const staleTitle = `Measured ${formatAge(m.at, new Date(now))} ago; metrics-server has nothing newer.`;
  return (
    <div className={k.mv}>
      <div className={`${k.foot}${m.stale ? ` ${k.stale}` : ""}`} title={m.stale ? staleTitle : undefined}>
        <b className={k.hd}>Usage</b>
        Measured {formatAge(m.at, new Date(now))} ago over {formatWindow(m.window_s)}
        {m.stale && ". metrics-server has nothing newer."}
      </div>
      <ResizableInspectorTable tableKey="inspector:node-metrics" columns={NODE_COLUMNS} className={k.t} view={`${clusterId}/${name}`}>
        <tbody>
          <tr>
            <td className={k.name}>CPU</td>
            <td>
              <Gauge used={m.cpu_m} request={null} limit={m.allocatable_cpu_m} limitWord="allocatable" none="The node reports no allocatable amount" fmt={formatCpu} stale={m.stale} title={m.stale ? staleTitle : undefined} />
              <div className={k.ctx}>{m.capacity_cpu_m ? `capacity ${formatCpu(m.capacity_cpu_m)}` : ""}</div>
            </td>
          </tr>
          <tr>
            <td className={k.name}>Memory</td>
            <td>
              <Gauge used={m.memory_b} request={null} limit={m.allocatable_memory_b} limitWord="allocatable" none="The node reports no allocatable amount" fmt={(n) => formatMemory(n)} stale={m.stale} title={m.stale ? staleTitle : undefined} />
              <div className={k.ctx}>{m.capacity_memory_b ? `capacity ${formatMemory(m.capacity_memory_b)}` : ""}</div>
            </td>
          </tr>
        </tbody>
      </ResizableInspectorTable>
    </div>
  );
}
