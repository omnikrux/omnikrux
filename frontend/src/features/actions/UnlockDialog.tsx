import { useRef, useState, type RefObject } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { failure, postEmpty } from "../../api/http";
import { CLUSTERS_QUERY_KEY } from "../../api/useClusters";
import cd from "../dock/ConfirmDialog.module.css";
import { ReviewSheet } from "../shell/ReviewSheet";
import { ProviderBadge, knownProvider } from "../territories/ProviderBadge";
import { ProductionChip } from "./ClusterLock";
import { ReasonField } from "./ReasonField";

export type LockedCluster = { id: string; name: string; provider: string; environment?: string };

export default function UnlockDialog({ cluster, opener, onClose }: {
  cluster: LockedCluster;
  opener: RefObject<HTMLElement | null>;
  onClose: (unlocked: boolean) => void;
}) {
  const queryClient = useQueryClient();
  /** Empty: the reason has the focus, not Cancel. */
  const first = useRef(null);
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const unlock = async () => {
    if (busy || !reason.trim()) return;
    setBusy(true);
    setError(null);
    try {
      await postEmpty(`/api/clusters/${encodeURIComponent(cluster.id)}/unlock`, { reason });
    } catch (err) {
      setError(failure(err));
      setBusy(false);
      return;
    }
    await queryClient.invalidateQueries({ queryKey: CLUSTERS_QUERY_KEY });
    onClose(true);
  };
  return (
    <ReviewSheet
      title={`Unlock ${cluster.name}`}
      provider={cluster.provider}
      first={first}
      restoreFocusTo={opener}
      where={
        <div className={cd.where}>
          <ProviderBadge provider={knownProvider(cluster.provider)} />
          <span className={cd.path}>{cluster.name}</span>
          {cluster.environment === "production" && <ProductionChip />}
        </div>
      }
      facts={[
        ["What changes", "You can make changes on this cluster for 30 minutes, with the rights you already have."],
        ["Who it reaches", "Only you, in this browser. It stays read only for everyone else, for agents and for API tokens."],
        ["When it ends", "After 30 minutes, when you lock it again or when you sign out. An open terminal closes then."],
      ]}
      pinned={<ReasonField value={reason} onChange={setReason} onEnter={() => void unlock()} disabled={busy} hint="The audit log keeps this." />}
      error={error}
      confirmLabel={busy ? "Unlocking…" : "Unlock"}
      onConfirm={() => void unlock()}
      onCancel={() => onClose(false)}
      busy={busy}
      disabled={!reason.trim()}
    />
  );
}
