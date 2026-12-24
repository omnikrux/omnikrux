import { useEffect, useRef, useState, type ReactNode } from "react";
import css from "./Agents.module.css";

/** A button that opens a short list of actions under it. Escape or a click outside closes it; arrow keys move. */
export function Menu({ label, trigger, children, align = "left", className, role = "menu", title, disabled }: { label: string; title?: string; disabled?: boolean; trigger: ReactNode; children: (close: () => void) => ReactNode; align?: "left" | "right"; className?: string; role?: "menu" | "dialog" }) {
  const [open, setOpen] = useState(false);
  const box = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!box.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  useEffect(() => { if (open) box.current?.querySelector<HTMLElement>('[role="menuitem"]:not(:disabled)')?.focus(); }, [open]);
  const key = (e: React.KeyboardEvent) => {
    if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); box.current?.querySelector<HTMLElement>("button")?.focus(); return; }
    if (!open || (e.key !== "ArrowDown" && e.key !== "ArrowUp")) return;
    const items = [...(box.current?.querySelectorAll<HTMLElement>('[role="menuitem"]:not(:disabled)') ?? [])];
    const at = items.indexOf(document.activeElement as HTMLElement);
    e.preventDefault();
    items[(at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length]?.focus();
  };
  return (
    <span className={`${css.menu} ${className ?? ""}`} ref={box} onKeyDown={key}>
      <button type="button" className={css.iconBtn} aria-label={label} title={title ?? label} disabled={disabled} aria-haspopup={role} aria-expanded={open} onClick={() => setOpen(!open)}>{trigger}</button>
      {open && <div className={css.menuList} role={role} aria-label={role === "dialog" ? label : undefined} data-align={align}>{children(() => setOpen(false))}</div>}
    </span>
  );
}
