import { forwardRef, useEffect, useRef, useState, type DragEvent, type KeyboardEvent } from "react";
import css from "./Agents.module.css";

export interface TabInfo { id: string; label: string; shown: boolean; ended: boolean }
export const TAB_DRAG = "application/x-omnikrux-terminal";

interface Props {
  tabs: TabInfo[];
  current: string | null;
  onChoose: (id: string) => void;
  onEnd: (id: string) => void;
  onRename: (id: string, name: string) => void;
  /** Move to this place in the row (counted over the live tabs). */
  onMove: (id: string, to: number) => void;
  onEnter: () => void;
}

/**
 * The open terminals as tabs. Every tab on screen has a bar under it, the current one a stronger bar. Double click or F2
 * renames, drag or Ctrl Shift with the arrows moves, middle click or the x ends. The row scrolls when the tabs do not fit.
 */
export const Tabs = forwardRef<HTMLDivElement, Props>(function Tabs({ tabs, current, onChoose, onEnd, onRename, onMove, onEnter }, ref) {
  const [editing, setEditing] = useState<string | null>(null);
  const [over, setOver] = useState<string | null>(null);
  const live = tabs.filter((t) => !t.ended);
  const row = useRef<HTMLDivElement>(null);
  const back = useRef<string | null>(null); // the tab to focus once its rename box is gone
  useEffect(() => { if (!editing && back.current) { row.current?.querySelector<HTMLElement>(`[data-tab="${back.current}"] [role="tab"]`)?.focus(); back.current = null; } }, [editing]);
  useEffect(() => { row.current?.querySelector<HTMLElement>('[aria-selected="true"]')?.scrollIntoView?.({ block: "nearest", inline: "nearest" }); }, [current, tabs.length]);

  const key = (e: KeyboardEvent, t: TabInfo) => {
    if (editing) return;
    if (e.key === "F2") { e.preventDefault(); if (!t.ended) setEditing(t.id); return; }
    if (e.ctrlKey && e.shiftKey && (e.key === "ArrowLeft" || e.key === "ArrowRight")) {
      e.preventDefault();
      const at = live.findIndex((x) => x.id === t.id), to = at + (e.key === "ArrowRight" ? 1 : -1);
      if (at >= 0 && to >= 0 && to < live.length) onMove(t.id, to);
      return;
    }
    const all = [...(row.current?.querySelectorAll<HTMLElement>('[role="tab"]') ?? [])];
    const at = all.indexOf(e.currentTarget as HTMLElement);
    if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
      e.preventDefault();
      const to = all[(at + (e.key === "ArrowRight" ? 1 : -1) + all.length) % all.length];
      to.click(); to.focus();
    } else if (e.key === "Enter") { e.preventDefault(); onEnter(); }
    else if (e.key === "Delete") { e.preventDefault(); onEnd(t.id); }
  };
  const drop = (e: DragEvent, t: TabInfo) => {
    const id = e.dataTransfer.getData(TAB_DRAG);
    setOver(null);
    if (!id || id === t.id || t.ended) return;
    e.preventDefault();
    onMove(id, live.findIndex((x) => x.id === t.id));
  };

  return (
    <div className={css.tabs} role="tablist" aria-label="Open terminals" ref={(el) => { row.current = el; if (typeof ref === "function") ref(el); else if (ref) ref.current = el; }}>
      {tabs.map((t) => (
        <span key={t.id} data-tab={t.id} className={css.tabWrap} data-shown={t.shown || undefined} data-current={t.id === current || undefined} data-ended={t.ended || undefined} data-over={over === t.id || undefined}
          draggable={!t.ended && editing !== t.id}
          onDragStart={(e) => { e.dataTransfer.setData(TAB_DRAG, t.id); e.dataTransfer.effectAllowed = "move"; }}
          onDragOver={(e) => { if (!t.ended && e.dataTransfer.types.includes(TAB_DRAG)) { e.preventDefault(); setOver(t.id); } }}
          onDragLeave={() => setOver((o) => (o === t.id ? null : o))} onDrop={(e) => drop(e, t)}>
          {editing === t.id ? (
            <input className={css.rename} autoFocus defaultValue={t.label} maxLength={40} aria-label={`Name of ${t.label}`}
              onFocus={(e) => e.currentTarget.select()}
              onKeyDown={(e) => { e.stopPropagation(); if (e.key === "Enter") { const v = e.currentTarget.value.trim(); back.current = t.id; setEditing(null); if (v && v !== t.label) onRename(t.id, v); } else if (e.key === "Escape") { back.current = t.id; setEditing(null); } }}
              onBlur={() => setEditing(null)} />
          ) : (
            <button type="button" role="tab" aria-selected={t.id === current} tabIndex={t.id === current || (!current && t === tabs[0]) ? 0 : -1} className={css.tab}
              title={`${t.ended ? "The program ended" : t.shown ? "On screen" : "Not on screen"}. Double click or F2 renames.`}
              onClick={() => onChoose(t.id)} onDoubleClick={() => !t.ended && setEditing(t.id)} onKeyDown={(e) => key(e, t)}
              onBlur={(e) => { if (document.activeElement !== e.currentTarget) delete e.currentTarget.dataset.ring; /* a window switch keeps it */ }}
              onMouseDown={(e) => { delete e.currentTarget.dataset.ring; if (e.button === 1) e.preventDefault(); }} onAuxClick={(e) => { if (e.button === 1) { e.preventDefault(); onEnd(t.id); } }}>
              {t.ended && <span className={css.endedMark} aria-hidden="true">ended</span>}{t.label}
            </button>
          )}
          <button type="button" className={css.x} aria-label={`End ${t.label}`} title={`End ${t.label}`} onClick={() => onEnd(t.id)}>×</button>
        </span>
      ))}
    </div>
  );
});
