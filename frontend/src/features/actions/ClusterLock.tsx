import { lazy, Suspense, useRef, useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { deleteEmpty, failure } from "../../api/http";
import type { Cluster } from "../../api/types";
import { CLUSTERS_QUERY_KEY } from "../../api/useClusters";
import { useCanChangeAnywhere } from "./access";
import type { LockedCluster } from "./UnlockDialog";
import s from "./ClusterLock.module.css";

// Opened on a press: not part of the startup.
const UnlockDialog = lazy(() => import("./UnlockDialog"));

/** The one production sign, on every page, drawer, dialog and terminal of a production cluster. */
export function ProductionChip({ title }: { title?: string }) {
  return <span className={s.prod} title={title}>Production</span>;
}

/** Beside a change or a terminal that a read-only cluster refused. */
export function UnlockButton({ cluster, className, onUnlocked }: { cluster: LockedCluster; className?: string; onUnlocked: () => void }) {
  const [asking, setAsking] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const close = (unlocked: boolean) => {
    setAsking(false);
    if (!unlocked) return;
    // This button goes with the refusal: the review it stands in keeps the keyboard.
    button.current?.closest<HTMLElement>("[aria-modal]")?.focus();
    onUnlocked();
  };
  return <>
    <button ref={button} type="button" className={className} onClick={() => setAsking(true)}>Unlock</button>
    {asking && <Suspense fallback={null}><UnlockDialog cluster={cluster} opener={button} onClose={close} /></Suspense>}
  </>;
}

/** Whether a read-only cluster is open for you, with the way to change that. Nothing on other clusters. */
export function ClusterLock({ cluster }: { cluster: Cluster }) {
  return cluster.read_only ? <Lock cluster={cluster} /> : null;
}

function Lock({ cluster }: { cluster: Cluster }) {
  const mayChange = useCanChangeAnywhere([cluster]);
  const queryClient = useQueryClient();
  const [asking, setAsking] = useState(false);
  const button = useRef<HTMLButtonElement>(null);
  const [error, setError] = useState<string | null>(null);
  const until = cluster.unlocked_until;
  const lock = async () => {
    setError(null);
    try {
      await deleteEmpty(`/api/clusters/${encodeURIComponent(cluster.id)}/unlock`);
    } catch (err) {
      setError(failure(err));
    }
    await queryClient.invalidateQueries({ queryKey: CLUSTERS_QUERY_KEY });
  };
  return (
    <span className={s.lock}>
      <span className={s.state}>
        {until ? `Unlocked until ${new Date(until).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", hour12: false })}` : "Read only"}
      </span>
      {/* One button for both, so it keeps the focus when the state changes. */}
      {mayChange && (
        <button ref={button} type="button" className={s.btn} aria-label={`${until ? "Lock again" : "Unlock"}: ${cluster.name}`}
          onClick={() => (until ? void lock() : setAsking(true))}>
          {until ? "Lock again" : "Unlock"}
        </button>
      )}
      {error && <span className={s.error} role="alert">{error}</span>}
      {asking && <Suspense fallback={null}><UnlockDialog cluster={cluster} opener={button} onClose={() => setAsking(false)} /></Suspense>}
    </span>
  );
}
