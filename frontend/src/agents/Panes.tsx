import { useRef, type KeyboardEvent, type PointerEvent, type ReactNode } from "react";
import { type Layout, type Node } from "./layout";
import css from "./Agents.module.css";

/** The split tree drawn: panes in a row or a column with a divider between, dragged or moved with the arrow keys. */
export function Panes({ layout, node, pane, onRatio }: { layout: Layout; node: Node; pane: (id: string, s: string | null, current: boolean) => ReactNode; onRatio: (id: string, r: number) => void }) {
  const box = useRef<HTMLDivElement>(null);
  if (node.k === "pane") return <div className={css.pane} data-current={node.id === layout.cur || undefined} data-pane={node.id}>{pane(node.id, node.s, node.id === layout.cur)}</div>;
  const row = node.dir === "row";
  const drag = (e: PointerEvent) => {
    const el = box.current; if (!el || e.button !== 0) return;
    e.preventDefault();
    const rect = el.getBoundingClientRect(), div = e.currentTarget as HTMLElement;
    div.setPointerCapture(e.pointerId);
    const move = (m: globalThis.PointerEvent) => onRatio(node.id, row ? (m.clientX - rect.left) / rect.width : (m.clientY - rect.top) / rect.height);
    const up = () => { div.removeEventListener("pointermove", move); div.removeEventListener("pointerup", up); div.removeEventListener("pointercancel", up); };
    div.addEventListener("pointermove", move); div.addEventListener("pointerup", up); div.addEventListener("pointercancel", up);
  };
  const key = (e: KeyboardEvent) => {
    const d = { ArrowLeft: row ? -1 : 0, ArrowRight: row ? 1 : 0, ArrowUp: row ? 0 : -1, ArrowDown: row ? 0 : 1 }[e.key];
    if (!d) return;
    e.preventDefault(); e.stopPropagation();
    onRatio(node.id, node.r + d * 0.05);
  };
  return (
    <div ref={box} className={css.split} data-dir={node.dir}>
      <div className={css.cell} style={{ flex: `${node.r} 1 0` }}><Panes layout={layout} node={node.a} pane={pane} onRatio={onRatio} /></div>
      <div className={css.divider} role="separator" tabIndex={0} aria-orientation={row ? "vertical" : "horizontal"} aria-label={row ? "Divider between the panes. Left and Right arrows move it." : "Divider between the panes. Up and Down arrows move it."}
        aria-valuemin={15} aria-valuemax={85} aria-valuenow={Math.round(node.r * 100)} onPointerDown={drag} onKeyDown={key} />
      <div className={css.cell} style={{ flex: `${1 - node.r} 1 0` }}><Panes layout={layout} node={node.b} pane={pane} onRatio={onRatio} /></div>
    </div>
  );
}
