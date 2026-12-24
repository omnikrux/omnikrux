import { useEffect, useRef, useState, type FormEvent, type KeyboardEvent, type ReactNode } from "react";
import { flushSync } from "react-dom";
import styles from "./Calendar.module.css";

export interface FormError { field?: string; text: string }

/** Move focus to a field after a failed check, so the reader lands on what to fix. */
export function focusField(id: string): void {
  // A timer, not a frame: frames stop in a background tab, and the focus must still move.
  setTimeout(() => document.getElementById(id)?.focus(), 0);
}

/** The attributes a field needs while it is the one in error. */
export const invalidProps = (error: FormError | null, id: string) =>
  (error?.field === id ? { "aria-invalid": true, "aria-describedby": "panel-error" } as const : {});

// A click does not always focus its button (Safari, a tap), so remember the last one to return to.
let lastButton: HTMLElement | null = null;
if (typeof document !== "undefined") document.addEventListener("click", e => { lastButton = (e.target as HTMLElement).closest?.("button") ?? null; }, true);
if (typeof document !== "undefined") document.addEventListener("keydown", () => { lastButton = null; }, true);

const FIELDS = "input:not(:disabled):not([type=hidden]), select:not(:disabled), textarea:not(:disabled)";

interface Props {
  label: string;
  title: string;
  /** Called to close for real: after a save, or once unsaved changes were given up. */
  onClose(): void;
  /** Enter in a field and the primary button both call this. */
  onSubmit(): void;
  /** Called on every edit, so a shown error can go away once the field is fixed. */
  onEdit?(): void;
  /** True when something the form does not see (a list of steps) differs from what was saved. */
  dirty?: boolean;
  /** True while a save is in flight: Close and Escape wait, so the save cannot close a later panel. */
  busy?: boolean;
  error?: FormError | null;
  /** True when the person may not change anything: the fields are off (the footer buttons are the caller's). */
  locked?: boolean;
  footer: ReactNode;
  /** Makes the panel a centred window and shows this beside the form (below it on a phone). */
  side?: ReactNode;
  children: ReactNode;
}

const askers: ((after?: () => void) => boolean)[] = [];
/** Back and links ask the open forms whether one holds typed text, newest first: true means it now shows its "discard?" question and the page must stay; `after` runs only when the person then discards. */
export const askToDiscard = (after?: () => void) => [...askers].reverse().some(ask => ask(after));
/** Run `go` now, or after the person agrees to throw away typed text. */
export const orAsk = (go: () => void) => { if (!askToDiscard(go)) go(); };

/** Every form that can hold typed text registers here, so Back and tab clicks ask before it is lost. */
export function useDiscardGuard(changed: boolean, onClose: () => void) {
  const [asking, setAsking] = useState(false);
  const live = useRef(changed);
  live.current = changed;
  const after = useRef<(() => void) | undefined>(undefined);
  useEffect(() => {
    const ask = (then?: () => void) => { if (!live.current) return false; after.current = then; setAsking(true); return true; };
    askers.push(ask);
    return () => { const i = askers.indexOf(ask); if (i >= 0) askers.splice(i, 1); };
  }, []);
  return {
    asking,
    /** Close: asks first when there is typed text. */
    close: () => { if (changed) setAsking(true); else onClose(); },
    keep: () => { after.current = undefined; setAsking(false); },
    discard: () => { const f = after.current; after.current = undefined; flushSync(onClose); f?.(); }, // the old form must be gone before the next one opens under the same key
  };
}

/**
 * The side panel every Calendar form shares: focus moves to the first field and comes back to the
 * opener on close, Escape closes (asking first when there are unsaved changes), Enter saves.
 */
export default function Panel({ label, title, onClose, onSubmit, onEdit, dirty, busy, error, locked, footer, side, children }: Props) {
  const root = useRef<HTMLElement>(null);
  const [touched, setTouched] = useState(false);

  useEffect(() => {
    const opener = document.activeElement && document.activeElement !== document.body ? document.activeElement : lastButton;
    // A read-only form marks where to start, so opening it does not scroll past that.
    (root.current?.querySelector<HTMLElement>("[data-focus]") ?? root.current?.querySelector<HTMLElement>(FIELDS) ?? root.current)?.focus();
    return () => {
      // When the opener is gone (a deleted card), fall back to the selected tab rather than the page body.
      const back = opener instanceof HTMLElement && opener.isConnected ? opener : document.querySelector<HTMLElement>('[role="tab"][aria-selected="true"]');
      back?.focus();
    };
  }, []);

  const guard = useDiscardGuard(touched || !!dirty, onClose);
  const discard = guard.asking;
  const close = () => { if (!busy) guard.close(); };
  const keys = (e: KeyboardEvent) => {
    // A centred window is modal: Tab goes round inside it.
    if (e.key === "Tab" && side && root.current) {
      const items = [...root.current.querySelectorAll<HTMLElement>(`${FIELDS}, button:not(:disabled), [tabindex]:not([tabindex="-1"])`)].filter(x => x.getClientRects().length > 0);
      const [first, last] = [items[0], items[items.length - 1]];
      if (first && last) {
        if (e.shiftKey && (document.activeElement === first || document.activeElement === root.current)) { e.preventDefault(); last.focus(); }
        else if (!e.shiftKey && document.activeElement === last) { e.preventDefault(); first.focus(); }
      }
      return;
    }
    if (e.key !== "Escape") return;
    e.stopPropagation();
    const inner = (e.target as HTMLElement).closest('[role="alertdialog"]');
    // An open question closes first: its last button is always the way out.
    if (inner) inner.querySelector<HTMLButtonElement>("button:last-of-type")?.click();
    else close();
  };
  const submit = (e: FormEvent<HTMLFormElement>) => {
    e.preventDefault();
    // A date the box could not read is not the date the form holds: never save past it.
    const unread = e.currentTarget.querySelector<HTMLElement>("[data-unread]:not(:disabled)");
    if (unread) { unread.focus(); return; }
    onSubmit();
  };

  return (
    <>
    {/* The dimmed page takes the clicks: one outside the window asks the same question as Close. */}
    {side && <div className={styles.scrim} onMouseDown={e => { e.preventDefault(); close(); }} />}
    <aside ref={root} className={`${styles.panel} ${side ? styles.panelWide : ""}`} role="dialog" aria-modal={side ? true : undefined} aria-label={label} tabIndex={-1} onKeyDown={keys}>
      <div className={styles.panelHead}>
        <h2>{title}</h2>
        <button type="button" className={`${styles.btn} ${styles.btnGhost}`} disabled={busy} onClick={close}>Close</button>
      </div>
      <form className={styles.panelForm} noValidate onSubmit={submit}
        onChange={() => { setTouched(true); onEdit?.(); }}
        onClick={e => { if ((e.target as HTMLElement).closest(`.${styles.panelBody} button:not([data-keep])`) && !(e.target as HTMLElement).closest('[role="alertdialog"]')) setTouched(true); }}>
        <div className={styles.panelBody}>
          <fieldset disabled={locked} className={styles.bare}>{children}</fieldset>
          {discard && (
            <div className={styles.dialog} role="alertdialog" aria-label="Unsaved changes">
              <span>Close without saving? Your changes will be lost.</span>
              <div className={styles.row}>
                <button type="button" className={`${styles.btn} ${styles.btnDanger}`} onClick={guard.discard}>Close without saving</button>
                <button type="button" className={styles.btn} autoFocus onClick={() => { guard.keep(); root.current?.querySelector<HTMLElement>(FIELDS)?.focus(); }}>Keep editing</button>
              </div>
            </div>
          )}
        </div>
        {side}
        {error && <p id="panel-error" className={styles.err} role="alert" style={{ margin: "12px 16px 0" }}>{error.text}</p>}
        {footer && <div className={styles.panelFoot}>{footer}</div>}
      </form>
    </aside>
    </>
  );
}
