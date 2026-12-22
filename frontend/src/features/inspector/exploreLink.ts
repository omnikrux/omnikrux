/** A PromQL label value between double quotes: backslash, quote and line breaks escaped. */
const label = (v: string) => v.replace(/\\/g, "\\\\").replace(/"/g, '\\"').replace(/\n/g, "\\n");

/** The address that opens Monitoring Explore with this pod's CPU per container filled in. */
export function podExploreHash(ns: string, pod: string): string {
  const expr = `sum by (cluster, container) (rate(container_cpu_usage_seconds_total{namespace="${label(ns)}",pod="${label(pod)}",container!=""}[5m]))`;
  return `#/monitoring/explore?expr=${encodeURIComponent(expr)}`;
}
