import { useEffect, useId, useRef, useState, type RefObject } from "react";
import { createPortal } from "react-dom";
import { failure, needsReason } from "../../api/http";
import type { ActionTarget, Plan } from "../../api/types";
import { DialogShell } from "../dock/ConfirmDialog";
import cd from "../dock/ConfirmDialog.module.css";
import { ProviderBadge, knownProvider } from "../territories/ProviderBadge";
import s from "./ActionDialog.module.css";
import { PRODUCTION, typedHint, typeToConfirm } from "./ActionDialog";
import { DiffView } from "./DiffView";
import { ReasonField } from "./ReasonField";
import { discardPlans as discard, useActions } from "./useActions";

export interface DeleteSelection {
  key: string;
  uid: string;
  target: ActionTarget;
  clusterName: string;
}

type Review = { selection: DeleteSelection; plan: Plan } | { selection: DeleteSelection; error: string };
// waiting: asked, not deleted yet (a production change waits for a second person).
type Result = { key: string; ok: boolean; waiting?: boolean; message: string };

// Keep concurrent Kubernetes requests bounded when the list spans several clusters.
const REQUESTS_PER_BATCH = 5;

const plural = (kind: string, n: number) => n === 1 ? kind : /(s|x|ch|sh)$/.test(kind) ? `${kind}es` : /[^aeiou]y$/.test(kind) ? `${kind.slice(0, -1)}ies` : `${kind}s`;

export function BulkDeleteDialog({ selected, onClose, restoreFocusTo }: {
  restoreFocusTo?: RefObject<HTMLElement | null>;
  selected: readonly DeleteSelection[];
  onClose: (deleted: readonly string[]) => void;
}) {
  const id = useId();
  const first = useRef<HTMLButtonElement>(null);
  const applyInProgress = useRef(false);
  const actions = useActions();
  const [review, setReview] = useState<Review[] | null>(null);
  const [typed, setTyped] = useState<Record<string, string>>({});
  const [applying, setApplying] = useState(false);
  const [reason, setReason] = useState("");
  const [results, setResults] = useState<Result[] | null>(null);
  // Reviews made and not yet applied; closed on the server when the dialog goes.
  const open = useRef(new Set<string>());
  useEffect(() => {
    const reviews = open.current;
    return () => {
      discard(reviews);
      reviews.clear();
    };
  }, []);

  useEffect(() => {
    let cancelled = false;
    const load = async () => {
      const items: Review[] = [];
      for (let i = 0; i < selected.length && !cancelled; i += REQUESTS_PER_BATCH) {
        items.push(...await Promise.all(selected.slice(i, i + REQUESTS_PER_BATCH).map(async selection => {
          try {
            const plan = await actions.plan({
              action: "delete", target: selection.target, params: { expected_uid: selection.uid },
            });
            if (cancelled) discard([plan.plan_id]);
            else open.current.add(plan.plan_id);
            return { selection, plan };
          } catch (err) {
            return { selection, error: failure(err, "review deletion") };
          }
        })));
      }
      if (!cancelled) setReview(items);
    };
    // Let the first effect clean up before React's development replay makes requests.
    void Promise.resolve().then(load);
    return () => { cancelled = true; };
  }, [actions, selected]);

  useEffect(() => {
    if (results) first.current?.focus();
  }, [results]);

  // One reason for the lot: it is one task.
  const asks = review?.some(item => "plan" in item && item.plan.needs_reason) ?? false;
  const canApply = (!asks || reason.trim() !== "") && review !== null && results === null && !applying && review.every(item =>
    "plan" in item && item.plan.blocked.length === 0
    && (item.plan.confirm_text === null || typed[item.selection.key] === item.plan.confirm_text));

  const apply = async () => {
    if (!review || !canApply || applyInProgress.current) return;
    applyInProgress.current = true;
    setApplying(true);
    const outcomes: Result[] = [];
    for (let i = 0; i < review.length; i += REQUESTS_PER_BATCH) {
      outcomes.push(...await Promise.all(review.slice(i, i + REQUESTS_PER_BATCH).map(async item => {
        const { selection } = item;
        if ("error" in item) return { key: selection.key, ok: false, message: item.error };
        try {
          const confirm = item.plan.confirm_text === null ? undefined : typed[selection.key];
          open.current.delete(item.plan.plan_id);  // an apply uses the review up, whatever the outcome
          const out = await actions.apply(item.plan.plan_id, confirm, item.plan.needs_reason ? reason : undefined);
          const waiting = out.outcome === "pending";
          return { key: selection.key, ok: !waiting, waiting, message: out.message };
        } catch (err) {
          if (needsReason(err)) open.current.add(item.plan.plan_id); // not used up: discard it on close
          return { key: selection.key, ok: false, message: failure(err, "confirm deletion") };
        }
      })));
    }
    setResults(outcomes);
    setApplying(false);
  };

  const deleted = results?.filter(result => result.ok).map(result => result.key) ?? [];
  const waiting = results?.filter(result => result.waiting).length ?? 0;
  const close = () => onClose(deleted);
  // "ConfigMaps" once the reviews name one kind; "resources" until then and for a mix.
  const kinds = new Set(review?.map(item => "plan" in item ? item.plan.kind : null));
  const kind = kinds.size === 1 ? [...kinds][0] : null;
  const noun = kind ? plural(kind, selected.length) : selected.length === 1 ? "resource" : "resources";
  const production = review?.some(item => "plan" in item && item.plan.cluster.environment === "production") ?? false;
  const provider = review?.find(item => "plan" in item)?.plan.cluster.provider ?? "onprem";
  return createPortal(
    <DialogShell provider={provider}
      role="dialog" busy={applying} onCancel={close} first={first} restoreFocusTo={restoreFocusTo} labelledBy={`${id}-title`}
      onConfirm={results === null ? () => void apply() : undefined}
      className={s.dialog}>
      <h2 id={`${id}-title`} className={cd.title}>
        {results ? "Deletion results" : `Delete ${selected.length} ${noun}`}
      </h2>
      {production && <p className={s.production} data-tone="warn"><span className={`${s.env} ${s.prod}`}>Production</span>{PRODUCTION}</p>}
      <div className={s.scroll}>
      {review === null && <p role="status">Reviewing selected resources…</p>}
      {applying && <p role="status">Deleting selected resources…</p>}
      {results && <p role="status">{deleted.length} of {selected.length} deleted.{waiting > 0 && ` ${waiting} waiting for a second person to approve.`}</p>}
      {review && <ul className={s.bulkList}>
        {review.map((item, i) => {
          const { selection } = item;
          const plan = "plan" in item ? item.plan : null;
          const cluster = plan?.cluster.name ?? selection.clusterName;
          const target = plan?.target ?? selection.target;
          const name = plan ? `${plan.kind} ${target.name}` : target.name;
          const path = [cluster, target.namespace, name].filter(Boolean).join(" / ");
          const result = results?.[i];
          return <li key={selection.key} className={s.bulkItem}>
            <div className={s.bulkPath}>
              {plan && <ProviderBadge provider={knownProvider(plan.cluster.provider)} />}
              <strong>{path}</strong>
            </div>
            {result ? <p className={result.ok || result.waiting ? s.lead : cd.error}>{result.message}</p>
              : "error" in item ? <p className={cd.error}>{item.error}</p>
                : <>
                  {item.plan.summary.filter(line => line !== `Deletes ${item.plan.kind} ${item.plan.target.name}.`).map((line, i) => <p key={i} className={s.lead}>{line}</p>)}
                  {item.plan.warnings.filter(w => w !== PRODUCTION).map((line, i) => <p key={i} className={s.bulkWarning}>{line}</p>)}
                  {item.plan.diff && <details className={s.bulkDiff}>
                    <summary>Show what changes</summary>
                    <DiffView before={item.plan.diff.before} after={item.plan.diff.after} />
                  </details>}
                  {item.plan.blocked.map((line, i) => <p key={i} className={cd.error}>{line}</p>)}
                  {item.plan.confirm_text !== null && <><label className={s.typed}>
                    <span>{typeToConfirm(item.plan.confirm_text)}</span>
                    <input className={s.input} value={typed[selection.key] ?? ""} disabled={applying}
                      aria-describedby={`${id}-h-${i}`}
                      autoComplete="off" autoCapitalize="off" spellCheck={false}
                      onChange={event => {
                        const value = event.target.value;
                        setTyped(old => ({ ...old, [selection.key]: value }));
                      }} />
                  </label>
                  <span id={`${id}-h-${i}`} className={s.hint}>{typed[selection.key] === item.plan.confirm_text ? "" : typedHint("Delete", item.plan.confirm_text, typed[selection.key] ?? "")}</span></>}
                </>}
          </li>;
        })}
      </ul>}
      {review?.some(item => "error" in item || item.plan.blocked.length > 0) && (
        <p role="alert" className={cd.error}>Some resources couldn't be reviewed. Close this review and adjust your selection.</p>
      )}
      {asks && results === null && <ReasonField value={reason} onChange={setReason} onEnter={() => void apply()} disabled={applying} />}
      </div>
      <div className={s.actions}>
        <button ref={first} type="button" className={s.btn} onClick={close} disabled={applying}>{results ? "Close" : "Cancel"}</button>
        {results === null && <button type="button" className={`${s.btn} ${s.danger}`} onClick={() => void apply()} disabled={!canApply}>
          Delete {selected.length} {noun}
        </button>}
      </div>
    </DialogShell>,
    document.body,
  );
}
