import { lazy, Suspense, useId, useLayoutEffect, useMemo, useRef, type RefObject } from "react";
import type { ResourceRow } from "../../api/types";
import { retryCluster } from "../../api/useClusters";
import type { TabNav } from "../shell/browserHistory";
import { kindView, type KubeView } from "../shell/workspace";
import { NO_FILTER, rowKey, statusClass, type Territory } from "../territories/model";
import { connectionProblem } from "./incidentHealth";
import s from "./AttentionQueue.module.css";

// Lazy: the tiles are kept out of the startup bundle (560 000 byte budget); the page frame shows at once.
const ClusterTile = lazy(() => import("./ClusterTile").then(m => ({ default: m.ClusterTile })));

export function AttentionQueue({ territories, nav, paneActive, searchRef, loading, now, sees }: {
  territories: Territory[]; now: Date; sees: boolean; nav: TabNav<KubeView>; paneActive: boolean;
  searchRef: RefObject<HTMLInputElement | null>; loading: boolean;
}) {
  const saved = nav.view.page === "home" ? nav.view.attention : undefined;
  const section = useRef<HTMLElement>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const focused = useRef<HTMLElement | null>(null);
  const restored = useRef(false);
  const id = useId();
  const { ready, tiles, count, unavailable } = useMemo(() => {
    const ready = territories.filter(t => t.state === "ready");
    // Unhealthy first: unreachable, then most failing, then warnings, then the rest by name.
    const rank = (t: Territory) => connectionProblem(t) ? 0 : t.state === "ready" && t.failing > 0 ? 1 : t.state === "ready" && t.rows.some(r => statusClass(r) === "warn") ? 2 : t.state === "ready" ? 4 : 3;
    return {
      ready,
      tiles: [...territories].sort((a, b) => rank(a) - rank(b) || (rank(a) === 1 ? b.failing - a.failing : 0) || a.cluster.name.localeCompare(b.cluster.name)),
      count: ready.reduce((n, t) => n + t.failing, 0),
      unavailable: territories.filter(t => connectionProblem(t)),
    };
  }, [territories]);
  const partial = ready.length !== territories.length;
  const returning = useRef(false);
  useLayoutEffect(() => {
    if (!paneActive) { restored.current = true; return; }
    const fallback = () => (heading.current ?? searchRef.current)?.focus();
    if (saved && !restored.current) {
      if (!returning.current) {
        returning.current = true;
        fallback();
      }
      const home = territories.find(t => t.cluster.id === saved.clusterId);
      const known = !loading && (!home || home.state === "ready" || connectionProblem(home) !== null);
      if (known) {
        restored.current = true;
        if (document.activeElement === heading.current || document.activeElement === searchRef.current) {
          const target = Array.from(section.current?.querySelectorAll<HTMLElement>("[data-attention-target]") ?? []).find(el => el.dataset.attentionTarget === saved.target);
          (target ?? heading.current ?? searchRef.current)?.focus();
        }
      }
    } else if (focused.current && !focused.current.isConnected && (document.activeElement === document.body || document.activeElement === null)) fallback();
  });
  const remember = (target: string, clusterId: string) => nav.navigate(v => v.page === "home" ? { ...v, attention: { expanded: false, target, clusterId } } : v, "replace");
  const openCluster = (t: Territory, kind = "pods", failing = false) => {
    remember(`${failing ? "all" : "cluster"}:${t.cluster.id}`, t.cluster.id);
    nav.navigate(v => ({ ...kindView(v, kind, [t.cluster.id]), filters: { ...NO_FILTER, status: failing ? "failing" : "all" } }), "push");
  };
  // The watch reports the cluster's new state; a failed request leaves the tile as it was.
  const retry = (t: Territory) => { retryCluster(t.cluster.id).catch((err: unknown) => console.error(`Retry for cluster ${t.cluster.id} failed:`, err)) };
  const openPod = (row: ResourceRow) => {
    remember(rowKey(row.cluster_id, row.uid), row.cluster_id);
    nav.navigate(v => ({ ...kindView(v, "pods", [row.cluster_id]), filters: { ...NO_FILTER, namespace: row.namespace }, selected: { clusterId: row.cluster_id, uid: row.uid }, open: true, fromAttention: { clusterId: row.cluster_id, uid: row.uid, namespace: row.namespace } }), "push");
  };
  if (loading || !territories.length) return null;
  return <section ref={section} aria-labelledby={`${id}-heading`} className={s.queue} onFocusCapture={e => { focused.current = e.target as HTMLElement; }}>
    <h2 id={`${id}-heading`} ref={heading} className={s.heading} tabIndex={-1}>Clusters</h2>
    {partial && ready.length > 0 && <p className={s.note}>{[
      unavailable.length > 0 && `${unavailable.length} of ${territories.length} clusters can't be reached.`,
      territories.length - ready.length - unavailable.length > 0 && `Still loading ${territories.length - ready.length - unavailable.length} of ${territories.length} clusters.`,
      "Counts cover the others.",
    ].filter(Boolean).join(" ")}</p>}
    <p className={s.summary} role="status">{count > 0 ? `${count} failing Pods across ${tiles.filter(t => t.failing > 0).length} of ${territories.length} clusters` : !partial ? "No failing Pods" : !ready.length && unavailable.length === territories.length ? "Pod status unavailable" : "Waiting for live pod status"}</p>
    <Suspense fallback={<p role="status" className={s.note}>Loading clusters…</p>}><div className={s.grid}>
      {tiles.map(t => <ClusterTile key={t.cluster.id} territory={t} now={now} go={{ open: openCluster, openFailing: t => openCluster(t, "pods", true), openPod, retry }} />)}
      {sees && <a className={s.connect} href="#/settings/cloud-accounts"><b>Connect an account</b><span>Cloud clusters appear here once an account is connected.</span></a>}
    </div></Suspense>
  </section>;
}
