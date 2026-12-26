import { useMemo, useState, type ReactNode } from "react";
import { useCan } from "../../api/useCan";
import { useClusters } from "../../api/useClusters";
import { useLiveMetrics } from "../../api/useMetrics";
import { useWatch } from "../../api/useWatch";
import { hasCurrentSnapshot } from "../../api/watchState";
import { formatCpu, formatMemory } from "../metrics/format";
import { useHubApps } from "../shell/hubApps";
import { historyHash, sortLines, totals, workloadLines, type Amounts, type Sort, type SortKey } from "./usageModel";
import s from "./UsagePage.module.css";

const RESOURCES = [
  { of: "cpu", label: "CPU", fmt: formatCpu },
  { of: "memory", label: "Memory", fmt: (b: number) => formatMemory(b) },
] as const;
const FIELDS = [
  { field: "requested", label: "Requested" },
  { field: "used", label: "Used now" },
  { field: "limit", label: "Limit" },
  { field: "difference", label: "Difference" },
] as const;

const none = (text: string) => <span className={s.none}>{text}</span>;

function cell(a: Amounts, field: (typeof FIELDS)[number]["field"], fmt: (n: number) => string, pods: number): ReactNode {
  if (field === "requested") return a.requested === null ? none("unreadable") : a.requested ? fmt(a.requested) : none("none");
  if (field === "used") return a.used === null ? none("no numbers") : fmt(a.used);
  if (field === "limit") {
    if (a.unlimited === pods) return none("none");
    return a.unlimited ? <>{fmt(a.limit)} <span className={s.sub}>{a.unlimited} without</span></> : fmt(a.limit);
  }
  return a.difference === null ? none("nothing to compare") : `${a.difference < 0 ? "-" : ""}${fmt(Math.abs(a.difference))}`;
}

export function UsagePage() {
  const clusters = useClusters();
  const list = clusters.data;
  const known = useMemo(() => (list ? new Set(list.map((c) => c.id)) : undefined), [list]);
  const watch = useWatch("pods", { knownClusterIds: known, onUnknownCluster: () => void clusters.refetch() });
  const metrics = useLiveMetrics("pods", true);
  const mayLook = useCan("monitoring", "viewer");
  const installed = useHubApps().data?.apps.some((a) => a.id === "monitoring");
  const [clusterId, setClusterId] = useState("");
  const [namespace, setNamespace] = useState("");
  const [sort, setSort] = useState<Sort>({ key: "memory.requested", descending: true });

  const all = useMemo(() => workloadLines(list ?? [], watch, metrics), [list, watch, metrics]);
  const inCluster = all.lines.filter((l) => !clusterId || l.cluster.id === clusterId);
  const namespaces = [...new Set(inCluster.map((l) => l.namespace))].sort();
  const ns = namespaces.includes(namespace) ? namespace : "";
  // shortcut: every workload is drawn, add paging if a cluster with thousands of them feels slow.
  const lines = sortLines(inCluster.filter((l) => !ns || l.namespace === ns), sort);
  const sum = totals(lines);
  const asked = (list ?? []).filter((c) => !clusterId || c.id === clusterId);
  const problems = asked.flatMap((c) => {
    if (!hasCurrentSnapshot(watch, c.id)) {
      const state = watch.clusters[c.id];
      return [`${c.name}: ${state?.message ?? (state && state.state !== "ready" ? `not connected (${state.state}), so its pods are left out.` : "waiting for its pods.")}`];
    }
    const why = metrics?.why(c.id);
    const capped = watch.clusters[c.id]?.capped;
    return [
      ...(why ? [`${c.name}: ${why}`] : []),
      ...(capped ? [`${c.name}: only part of its pods are shown here, so these totals are short.`] : []),
    ];
  });

  const header = (key: SortKey, label: string, className?: string) => (
    <th key={key} scope="col" className={className} aria-sort={sort.key === key ? (sort.descending ? "descending" : "ascending") : undefined}>
      <button type="button" onClick={() => setSort({ key, descending: sort.key === key ? !sort.descending : key !== "name" })}>
        {label}
        <span aria-hidden="true">{sort.key === key ? (sort.descending ? " ▾" : " ▴") : ""}</span>
      </button>
    </th>
  );
  const links = mayLook && installed;
  const missing = sum.pods - sum.measured;

  return (
    <div className={s.viewport}>
      <div className={s.page}>
        <h1>Requested against used</h1>
        <p className={s.lede}>
          One moment from the metrics server, not a history
          {all.measuredAt ? `, measured at ${new Date(all.measuredAt).toLocaleTimeString()}` : ""}. Difference is
          requested minus used, for the pods that have both.
        </p>
        {clusters.isError && <p role="alert" className={s.problem}>Can't load clusters: {clusters.error.message}</p>}
        {list?.length === 0 && <p className={s.lede}>No clusters yet. <a href="#/settings/clusters">Add a cluster in Settings</a>.</p>}
        <div className={s.filters}>
          <label>Cluster
            <select value={clusterId} onChange={(e) => setClusterId(e.target.value)}>
              <option value="">All clusters</option>
              {(list ?? []).map((c) => <option key={c.id} value={c.id}>{c.name}{c.environment === "production" ? " (Production)" : ""}</option>)}
            </select>
          </label>
          <label>Namespace
            <select value={ns} onChange={(e) => setNamespace(e.target.value)}>
              <option value="">All namespaces</option>
              {namespaces.map((n) => <option key={n} value={n}>{n}</option>)}
            </select>
          </label>
        </div>
        {problems.length > 0 && <ul className={s.problems} role="status">{problems.map((p) => <li key={p}>{p}</li>)}</ul>}

        {lines.length === 0 && problems.length === 0 && !!list?.length && <p className={s.lede}>No running pods to show.</p>}
        {lines.length > 0 && <table className={s.totals}>
          <caption>
            Totals for {lines.length} {lines.length === 1 ? "workload" : "workloads"}, {sum.pods} {sum.pods === 1 ? "pod" : "pods"}
            {missing > 0 ? `. ${missing} of them ${missing === 1 ? "has" : "have"} no usage numbers` : ""}
          </caption>
          <thead>
            <tr><td />{FIELDS.map((f) => <th key={f.field} scope="col">{f.label}</th>)}</tr>
          </thead>
          <tbody>
            {RESOURCES.map((r) => (
              <tr key={r.of}>
                <th scope="row">{r.label}</th>
                {FIELDS.map((f) => <td key={f.field}>{cell(sum[r.of], f.field, r.fmt, sum.pods)}</td>)}
              </tr>
            ))}
          </tbody>
        </table>}

        {lines.length > 0 && (
          <div className={s.scroll} tabIndex={0} role="region" aria-label="Workloads">
            <table className={s.table}>
              <thead>
                <tr>
                  <td />
                  {RESOURCES.map((r) => <th key={r.of} scope="colgroup" colSpan={FIELDS.length} className={s.groupHead}>{r.label}</th>)}
                  {links && <td />}
                </tr>
                <tr>
                  {header("name", "Workload", s.first)}
                  {RESOURCES.map((r) => FIELDS.map((f) => (
                    header(`${r.of}.${f.field}`, f.label, f.field === "requested" ? s.group : undefined)
                  )))}
                  {links && <th scope="col">History</th>}
                </tr>
              </thead>
              <tbody>
                {lines.map((line) => (
                  <tr key={line.key}>
                    <th scope="row" className={s.first}>
                      <span className={s.name}>{line.name}</span>
                      <span className={s.sub}>
                        {line.kind} in {line.namespace}, {line.cluster.name}
                        {line.cluster.environment === "production" && <span className={s.prod}> Production</span>}
                      </span>
                      <span className={s.sub}>
                        {line.pods} {line.pods === 1 ? "pod" : "pods"}
                        {line.measured < line.pods ? `, ${line.pods - line.measured} without numbers` : ""}
                      </span>
                    </th>
                    {RESOURCES.map((r) => FIELDS.map((f) => (
                      <td key={`${r.of}.${f.field}`} className={f.field === "requested" ? s.group : undefined}>{cell(line[r.of], f.field, r.fmt, line.pods)}</td>
                    )))}
                    {links && (
                      <td className={s.links}>
                        {RESOURCES.map((r) => <a key={r.of} href={historyHash(line, r.of)} aria-label={`${r.label} history of ${line.name} in Monitoring`}>{r.label}</a>)}
                      </td>
                    )}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </div>
    </div>
  );
}
