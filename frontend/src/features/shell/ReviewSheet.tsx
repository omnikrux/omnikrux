import { useCallback, useId, useRef, useState, type ReactNode, type RefObject } from "react";
import { createPortal } from "react-dom";
import { isMac } from "../chrome/shortcuts";
import { DialogShell } from "../dock/ConfirmDialog";
import cd from "../dock/ConfirmDialog.module.css";
import s from "../actions/ActionDialog.module.css";

export type ReviewSheetProps = {
  title: ReactNode;
  provider?: string;
  role?: "dialog" | "alertdialog";
  /** Where it happens, above the title. */
  where?: ReactNode;
  /** A line between `where` and the title that must not be missed. */
  warning?: ReactNode;
  /** Why this was prepared. Empty for now; the assistant fills it later. */
  origin?: ReactNode;
  /** "What changes", "Who it reaches", "Can it be undone": only what is really known. */
  facts?: readonly (readonly [label: string, content: ReactNode])[];
  /** Diff and options: the part that scrolls when the sheet is too tall. */
  children?: ReactNode;
  /** The typed name and the reason: kept under the scrolling part, beside the buttons. */
  pinned?: ReactNode;
  error?: ReactNode;
  /** Without it there is no footer: the children carry their own way out. */
  confirmLabel?: string;
  onConfirm?: () => void;
  cancelLabel?: string;
  onCancel: () => void;
  /** A second way on, left of the footer (Review again). */
  extra?: ReactNode;
  danger?: boolean;
  busy?: boolean;
  disabled?: boolean;
  wide?: boolean;
  describedBy?: string;
  /** The field to start in; Cancel otherwise, never the button that writes. */
  first?: RefObject<HTMLElement | null>;
  restoreFocusTo?: RefObject<HTMLElement | null>;
  /** False keeps the sheet where it is rendered. */
  portal?: boolean;
};

/** The one review before a change: what it does, who it reaches, then Cancel or go. */
export function ReviewSheet({
  title, provider = "hub", role = "dialog", where, warning, origin, facts, children, pinned, error,
  confirmLabel, onConfirm, cancelLabel = "Cancel", onCancel, extra, danger, busy = false, disabled,
  wide, describedBy, first, restoreFocusTo, portal = true,
}: ReviewSheetProps) {
  const id = useId();
  const cancelRef = useRef<HTMLButtonElement>(null);
  const run = onConfirm && (() => { if (!disabled) onConfirm(); });
  const sheet = (
    <DialogShell
      provider={provider}
      role={role}
      busy={busy}
      onCancel={onCancel}
      onConfirm={run}
      first={first ?? cancelRef}
      restoreFocusTo={restoreFocusTo}
      labelledBy={`${id}-t`}
      describedBy={describedBy ?? (facts?.length ? `${id}-f` : undefined)}
      className={`${s.dialog}${wide ? ` ${s.wide}` : ""}`}
    >
      {where}
      {warning}
      <h2 id={`${id}-t`} className={cd.title}>
        {title}
      </h2>
      {origin}
      {!!facts?.length && (
        <dl className={s.facts} id={`${id}-f`}>
          {facts.map(([label, content]) => (
            <div key={label}>
              <dt>{label}</dt>
              <dd>{content}</dd>
            </div>
          ))}
        </dl>
      )}
      <div className={s.scroll}>{children}</div>
      {pinned}
      {!!error && (
        <div className={cd.error} role="alert">
          {error}
        </div>
      )}
      {confirmLabel !== undefined && (
        <div className={s.actions}>
          {extra}
          <button ref={cancelRef} type="button" className={s.btn} onClick={onCancel} disabled={busy}>
            {cancelLabel}
          </button>
          <button
            type="button"
            className={`${s.btn} ${danger ? s.danger : s.go}`}
            onClick={run}
            disabled={busy || disabled}
            aria-keyshortcuts={isMac() ? "Meta+Enter" : "Control+Enter"}
          >
            {confirmLabel}
          </button>
        </div>
      )}
    </DialogShell>
  );
  return portal ? createPortal(sheet, document.body) : sheet;
}

export type Question = { title: string; text?: string; confirmLabel: string; cancelLabel?: string; danger?: boolean };

/** A plain yes or no in place of the browser's confirm(): `await ask(...)`, and render `sheet`. */
export function useConfirm(): [ask: (q: Question) => Promise<boolean>, sheet: ReactNode] {
  const [open, setOpen] = useState<(Question & { done: (yes: boolean) => void }) | null>(null);
  const ask = useCallback((q: Question) => new Promise<boolean>((done) => setOpen({ ...q, done })), []);
  const answer = (yes: boolean) => {
    setOpen(null);
    open?.done(yes);
  };
  const sheet = open && (
    <ReviewSheet
      role="alertdialog"
      title={open.title}
      facts={open.text ? [["What changes", open.text]] : undefined}
      confirmLabel={open.confirmLabel}
      cancelLabel={open.cancelLabel}
      danger={open.danger}
      onConfirm={() => answer(true)}
      onCancel={() => answer(false)}
    />
  );
  return [ask, sheet];
}
