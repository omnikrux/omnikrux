import { useState } from "react";
import type { Cluster, ClusterState, KindInfo, NodePool } from "../../api/types";
import { ClusterLock, ProductionChip } from "../actions/ClusterLock";
import { clusterPoolSummary, countNoun, hasStatus, type Territory } from "./model";
import { PROVIDER_CODE, ProviderBadge, knownProvider } from "./ProviderBadge";
import s from "./ClusterBand.module.css";
import pc from "./provider.module.css";

function serverHost(server: string | null | undefined): string | null {
  if (!server) return null;
  try {
    return new URL(server).host || server;
  } catch {
    return server;
  }
}

// not CLOUD_PROVIDERS: that table is for the settings screens and would load at startup
const CLOUD_NAME: Partial<Record<Cluster["provider"], string>> = { aks: "Azure", eks: "AWS", gke: "Google Cloud", oke: "Oracle Cloud" };

/** The shared location on a cluster band, card or search result. */
export function bandLocation(cluster: Cluster, withVia = true): string {
  if (cluster.source === "cloud") {
    return [CLOUD_NAME[cluster.provider], cluster.region].filter(Boolean).join(" · ");
  }
  const host = serverHost(cluster.server);
  const original = cluster.original_server ? serverHost(cluster.original_server) : null;
  return [cluster.region, original && host && withVia ? `via ${host}` : host].filter(Boolean).join(" · ");
}

function poolsTitle(cluster: Territory["cluster"], summary: string): string {
  if (cluster.node_pools === null) return "The cloud provider didn't list this cluster's node pools.";
  return cluster.node_pools?.map(poolDetails).join("\n") || summary;
}

function poolDetails(pool: NodePool): string {
  const machines = [pool.count, pool.machine_type].filter((part) => part !== null && part !== "").join(" × ");
  const details = [machines, pool.version && `(${pool.version})`].filter(Boolean).join(" ");
  return details ? `${pool.name}: ${details}` : pool.name;
}

/** The first sentence of a message: the one short line the band shows. */
function firstSentence(message: string): string {
  const at = message.search(/[.!?](\s|$)/);
  return at === -1 ? message : message.slice(0, at + 1);
}

function Summary({ t, kind, shown, onToggle, emptyBy }: { t: Territory; kind: KindInfo; shown: boolean; onToggle: () => void; emptyBy?: { text: string; clear: () => void } }) {
  if (t.state === "error") {
    const message = t.message ?? "This cluster reported an error without details";
    // The cluster's own first sentence says what failed; the rest is one press away, by keyboard and touch too.
    const line = firstSentence(message);
    return (
      <>
        <span className={s.error} data-testid="band-error" title={message}>{line}</span>
        {message !== line && (
          <button type="button" className={s.details} aria-expanded={shown} onClick={onToggle}>Details</button>
        )}
      </>
    );
  }
  if (t.state === "syncing" && t.message) {
    // Retrying after a failure: keep the reason on screen until the retry succeeds or fails.
    return <span className={s.error} title={t.message}>{t.message}</span>;
  }
  if (t.state === "absent" && t.discoveryFailed) {
    // The cluster couldn't read the kind's API group: it may have the kind, so this is a failure.
    return <span className={s.error} data-testid="band-unlisted" title={t.discoveryFailed}>{t.discoveryFailed}</span>;
  }
  if (t.state === "absent") {
    // Not an error: this cluster just doesn't have the kind (a CRD that only some clusters install).
    const message = t.message ?? `This cluster doesn't serve ${kind.key}.`;
    return <span className={s.absent} data-testid="band-absent" title={message}>{message}</span>;
  }
  if (t.state === "unknown") return <span className={s.sum}>Not checked yet</span>;
  if (t.state !== "ready") return <span className={s.sum}>Connecting…</span>;
  if (t.total === 0) return <span className={s.sum} data-testid="band-summary">No {kind.plural_label} on this cluster</span>;
  if (t.inNamespace === 0) return <span className={s.sum} data-testid="band-summary">No {kind.plural_label} in namespace {t.namespace}</span>;
  if (t.rows.length === 0) {
    return (
      <>
        <span className={s.sum} data-testid="band-summary">No {kind.plural_label} match{emptyBy ? ` ${emptyBy.text}` : ". Clear a filter to see more."}</span>
        {emptyBy && <button type="button" className={s.retry} onClick={emptyBy.clear}>Clear filters</button>}
      </>
    );
  }
  // Health only for kinds that have a status worth judging; an event's type isn't one.
  const health = hasStatus(kind) && kind.key !== "events";
  return (
    <span className={s.sum} data-testid="band-summary">
      {t.namespace !== undefined ? `${t.inNamespace} of ${countNoun(kind, t.total)} in ${t.namespace}` : countNoun(kind, t.total)}
      {t.capped !== undefined && ` (newest ${t.capped.toLocaleString("en-US")} only)`}
      {health && (
        <>
          ,{" "}
          {t.failing > 0 ? <span className={s.failing}>{t.failing} failing</span> : "all healthy"}
        </>
      )}
    </span>
  );
}

export function ClusterBand({
  t,
  kind,
  onRetry,
  rowIndex,
  columnCount = kind.columns.length,
  metricsNote = null,
  emptyBy,
}: {
  t: Territory;
  kind: KindInfo;
  /** With the band's state: an absent kind is retried by asking the cluster for its kinds again. */
  onRetry: (clusterId: string, state: ClusterState) => void;
  rowIndex?: number;
  columnCount?: number;
  /** Why this cluster's CPU and memory columns have no numbers (metrics-server missing, not answering). */
  metricsNote?: string | null;
  emptyBy?: { text: string; clear: () => void };
}) {
  const { cluster } = t;
  const provider = knownProvider(cluster.provider);
  const host = serverHost(cluster.server);
  // Spec §11: say so when the console reaches the cluster at another address than the kubeconfig's.
  const original = cluster.original_server ? serverHost(cluster.original_server) : null;
  const loc = bandLocation(cluster, false);
  const nameTitle = original
    ? `${cluster.name}\nYour kubeconfig says ${original}, which inside the console's container is the container itself, so the console connects via ${host} instead.`
    : cluster.name;
  const version = cluster.kubernetes_version && `v${cluster.kubernetes_version.replace(/^v/, "")}`;
  const pools = clusterPoolSummary(cluster);
  const note = cluster.cloud_note;
  // What the line below the band says: the rest of an error, or why the address differs.
  const [shown, setShown] = useState<"error" | "address" | null>(null);
  const addressNote = original ? nameTitle.split("\n")[1] : null;
  const full = shown === "error" ? t.message : shown === "address" ? addressNote : null;
  const toggle = (what: "error" | "address") => setShown((now) => (now === what ? null : what));
  return (
    <div role="row" aria-rowindex={rowIndex} className={`${s.band} ${pc[provider]}${t.rows.length === 0 ? ` ${s.alone}` : ""}${full ? ` ${s.tall}` : ""}`} tabIndex={-1}>
      <div role="rowheader" aria-colspan={columnCount} className={s.cell}>
        <ProviderBadge provider={provider} large />
        <b className={s.name} title={cluster.name}>{cluster.name}</b>
        {loc && (addressNote
          ? <button type="button" className={`${s.loc} ${s.address}`} aria-label="Why this address" title={loc} aria-expanded={shown === "address"} onClick={() => toggle("address")}>{loc}</button>
          : <span className={s.loc} title={loc}>{loc}</span>)}
        {version && <span className={s.loc} title={version}>{version}</span>}
        {pools && <span className={s.loc} title={poolsTitle(cluster, pools)}>{pools}</span>}
        {cluster.environment === "production" && <ProductionChip />}
        {cluster.environment === "development" && <span className={`${s.env} ${s.dev}`}>Development</span>}
        <ClusterLock cluster={cluster} />
        <Summary t={t} kind={kind} emptyBy={emptyBy} shown={shown === "error"} onToggle={() => toggle("error")} />
        {metricsNote && t.state === "ready" && (
          <span className={s.metricsNote} data-testid="band-metrics" title={metricsNote}>{metricsNote}</span>
        )}
        {(t.state === "error" || t.state === "absent" || (t.state === "syncing" && t.message)) && (
          <button type="button" className={s.retry} onClick={() => onRetry(cluster.id, t.state)}>
            Retry
          </button>
        )}
        {full && <p className={s.full} role="note">{full}</p>}
        {note && <span className={s.cloudNote} title={note}>{note}</span>}
      </div>
      <span className={`${s.code}${t.state === "ready" ? "" : ` ${s.quiet}`}`} aria-hidden="true">{PROVIDER_CODE[provider]}</span>
    </div>
  );
}
