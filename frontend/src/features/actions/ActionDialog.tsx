import { useId, useRef, useState, type ReactNode } from "react";
import { failure, HttpError, needsReason } from "../../api/http";
import type { Plan } from "../../api/types";
import { ReviewSheet } from "../shell/ReviewSheet";
import { ProviderBadge, knownProvider } from "../territories/ProviderBadge";
import cd from "../dock/ConfirmDialog.module.css";
import { DiffView } from "./DiffView";
import { ReasonField } from "./ReasonField";
import { DrainOptions, type DrainFlags } from "./forms";
import { DrainProgress } from "./DrainProgress";
import { useActions, type ActionOutcome } from "./useActions";
import s from "./ActionDialog.module.css";

/** pipeline.py PRODUCTION and TYPE_TO_CONFIRM, word for word. */
export const PRODUCTION = "This is a production cluster.";
export const typeToConfirm = (name: string) => `Type ${name} to confirm`;

/** Applies that take something away get the danger colour on their button. */
const DESTRUCTIVE = new Set(["delete", "drain", "evict", "uninstall"]);

/**
 * Where a review's focus starts: never on the button that writes to the cluster, so an Enter
 * pressed as it opens cancels. The name field wherever a name must be typed (it applies nothing
 * until the name matches exactly), Cancel otherwise and when the change can't be applied.
 */
export function reviewFocus(plan: Pick<Plan, "blocked" | "confirm_text">): "cancel" | "typed" {
  return plan.confirm_text !== null && plan.blocked.length === 0 ? "typed" : "cancel";
}

/** The line under the typed field: why the button is off, in words. */
export function typedHint(label: string, name: string, typed: string): string {
  if (typed !== name && typed.toLowerCase() === name.toLowerCase()) return "Capitals must match too.";
  return `${label} stays off until you type ${name} exactly.`;
}

type Failure = { message: string; review: boolean };

/**
 * Reviews one plan and applies it. Everything it names comes from the plan, never from what is
 * selected now: the provider, `cluster / namespace / kind name`, the environment. Apply sends the
 * plan id and, where the plan asks for it, the typed name; nothing else. A conflict (409) or a
 * plan that expired or was used (404) keeps the dialog open with "Review again". It closes with
 * what the change did in the server's words (`onDone(outcome)`), or with nothing when cancelled.
 */
export function ActionDialog({
  plan,
  onDone,
  onReview,
  options,
  renderProgress,
  origin,
}: {
  plan: Plan;
  onDone: (outcome?: ActionOutcome) => void;
  /** Plans the same change again, with `params` changed (a drain's options); rejects with the server's words. */
  onReview: (params?: Record<string, unknown>) => Promise<void>;
  /**
   * Options shown in the review (in place of a drain's); `review(params)` plans it again with them.
   * Called as a plain function, not rendered as a component: it must not use hooks. Return an
   * element (e.g. `<InstallSettingsPanel …/>`) whose own body uses them.
   */
  options?: (ctx: { busy: boolean; review(params: Record<string, unknown>): Promise<boolean> }) => ReactNode;
  /**
   * The body once the apply started a job; a drain's progress when left out. Called as a plain
   * function: it must not use hooks; return an element (e.g. `<InstallProgress …/>`) that does.
   */
  renderProgress?: (p: { jobId: string; onClose(): void; onOutcome(o: ActionOutcome | null): void }) => ReactNode;
  /** Why the Assistant prepared this change (its `WhyPrepared`), when it did. */
  origin?: ReactNode;
}) {
  const id = useId();
  const actions = useActions();
  const typedRef = useRef<HTMLInputElement>(null);
  // Read once, on open: a review planned again keeps the focus where it is.
  const [focus] = useState(() => reviewFocus(plan));
  /** An apply on its way: a second confirm in the same moment never sends it twice. */
  const applying = useRef(false);
  const [typed, setTyped] = useState("");
  const [reason, setReason] = useState("");
  const [asked, setAsked] = useState(false); // the switch went on after this review
  const [phase, setPhase] = useState<"idle" | "applying" | "reviewing">("idle");
  const [error, setError] = useState<Failure | null>(null);
  /** A job the apply started (a drain, an install…): its id, and what the apply said when it started it. */
  const [started, setStarted] = useState<{ jobId: string; message: string } | null>(null);
  /** How that job ended (or that it is lost), once its progress says so. */
  const ended = useRef<ActionOutcome | null>(null);

  // A new plan (reviewed again) starts clean: the name is typed again for it.
  const [shown, setShown] = useState(plan.plan_id);
  if (shown !== plan.plan_id) {
    setShown(plan.plan_id);
    setTyped("");
    setError(null);
  }

  const { cluster, target } = plan;
  const production = cluster.environment === "production";
  const warnings = plan.warnings.filter((w) => w !== PRODUCTION);
  const typedOk = plan.confirm_text === null || typed === plan.confirm_text;
  const busy = phase !== "idle";
  const asks = plan.needs_reason || asked;
  const reasonOk = !asks || reason.trim() !== "";
  const canApply = !busy && plan.blocked.length === 0 && typedOk && reasonOk && !error?.review;

  const apply = async () => {
    if (!canApply || applying.current) return;
    applying.current = true;
    setPhase("applying");
    setError(null);
    try {
      const out = await actions.apply(plan.plan_id, plan.confirm_text === null ? undefined : typed, asks ? reason : undefined);
      if (out.outcome === "started" && out.job_id) {
        setStarted({ jobId: out.job_id, message: out.message });
        setPhase("idle");
        return;
      }
      onDone({ message: out.message, tone: "ok" });
    } catch (err) {
      const review = err instanceof HttpError && (err.status === 409 || err.status === 404);
      if (needsReason(err)) setAsked(true);
      setError({ message: failure(err), review });
      setPhase("idle");
    } finally {
      applying.current = false;
    }
  };

  /** Plans again; false (with the reason shown) when that failed. */
  const review = async (params?: Record<string, unknown>): Promise<boolean> => {
    setPhase("reviewing");
    setError(null);
    try {
      await onReview(params);
      return true;
    } catch (err) {
      setError({ message: failure(err), review: params === undefined || params.rebase === true });
      return false;
    } finally {
      setPhase("idle");
    }
  };

  // Closing a started job's progress, however: say how it ended, or that it was started and carries on.
  const close = () => {
    if (started === null) onDone();
    else onDone(ended.current ?? { message: started.message, tone: "ok" });
  };

  let body: ReactNode;
  if (started !== null) {
    const p = { jobId: started.jobId, onClose: close, onOutcome: (o: ActionOutcome | null) => { ended.current = o; } };
    body = renderProgress ? renderProgress(p) : <DrainProgress {...p} />;
  } else {
    body = (
      <>
        {plan.summary.length > 0 && (
          <ul className={s.summary} id={`${id}-b`}>
            {plan.summary.map((line, i) => (
              <li key={i} className={i === 0 ? s.lead : s.item}>
                {line}
              </li>
            ))}
          </ul>
        )}
        {(warnings.length > 0 || plan.blocked.length > 0) && (
          <ul className={s.notes}>
            {plan.blocked.map((line) => (
              <li key={`b:${line}`} className={s.note} data-tone="bad">
                <span className={s.shape} aria-hidden="true" />
                {line}
              </li>
            ))}
            {warnings.map((line) => (
              <li key={`w:${line}`} className={s.note} data-tone="warn">
                <span className={s.shape} aria-hidden="true" />
                {line}
              </li>
            ))}
          </ul>
        )}
        {options ? options({ busy, review }) : plan.action === "drain" && (
          <DrainOptions disabled={busy} onChange={(flags: DrainFlags) => review({ ...flags })} />
        )}
        {plan.diff && <DiffView before={plan.diff.before} after={plan.diff.after} />}
        {plan.confirm_text !== null && (
          <div className={s.typedBox}>
          <label className={s.typed}>
            <span>{typeToConfirm(plan.confirm_text)}</span>
            <input
              ref={typedRef}
              aria-describedby={`${id}-h`}
              className={s.input}
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              onKeyDown={(e) => {
                // Plain Enter only: Ctrl+Enter is the dialog's, and a held Enter never applies.
                if (e.key === "Enter" && !e.ctrlKey && !e.metaKey && !e.altKey && !e.repeat) {
                  e.preventDefault();
                  void apply();
                }
              }}
              autoComplete="off"
              autoCapitalize="off"
              spellCheck={false}
              disabled={busy}
            />
          </label>
          <span id={`${id}-h`} className={s.hint}>{typedOk ? "" : typedHint(plan.apply_label, plan.confirm_text, typed)}</span>
          </div>
        )}
        {asks && plan.blocked.length === 0 && (
          <ReasonField value={reason} onChange={setReason} onEnter={() => void apply()} disabled={busy} />
        )}
      </>
    );
  }

  return (
    <ReviewSheet
      // Not portaled: the review stays where its host put it.
      portal={false}
      origin={origin}
      provider={cluster.provider}
      busy={busy}
      onCancel={close}
      onConfirm={started === null ? () => void apply() : undefined}
      first={focus === "typed" ? typedRef : undefined}
      describedBy={plan.summary.length > 0 ? `${id}-b` : undefined}
      wide={!!plan.diff}
      title={plan.title}
      where={
        <div className={cd.where}>
          <ProviderBadge provider={knownProvider(cluster.provider)} />
          <span className={`${cd.path} ${s.path}`} data-testid="action-where">
            {cluster.name}
            <span className={s.sep}> / </span>
            {target.namespace !== null && (
              <>
                {target.namespace}
                <span className={s.sep}> / </span>
              </>
            )}
            <span className={s.kind}>{plan.kind}</span> <span className={s.name}>{target.name}</span>
          </span>
          {production && <span className={`${s.env} ${s.prod}`}>Production</span>}
          {cluster.environment === "development" && <span className={`${s.env} ${s.dev}`}>Development</span>}
        </div>
      }
      warning={
        production && (
          <p className={s.production} data-tone="warn">
            {PRODUCTION}
          </p>
        )
      }
      error={started === null && error?.message}
      // The footer goes once a job runs: its progress has its own way out.
      confirmLabel={started !== null ? undefined : phase === "applying" ? "Applying…" : plan.apply_label}
      danger={DESTRUCTIVE.has(plan.action)}
      disabled={!canApply}
      extra={
        error?.review && (
          <button type="button" className={`${s.btn} ${s.again}`} onClick={() => void review(plan.action === "edit" ? { rebase: true } : undefined)} disabled={busy}>
            {phase === "reviewing" ? "Reviewing…" : "Review again"}
          </button>
        )
      }
    >
      {body}
    </ReviewSheet>
  );
}
