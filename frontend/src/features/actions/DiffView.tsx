import { useEffect, useRef, useState } from "react";
import { loadCodeMirror } from "./lazyCodeMirror";
import s from "./DiffView.module.css";

export const DIFF_UNAVAILABLE = "Couldn't load the diff. Reload the page to see it.";

/**
 * The change as the server rendered it (a Secret's values already masked there), before on the
 * left and after on the right, read-only. CodeMirror loads with the first diff.
 */
export function DiffView({ before, after, heads }: { before: string; after: string; heads?: [string, string] }) {
  const host = useRef<HTMLDivElement>(null);
  const wrap = heads !== undefined;
  const [state, setState] = useState<"loading" | "ready" | "failed">("loading");

  useEffect(() => {
    let mounted: { destroy: () => void } | null = null;
    let gone = false;
    setState("loading");
    loadCodeMirror().then(
      (cm) => {
        if (gone || !host.current) return;
        // Two whole objects side by side wrap, so a narrow screen shows every value.
        mounted = cm.mergeView(host.current, before, after, wrap);
        setState("ready");
      },
      () => {
        if (!gone) setState("failed");
      },
    );
    return () => {
      gone = true;
      mounted?.destroy();
    };
  }, [before, after, wrap]);

  // One side only (a delete, a create): the object itself, folded, with no empty pane beside it.
  const one = before === "" ? after : after === "" ? before : null;
  if (one !== null) {
    return (
      <details className={s.fold}>
        <summary>Show the object</summary>
        <pre className={`${s.single} mono`} tabIndex={0} aria-label="The object">{one}</pre>
      </details>
    );
  }
  return (
    <figure className={s.diff} aria-label="Changes">
      <div className={heads ? `${s.heads} ${s.named}` : s.heads} aria-hidden={heads ? undefined : true}>
        <span>{heads?.[0] ?? "Now"}</span>
        <span>{heads?.[1] ?? "After the change"}</span>
      </div>
      {state === "loading" && <p className={s.note} role="status">Loading the diff…</p>}
      {state === "failed" && <p className={`${s.note} ${s.bad}`} role="alert">{DIFF_UNAVAILABLE}</p>}
      <div ref={host} className={`${s.view} mono`} hidden={state !== "ready"} />
    </figure>
  );
}
