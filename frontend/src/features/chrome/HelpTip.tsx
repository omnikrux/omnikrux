import { useEffect, useId, useRef, useState, type ReactNode } from "react";

/** A small round "?" that opens a popover with one or two sentences and, when given, a docs link. It replaces help paragraphs. Escape or a click outside closes it. */
export function HelpTip({ label, docs, children }: { label: string; docs?: string; children: ReactNode }) {
  const [open, setOpen] = useState(false);
  const root = useRef<HTMLSpanElement>(null);
  const id = useId();
  useEffect(() => {
    if (!open) return;
    const away = (e: MouseEvent) => { if (!root.current?.contains(e.target as Node)) setOpen(false); };
    document.addEventListener("mousedown", away);
    return () => document.removeEventListener("mousedown", away);
  }, [open]);
  return <span className="okx-help" ref={root} onKeyDown={e => { if (e.key === "Escape" && open) { e.stopPropagation(); setOpen(false); (root.current?.firstElementChild as HTMLElement | null)?.focus(); } }}>
    <button type="button" className="okx-help__btn" aria-label={label} aria-expanded={open} aria-controls={open ? id : undefined} onClick={() => setOpen(o => !o)}>?</button>
    {open && <div id={id} role="note" className="okx-help__pop"><p>{children}</p>{docs && <p><a href={docs} target="_blank" rel="noreferrer">Read more in the docs</a></p>}</div>}
  </span>;
}
