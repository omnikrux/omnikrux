import { useId, useRef, useState, type ReactNode } from "react";
import { failure, HttpError, needsReason } from "../../api/http";
import type { Plan } from "../../api/types";
import { ReviewSheet } from "../shell/ReviewSheet";
import { ProviderBadge, knownProvider } from "../territories/ProviderBadge";
import cd from "../dock/ConfirmDialog.module.css";
import { ProductionChip, UnlockButton } from "./ClusterLock";
import { DiffView } from "./DiffView";
import { ReasonField } from "./ReasonField";
import type { DrainFlags } from "./forms";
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
 * until the name matches exactly), Cancel otherwise and when the change can't be applied. A
 * Monitoring uninstall keeps its own rule: it opens on Cancel.
 */
export function reviewFocus(plan: Pick<Plan, "action" | "blocked" | "confirm_text">): "cancel" | "typed" {
  return plan.confirm_text !== null && plan.action !== "uninstall" && plan.blocked.length === 0 ? "typed" : "cancel";
}

/** The line under the typed field: why the button is off, in words. */
export function typedHint(label: string, name: string, typed: string): string {
  if (typed !== name && typed.toLowerCase() === name.toLowerCase()) return "Capitals must match too.";
  return `${label} stays off until you type ${name} exactly.`;
}

/** The drain risks the plan words in one block: its count, the names after the first line, and the option that accepts it. */
const RISKS = [
  { re: /^\d+ pods? (aren't|isn't) managed by a controller/, flag: "force", label: "Evict pods without a controller" },
  { re: /^\d+ pods? keeps? data in emptyDir/, flag: "delete_emptydir_data", label: "Delete emptyDir data" },
] as const;

type Failure = { message: string; review: boolean; locked?: boolean };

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
  const [flags, setFlags] = useState<DrainFlags>({ force: false, delete_emptydir_data: false });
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
      onDone({ message: out.message, tone: "ok", ...(out.opens ? { link: out.opens } : {}) });
    } catch (err) {
      const review = err instanceof HttpError && (err.status === 409 || err.status === 404);
      if (needsReason(err)) setAsked(true);
      setError({ message: failure(err), review, locked: err instanceof HttpError && err.code === "cluster_locked" });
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
      setError({ message: failure(err), review: params === undefined });
      return false;
    } finally {
      setPhase("idle");
    }
  };

  /** A drain option: planned again with it; a failed review puts the box back. */
  const toggleFlag = async (key: keyof DrainFlags, on: boolean) => {
    const before = flags;
    const next = { ...flags, [key]: on };
    setFlags(next);
    if (!(await review({ ...next }))) setFlags(before);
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
        {plan.summary.length > 0 && <Summary plan={plan} id={`${id}-b`} />}
        {(warnings.length > 0 || plan.blocked.length > 0) && (
          <ul className={s.notes}>
            {noteRows(plan, warnings).map((n) => (
              <Note key={n.key} line={n.line} tone={n.tone} plan={plan} flags={flags} busy={busy} onFlag={toggleFlag} />
            ))}
          </ul>
        )}
        {options?.({ busy, review })}
        {plan.diff && <DiffView before={plan.diff.before} after={plan.diff.after} />}
      </>
    );
  }

  // The name and the reason stay under the scrolling body, next to the buttons.
  const pinned = started === null && (
    <>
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

  return (
    <ReviewSheet
      // Not portaled: the review stays where its host put it.
      portal={false}
      origin={origin}
      provider={cluster.provider}
      busy={busy}
      pinned={pinned}
      onCancel={close}
      onConfirm={started === null ? () => void apply() : undefined}
      first={focus === "typed" ? typedRef : undefined}
      describedBy={plan.summary.length > 0 && !(repeatsTitle(plan) && plan.summary.length === 1) ? `${id}-b` : undefined}
      wide={!!plan.diff && plan.diff.before !== "" && plan.diff.after !== ""}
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
            <span className={s.kind}>{plan.kind}</span>
          </span>
          {cluster.environment === "development" && <span className={`${s.env} ${s.dev}`}>Development</span>}
        </div>
      }
      warning={
        production && (
          <p className={s.production} data-tone="warn">
            <ProductionChip />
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
        error?.review ? (
          <button type="button" className={`${s.btn} ${s.again}`} onClick={() => void review()} disabled={busy}>
            {phase === "reviewing" ? "Reviewing…" : "Review again"}
          </button>
        ) : error?.locked && (
          <UnlockButton cluster={cluster} className={`${s.btn} ${s.again}`} onUnlocked={() => setError(null)} />
        )
      }
    >
      {body}
    </ReviewSheet>
  );
}

/** "Deletes Pod web-1." under the title "Delete Pod web-1" says nothing more. */
function repeatsTitle(plan: Plan): boolean {
  return plan.action === "delete" && plan.summary[0]?.replace(/^Deletes /, "Delete ").replace(/\.$/, "") === plan.title;
}

/** The sentence of the change; a drain's pods and a delete's effects get the shape each needs. */
function Summary({ plan, id }: { plan: Plan; id: string }) {
  const [lead, ...rest] = plan.summary;
  const pods = plan.action === "drain" ? rest : [];
  const lines = plan.action === "drain" ? [] : rest;
  const alsoGoes = plan.action === "delete";
  // "Deletes Pod web-1." under the title "Delete Pod web-1" says nothing more: left out.
  const repeats = repeatsTitle(plan);
  if (repeats && lines.length === 0) return null;
  return (
    <div className={s.summary} id={id}>
      {!repeats && <p className={alsoGoes && / and its /.test(lead) ? s.alsoGoes : s.lead}>{lead}</p>}
      {pods.length > 0 && (
        <details className={s.fold}>
          <summary>Show all {pods.length}</summary>
          <ul className={s.names}>
            {pods.map((p, i) => (
              <li key={i}>{p}</li>
            ))}
          </ul>
        </details>
      )}
      {lines.map((line, i) => (
        <p key={i} className={alsoGoes ? s.alsoGoes : s.item}>
          {line}
        </p>
      ))}
    </div>
  );
}

/**
 * The notes in one stable order with one key each: a drain risk keeps its place and its key when
 * ticking its box moves it from the blocks to the warnings, so the row isn't rebuilt (its names
 * stay open and focus stays on the box).
 */
function noteRows(plan: Plan, warnings: string[]) {
  const rows = [
    ...plan.blocked.map((line) => ({ line, tone: "bad" as const })),
    ...warnings.map((line) => ({ line, tone: "warn" as const })),
  ].map((n, i) => {
    const at = plan.action === "drain" ? RISKS.findIndex((r) => r.re.test(n.line)) : -1;
    return { ...n, key: at >= 0 ? `r:${at}` : `n:${i}:${n.tone}`, order: at >= 0 ? at : RISKS.length + i };
  });
  return rows.sort((x, y) => x.order - y.order);
}

/** A warning or a block. A drain risk is one row: its count, its names behind a click, the option that accepts it. */
function Note({
  line, tone, plan, flags, busy, onFlag,
}: {
  line: string;
  tone: "bad" | "warn";
  plan: Plan;
  flags: DrainFlags;
  busy: boolean;
  onFlag: (key: keyof DrainFlags, on: boolean) => void;
}) {
  const risk = plan.action === "drain" ? RISKS.find((r) => r.re.test(line)) : undefined;
  const [head, ...names] = line.split("\n");
  return (
    <li className={s.note} data-tone={tone}>
      <span className={s.shape} aria-hidden="true" />
      {risk ? (
        <div>
          <p className={s.riskHead}>{head.replace(/:$/, "")}</p>
          <details className={s.fold}>
            <summary>Show names</summary>
            <ul className={s.names}>
              {names.join("\n").replace(/\.$/, "").split("\n").map((n, i) => (
                <li key={i}>{n}</li>
              ))}
            </ul>
          </details>
          <label className={s.check}>
            <input type="checkbox" checked={flags[risk.flag]} aria-disabled={busy || undefined} onChange={(e) => { if (!busy) onFlag(risk.flag, e.target.checked); }} />
            {risk.label}
          </label>
        </div>
      ) : (
        line
      )}
    </li>
  );
}
