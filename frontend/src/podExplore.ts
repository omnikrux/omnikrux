import { exploreHash, type PodRef } from "./route";

/** A PromQL label value between double quotes: backslash, quote and line breaks escaped. */
export const label = (v: string) => v.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n");

const selector = (p: PodRef) => `{namespace="${label(p.namespace)}",pod="${label(p.name)}",container!=""}`;

export const podCpuExpr = (p: PodRef) => `sum by (cluster, container) (rate(container_cpu_usage_seconds_total${selector(p)}[5m]))`;
export const podMemoryExpr = (p: PodRef) => `sum by (cluster, container) (container_memory_working_set_bytes${selector(p)})`;

/** The address that opens Monitoring Explore on this pod: its CPU query filled, the pod carried for memory, logs and the way back. */
export function podExploreHash(pod: PodRef): string {
  return exploreHash({ expr: podCpuExpr(pod), pod });
}
