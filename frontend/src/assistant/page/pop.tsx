import { useEffect, useRef, useState, type KeyboardEvent } from "react";

/** A small popover or menu: closes on a click outside and on Esc (which then does nothing else), and gives focus back to its button. */
export function usePop() {
  const [open, set] = useState(false), ref = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!open) return;
    const down = (e: MouseEvent) => { if (!ref.current?.contains(e.target as Node)) set(false); };
    const key = (e: globalThis.KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); set(false); ref.current?.querySelector<HTMLElement>("[aria-expanded]")?.focus(); } };
    document.addEventListener("mousedown", down); document.addEventListener("keydown", key, true);
    return () => { document.removeEventListener("mousedown", down); document.removeEventListener("keydown", key, true); };
  }, [open]);
  useEffect(() => { if (open) ref.current?.querySelector<HTMLElement>('[role^="menuitem"],input')?.focus(); }, [open]);
  return { open, set, ref };
}
/** Arrow keys move through the items of a menu. */
export function arrows(e: KeyboardEvent<HTMLElement>) {
  if (e.key !== "ArrowDown" && e.key !== "ArrowUp") return;
  const items = [...e.currentTarget.querySelectorAll<HTMLElement>('[role^="menuitem"]')], at = items.indexOf(document.activeElement as HTMLElement);
  if (!items.length) return;
  e.preventDefault();
  items[(at + (e.key === "ArrowDown" ? 1 : -1) + items.length) % items.length].focus();
}
