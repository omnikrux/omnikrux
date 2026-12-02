import { useEffect, useRef, type ReactNode } from "react";
import { createPortal } from "react-dom";
import s from "./HubSettings.module.css";

/** A panel that slides in from the right over a dimmed page; Escape and the Close button leave it. */
export function Drawer({ title, hint, wide, onClose, children }: { title: string; hint?: string; wide?: boolean; onClose: () => void; children: ReactNode }) {
  const root = useRef<HTMLDivElement>(null);
  const back = useRef<Element | null>(document.activeElement);
  useEffect(() => {
    const target = back.current;
    (root.current?.querySelector<HTMLElement>("input:not([readonly]), select") ?? root.current)?.focus();
    return () => { if (target instanceof HTMLElement && target.isConnected) target.focus(); };
  }, []);
  return createPortal(<>
    <div className={s.overlay} onClick={onClose} />
    <div ref={root} className={s.drawer} data-wide={wide || undefined} role="dialog" aria-label={title} tabIndex={-1}
      onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <button type="button" className={`${s.btn} ${s.close}`} onClick={onClose}>Close</button>
      <h2>{title}</h2>
      {hint && <p className={s.sm}>{hint}</p>}
      {children}
    </div>
  </>, document.body);
}
