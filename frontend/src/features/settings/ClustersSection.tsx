import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure, patchJson } from "../../api/http";
import type { Cluster, Environment } from "../../api/types";
import { CLUSTERS_QUERY_KEY, useClusters } from "../../api/useClusters";
import { ProviderBadge } from "../territories/ProviderBadge";
import { ImportKubeconfig } from "./ImportKubeconfig";
import { RemoveClusterDialog } from "./RemoveClusterDialog";
import s from "./CloudSettings.module.css";
import settings from "./SettingsView.module.css";

function location(cluster: Cluster, confirmation = false): string {
  if (cluster.source === "cloud") return [cluster.cloud?.account_name ?? "Cloud account", cluster.region].filter(Boolean).join(" · ");
  const source = cluster.source === "upload" ? "uploaded kubeconfig" : "kubeconfig file";
  const detail = confirmation ? `Context ${cluster.context_name}` : cluster.original_server ?? cluster.server;
  return [source, detail].filter(Boolean).join(" · ");
}

const ENVIRONMENTS: [Environment, string][] = [["unknown", "Not set"], ["development", "Development"], ["production", "Production"]];

/** Production asks for a typed name before every change, so it can't rest on a guess from the name. */
function EnvironmentSelect({ cluster }: { cluster: Cluster }) {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  async function save(environment: Environment) {
    setSaving(true);
    setError(null);
    try {
      await patchJson<Cluster>(`/api/clusters/${encodeURIComponent(cluster.id)}`, { environment });
    } catch (err) {
      setError(failure(err));
    }
    await queryClient.invalidateQueries({ queryKey: CLUSTERS_QUERY_KEY });
    setSaving(false);
  }
  return <>
    <label className={s.field}>Environment
      <select aria-label={`Environment of ${cluster.name}`} value={cluster.environment} disabled={saving}
        onChange={e => void save(e.target.value as Environment)}>
        {ENVIRONMENTS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
    </label>
    {error && <p className={s.warning} role="alert">{error}</p>}
  </>;
}

export function ClustersSection() {
  const clusters = useClusters();
  const heading = useRef<HTMLHeadingElement>(null);
  const [removing, setRemoving] = useState<Cluster | null>(null);

  return <section className={settings.section} id="clusters" aria-labelledby="settings-clusters-heading">
    <h2 id="settings-clusters-heading" ref={heading} tabIndex={-1}>Clusters</h2>
    {clusters.isPending && <p className={s.muted}>Loading clusters…</p>}
    {clusters.isError && <p className={s.warning} role="alert">{failure(clusters.error)} <button type="button" data-reads onClick={() => void clusters.refetch()}>Retry clusters</button></p>}
    {clusters.data?.length === 0 && <p className={s.muted}>No clusters in OmniKrux yet.</p>}
    {!!clusters.data?.length && <ul className={s.items} aria-label="Clusters in OmniKrux">
      {clusters.data.map(cluster => <li key={cluster.id} className={s.item}>
        <div className={s.details}>
          <div className={s.identity}><ProviderBadge provider={cluster.provider} /><strong>{cluster.name}</strong></div>
          <p>{location(cluster)}</p>
          {cluster.kubernetes_version && <p>Kubernetes {cluster.kubernetes_version}</p>}
          {cluster.cloud_note && <p className={s.warning}>{cluster.cloud_note}</p>}
          {cluster.state === "error" && cluster.message && <p className={s.warning}>{cluster.message}</p>}
          <EnvironmentSelect cluster={cluster} />
        </div>
        <button type="button" aria-label={`Remove ${cluster.name}`} onClick={() => setRemoving(cluster)}>Remove</button>
      </li>)}
    </ul>}
    <p className={s.muted}>Production clusters ask you to type a name before a change. Who may change things on a cluster is set under <a href="#/settings/people">People and roles</a>.</p>
    <ImportKubeconfig />
    {removing && <RemoveClusterDialog cluster={removing} onClose={() => setRemoving(null)} focusAfterRemoval={heading}
      location={location(removing, true)} />}
  </section>;
}
