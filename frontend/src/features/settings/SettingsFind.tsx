import { useEffect, useId, useRef, useState } from "react";

export type FindPage = { id: string; label: string; group: string; also?: string };

/** "Find a setting": type a page or group name, arrows and Enter open one, Esc clears. `/` focuses it when nothing is being typed. */
export function SettingsFind({ pages, onOpen }: { pages: FindPage[]; onOpen(id: string): void }) {
  const [text, setText] = useState("");
  const [at, setAt] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const list = useId();
  const q = text.trim().toLowerCase();
  const hits = q ? pages.filter(p => p.label.toLowerCase().includes(q) || p.also?.toLowerCase().includes(q) || p.group.toLowerCase().includes(q)) : [];
  useEffect(() => {
    const slash = (e: KeyboardEvent) => {
      const t = e.target as HTMLElement | null;
      if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey || t?.closest("input, textarea, select, [contenteditable]")) return;
      e.preventDefault();
      input.current?.focus();
    };
    document.addEventListener("keydown", slash);
    return () => document.removeEventListener("keydown", slash);
  }, []);
  const pick = (p?: FindPage) => { if (!p) return; setText(""); onOpen(p.id); };
  return <div className="okx-find" style={{ position: "relative" }}>
    <input ref={input} type="search" role="combobox" aria-label="Find a setting" aria-expanded={hits.length > 0} aria-controls={list} aria-autocomplete="list"
      aria-activedescendant={hits.length ? `${list}-${at}` : undefined} placeholder="Find a setting" value={text}
      onChange={e => { setText(e.target.value); setAt(0); }}
      onKeyDown={e => {
        if (e.key === "ArrowDown" && hits.length) { e.preventDefault(); setAt((at + 1) % hits.length); }
        else if (e.key === "ArrowUp" && hits.length) { e.preventDefault(); setAt((at + hits.length - 1) % hits.length); }
        else if (e.key === "Enter") { e.preventDefault(); pick(hits[at]); }
        else if (e.key === "Escape" && text) { e.preventDefault(); e.stopPropagation(); setText(""); }
      }} />
    {q && <ul id={list} role="listbox" aria-label="Matching settings" className="okx-find__list">
      {hits.length === 0 ? <li role="presentation" className="okx-find__none">Nothing matches “{text.trim()}”.</li>
        : hits.map((p, i) => <li key={p.id} id={`${list}-${i}`} role="option" aria-selected={i === at} onMouseDown={e => { e.preventDefault(); pick(p); }}>{p.label}<small>{p.group}</small></li>)}
    </ul>}
  </div>;
}
