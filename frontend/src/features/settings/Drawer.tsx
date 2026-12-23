import { useEffect, useId, useRef, type KeyboardEvent, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { registerDialogRoot } from "../chrome/dialogLifecycle";
import { focusables } from "../dock/ConfirmDialog";
import s from "./HubSettings.module.css";

/** A panel that slides in from the right over a dimmed page: a real dialog. Tab stays inside, Escape closes from anywhere, a click outside closes only until something is typed or a link is opened, focus goes to the first field and comes back on close. */
export function Drawer({ title, hint, wide, keep, onClose, onBack, children }: { title: string; hint?: string; wide?: boolean; keep?: boolean; onClose: () => void; onBack?: () => void; children: ReactNode }) {
  const id = useId();
  const root = useRef<HTMLDivElement>(null);
  const close = useRef(onClose);
  close.current = onClose;
  // Once something is typed or a provider page was opened from here, a click on the dimmed page (often the click that brings the browser tab back) keeps the drawer: Close and Escape still close it.
  const held = useRef(!!keep); // keep: what it shows is lost on close (a one-time link)
  useEffect(() => {
    const el = root.current!;
    const back = document.activeElement;
    const release = registerDialogRoot(el);
    (el.querySelector<HTMLElement>("input:not([readonly]):not([disabled]), select:not([disabled]), textarea:not([disabled])") ?? el.querySelector<HTMLElement>("button:not([disabled])") ?? el).focus({ preventScroll: true }); // the sheet opens at its top, with the title and Close in view
    el.scrollTop = 0;
    // Escape works wherever focus is (a busy button drops it to the page).
    const onDoc = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape" && !e.defaultPrevented) { e.preventDefault(); close.current(); } };
    document.addEventListener("keydown", onDoc);
    return () => {
      document.removeEventListener("keydown", onDoc);
      release();
      if (back instanceof HTMLElement && back.isConnected) back.focus();
    };
  }, []);
  function onKey(e: KeyboardEvent<HTMLDivElement>) {
    if (e.key !== "Tab") return;
    const all = focusables(root.current!);
    if (all.length === 0) { e.preventDefault(); return; }
    const at = all.indexOf(document.activeElement as HTMLElement);
    const edge = e.shiftKey ? at <= 0 : at === all.length - 1;
    if (edge || at === -1) { e.preventDefault(); all[e.shiftKey ? all.length - 1 : 0].focus(); }
  }
  return createPortal(<>
    <div className={`okx-scrim ${s.overlay}`} onClick={() => { if (!held.current) onClose(); }} />
    <div ref={root} className={s.drawer} data-wide={wide || undefined} role="dialog" aria-modal="true" aria-labelledby={`${id}-t`} tabIndex={-1} onKeyDown={onKey} onInput={() => { held.current = true; }}
      onClick={e => { if ((e.target as Element).closest("a[href]")) held.current = true; }}>
      <div className={s.bar}>
        {onBack ? <button type="button" className={s.btn} onClick={onBack}>Back</button> : <span />}
        <button type="button" className={s.btn} onClick={onClose}>Close</button>
      </div>
      <h2 id={`${id}-t`}>{title}</h2>
      {hint && <p className={s.sm}>{hint}</p>}
      {children}
    </div>
  </>, document.body);
}
