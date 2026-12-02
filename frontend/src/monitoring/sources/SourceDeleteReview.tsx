import type { RefObject } from "react";
import { DeleteReviewDialog } from "../DeleteReviewDialog";
import type { SourceDeleteReviewOut } from "../api/types";

const listed = (refs: { name: string; owner: string }[]) => refs.map((r) => `${r.name} (${r.owner})`).join(", ");

/** Asks before a source is deleted: who loses it and what stops getting data, then Delete source or Cancel. */
export function SourceDeleteReview({ review, busy, error, restoreFocusTo, onCancel, onConfirm }: {
  review: SourceDeleteReviewOut;
  busy: boolean;
  error: string | null;
  restoreFocusTo: RefObject<HTMLElement | null>;
  onCancel(): void;
  onConfirm(): void;
}) {
  const names = review.projects.map((p) => p.name).join(", ");
  return (
    <DeleteReviewDialog title={`Delete source ${review.name}?`} action="Delete source" busy={busy} error={error}
      restoreFocusTo={restoreFocusTo} onCancel={onCancel} onConfirm={onConfirm}>
      <p>{review.projects.length > 0 ? `Projects that use it lose it: ${names}.` : "No project uses it."}</p>
      {(review.dashboards?.length ?? 0) > 0 && <p>{`Dashboards that stop getting data from it: ${listed(review.dashboards ?? [])}.`}</p>}
      {(review.alert_rules?.length ?? 0) > 0 && <p>{`Alert rules that can't check it any more: ${listed(review.alert_rules ?? [])}.`}</p>}
    </DeleteReviewDialog>
  );
}
