import { useQuery } from "@tanstack/react-query";
import { getJson } from "../../api/http";

interface ClusterUses {
  /** The projects whose cluster it is and the ones that link a source reached inside it. */
  projects: string[];
  sources: string[];
  /** Grafana connections reached inside it (left out by an older server: read as none). */
  grafana?: string[];
  /** Where OmniKrux installed its monitoring tools in it, if it did. */
  install_namespace?: string | null;
}

const part = (n: number, one: string, names: string[]) => `${n} ${one}${n === 1 ? "" : "s"} (${names.join(", ")})`;

/** Said when OmniKrux installed its monitoring tools in the cluster: removing it here leaves them there. */
export const installStaysWords = (namespace: string) =>
  `The monitoring tools OmniKrux installed in its namespace ${namespace} keep running: removing the cluster here doesn't uninstall them. To remove them, uninstall them from Monitoring tools first.`;

/** `A`, `A and B`, `A, B and C`. */
function names(list: string[]): string {
  return list.length < 2 ? list.join("") : `${list.slice(0, -1).join(", ")} and ${list[list.length - 1]}`;
}

/**
 * What removing the cluster does to them, as it is: a cluster added again gets a new id, and
 * nothing re-binds to it, so its sources are set up again and linked again to the projects named.
 * `projects`: the projects whose cluster it is and the ones that link a source inside it.
 */
export function afterRemoval(projects: string[], sources: number): string {
  const one = projects.length + sources === 1;
  const they = one ? "It stays" : "They stay";
  const them = one ? "it" : "them";
  if (sources === 0) return `${they}, without a cluster: adding the cluster again doesn't reconnect ${them}.`;
  const data = `${they}, but ${one ? "its" : "their"} data can't be read any more. Adding the cluster again doesn't reconnect ${them}:`;
  if (projects.length === 0) return `${data} ${one ? "it needs" : "they need"} setting up again.`;
  return `${data} their sources need setting up again and linking to ${names(projects)} again.`;
}

/**
 * Shown in a cluster's removal review: the Monitoring projects and sources that depend on it.
 * It reads the route once, and says nothing while loading, when it can't be read, or when
 * Monitoring doesn't use the cluster, so the Kubernetes review reads as it always did.
 */
export function MonitoringClusterUses({ clusterId }: { clusterId: string }) {
  const uses = useQuery({
    queryKey: ["monitoring", "cluster-uses", clusterId],
    queryFn: () => getJson<ClusterUses>(`/api/monitoring/clusters/${encodeURIComponent(clusterId)}/uses`),
    retry: false,
  });
  if (!uses.data) return null;
  const { projects, sources, grafana = [], install_namespace: installed = null } = uses.data;
  const used = [
    ...(projects.length > 0 ? [part(projects.length, "project", projects)] : []),
    ...(sources.length > 0 ? [part(sources.length, "source", sources)] : []),
    ...(grafana.length > 0 ? [part(grafana.length, "Grafana connection", grafana)] : []),
  ];
  if (used.length === 0 && installed === null) return null;
  return (
    <>
      {used.length > 0 && <p>Monitoring uses this cluster: {names(used)}. {afterRemoval(projects, sources.length + grafana.length)}</p>}
      {installed !== null && <p>{installStaysWords(installed)}</p>}
    </>
  );
}
