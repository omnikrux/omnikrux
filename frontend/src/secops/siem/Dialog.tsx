import { useEffect, useRef, type ReactNode } from "react";
import c from "../clusters/Clusters.module.css";

/** A modal: focus moves in, Tab stays inside, Escape cancels, focus goes back to the opener. */
export function Dialog({ title, onClose, children, wide }: { title: string; onClose: () => void; children: ReactNode; wide?: boolean }) {
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    const back = document.activeElement as HTMLElement | null;
    box.current?.querySelector<HTMLElement>("input, select, textarea, button:not([data-x])")?.focus();
    return () => back?.focus();
  }, []);
  const trap = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === "Escape") return onClose();
    if (e.key !== "Tab") return;
    const all = [...e.currentTarget.querySelectorAll<HTMLElement>("select:not(:disabled), input:not(:disabled), textarea:not(:disabled), button:not(:disabled)")], at = all.indexOf(document.activeElement as HTMLElement);
    if (e.shiftKey && at <= 0) { e.preventDefault(); all[all.length - 1]?.focus(); } else if (!e.shiftKey && at === all.length - 1) { e.preventDefault(); all[0]?.focus(); }
  };
  return (
    <div className={`okx-scrim ${c.scrim}`} onKeyDown={trap}>
      <div ref={box} className={c.dlg} style={wide ? { width: "min(720px, 100%)" } : undefined} role="dialog" aria-modal="true" aria-label={title}>
        <h3>{title}</h3>
        {children}
      </div>
    </div>
  );
}
