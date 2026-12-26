import { useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure, patchJson } from "../../api/http";
import type { Cluster, Environment } from "../../api/types";
import { CLUSTERS_QUERY_KEY, retryCluster, useClusters } from "../../api/useClusters";
import { useCan } from "../../api/useCan";
import { useInstalled } from "../shell/installedApps";
import { ProviderBadge } from "../territories/ProviderBadge";
import { ImportKubeconfig } from "./ImportKubeconfig";
import { RemoveClusterDialog } from "./RemoveClusterDialog";
import s from "./CloudSettings.module.css";
import h from "./HubSettings.module.css";
import { RowMenu, SettingsCard, SettingsPage, pageStyles as ps } from "./page";

function location(cluster: Cluster, confirmation = false): string {
  if (cluster.source === "cloud") return [cluster.cloud?.account_name ?? "Cloud account", cluster.region].filter(Boolean).join(" · ");
  const source = cluster.source === "upload" ? "uploaded kubeconfig" : "kubeconfig file";
  const detail = confirmation ? `Context ${cluster.context_name}` : cluster.original_server ?? cluster.server;
  return [source, detail].filter(Boolean).join(" · ");
}

const ENVIRONMENTS: [Environment, string][] = [["unknown", "Not set"], ["development", "Development"], ["production", "Production"]];

/** Production asks for a typed name before every change, so it can't rest on a guess from the name. */
function ClusterSettings({ cluster }: { cluster: Cluster }) {
  const queryClient = useQueryClient();
  const [error, setError] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  async function save(change: { environment: Environment } | { read_only: boolean }) {
    setSaving(true);
    setError(null);
    try {
      await patchJson<Cluster>(`/api/clusters/${encodeURIComponent(cluster.id)}`, change);
    } catch (err) {
      setError(failure(err));
    }
    await queryClient.invalidateQueries({ queryKey: CLUSTERS_QUERY_KEY });
    setSaving(false);
  }
  return <>
    <label className={h.envPick}>Environment
      <select aria-label={`Environment of ${cluster.name}`} value={cluster.environment} disabled={saving}
        onChange={e => void save({ environment: e.target.value as Environment })}>
        {ENVIRONMENTS.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
      </select>
    </label>
    <label className={h.envPick}>
      <input type="checkbox" role="switch" className="okx-switch" aria-label={`Read only until someone unlocks it: ${cluster.name}`}
        checked={cluster.read_only ?? false} disabled={saving} onChange={e => void save({ read_only: e.target.checked })} />
      Read only until someone unlocks it
    </label>
    {error && <p className={s.warning} role="alert">{error}</p>}
  </>;
}

function CheckAgain({ id }: { id: string }) {
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  async function check() {
    setBusy(true);
    setError(null);
    try {
      await retryCluster(id);
      await queryClient.invalidateQueries({ queryKey: CLUSTERS_QUERY_KEY });
    } catch (err) {
      setError(failure(err));
    }
    setBusy(false);
  }
  return <>
    <button type="button" disabled={busy} onClick={() => void check()}>Check again</button>
    {error && <p className={s.warning} role="alert">{error}</p>}
  </>;
}

export function ClustersSection() {
  const kubeInstalled = useInstalled().has("kubernetes");
  const mayOpenPeople = useCan("omnikrux", "viewer");
  const clusters = useClusters();
  const heading = useRef<HTMLHeadingElement>(null);
  const [removing, setRemoving] = useState<Cluster | null>(null);
  const [importing, setImporting] = useState(false);
  const toggle = <button type="button" className={h.primary} aria-expanded={importing} onClick={() => setImporting(v => !v)}>Add from a kubeconfig</button>;

  return <div id="clusters" role="group" aria-label="Clusters" ref={heading} tabIndex={-1} className={ps.focus}>
    <SettingsPage title="Clusters" hint="The clusters OmniKrux can reach. Production clusters ask you to type a name before a change." action={(clusters.data ? clusters.data.length > 0 : clusters.isError) ? toggle : undefined}>
    {clusters.isPending && <p className={s.muted}>Loading clusters…</p>}
    {clusters.isError && <p className={s.warning} role="alert">{failure(clusters.error)} <button type="button" data-reads onClick={() => void clusters.refetch()}>Retry clusters</button></p>}
    {clusters.data?.length === 0 && <SettingsCard><div className={ps.empty}><p>No clusters in OmniKrux yet.</p><p className={ps.hint}>{kubeInstalled ? "Add one from a kubeconfig, or connect a cloud account and the Kubernetes app finds its clusters." : "Add one from a kubeconfig."}</p>{toggle}</div></SettingsCard>}
    {!!clusters.data?.length && <SettingsCard padded={false}>
      <div role="list" aria-label="Clusters in OmniKrux">
      {clusters.data.map(cluster => <div role="listitem" key={cluster.id} className={ps.row}>
        <div className={ps.who}>
          <ProviderBadge provider={cluster.provider} />
          <div>
            <b>{cluster.name}</b>
            <small>{location(cluster)}</small>
            {cluster.kubernetes_version && <small>Kubernetes {cluster.kubernetes_version}</small>}
            {cluster.cloud_note && <small className={h.warnText}>{cluster.cloud_note}</small>}
            {cluster.state === "error" && <small className={h.warnText}>{`Unreachable${cluster.message ? `: ${cluster.message}` : "."}`}</small>}
          </div>
        </div>
        <span className={ps.control}>
          {cluster.state === "error" && <CheckAgain id={cluster.id} />}
          <ClusterSettings cluster={cluster} />
          <RowMenu name={cluster.name} items={[{ id: "remove", label: "Remove", danger: true, onSelect: () => setRemoving(cluster) }]} />
        </span>
      </div>)}
      </div>
    </SettingsCard>}
    <p className={ps.hint}>Who may change things on a cluster is set under {mayOpenPeople ? <a href="#/settings/people">People and roles</a> : "People and roles"}.</p>
    <ImportKubeconfig open={importing} />
    {removing && <RemoveClusterDialog cluster={removing} onClose={() => setRemoving(null)} focusAfterRemoval={heading}
      location={location(removing, true)} />}
    </SettingsPage>
  </div>;
}
