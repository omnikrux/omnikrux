// What a panel says instead of a chart: waiting, no query, no data, or why it failed.
import { useEffect, useState } from "react";
import s from "./DashboardGrid.module.css";

const SLOW_MS = 6000;

export const PANEL_COPY = {
  loading: "Loading…",
  slow: "Still loading. A shorter time range is faster.",
  noQuery: "This panel has no query yet.",
  empty: "No data in this time range.",
  unreachable: "Source unreachable",
  error: "Query error",
  notRead: "Can't read this panel",
  big: "Too much data",
} as const;

/** A quiet one-line state: loading, no query, no data, or why there is no data (`reason`). */
export function PanelNote({ text, busy = false, reason = false }: { text: string; busy?: boolean; reason?: boolean }) {
  return (
    <div className={s.note} aria-busy={busy || undefined}>
      {/* A long reason is clamped, never scrolled (nothing to reach by keyboard); the whole sentence
          stays in the text for screen readers and in the title on hover. */}
      <p className={reason ? `${s.noteText} ${s.noteReason}` : s.noteText} data-empty-reason={reason || undefined}
        title={reason ? text : undefined}>{text}</p>
    </div>
  );
}

/** Loading, and after a few seconds a hint: a wide time range on a big source (Loki) can take half a minute. */
export function PanelLoading() {
  const [slow, setSlow] = useState(false);
  useEffect(() => {
    const t = setTimeout(() => setSlow(true), SLOW_MS);
    return () => clearTimeout(t);
  }, []);
  return <PanelNote text={slow ? PANEL_COPY.slow : PANEL_COPY.loading} busy />;
}

/**
 * A failure: what kind, the first reason in the tool's or OmniKrux's words, and Try again when it may
 * pass. `compact`: the page already says why once (no source answers), so only the kind shows; the
 * reason stays in its title and description, so no panel loses it for assistive technology.
 */
export function PanelFailure({ kind, reason, onRetry, compact = false }: {
  kind: "unreachable" | "error" | "big";
  reason: string | undefined;
  onRetry?(): void;
  compact?: boolean;
}) {
  if (compact) {
    return (
      <div className={`${s.failure} ${s.failureCompact}`} data-kind={kind} data-compact=""
        title={reason || undefined} aria-description={reason || undefined}>
        <h3 className={s.failureTitle}>{PANEL_COPY[kind]}</h3>
      </div>
    );
  }
  // The service itself didn't answer (the hub's "… is not responding"): the query isn't wrong.
  const title = kind === "error" && reason !== undefined && /is not responding\.?$/.test(reason) ? PANEL_COPY.notRead : PANEL_COPY[kind];
  return (
    <div className={s.failure} data-kind={kind}>
      <h3 className={s.failureTitle}>{title}</h3>
      {reason && <p className={s.failureReason}>{reason}</p>}
      {onRetry && <button type="button" className={s.retry} onClick={onRetry}>Try again</button>}
    </div>
  );
}

/** An empty panel whose reason is still being checked: nothing yet, said to be busy (Q12). */
export function PanelWait() {
  return <div className={s.note} aria-busy="true" data-empty-wait="" />;
}
