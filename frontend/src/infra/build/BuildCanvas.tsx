import { useEffect, useMemo, useRef, type DragEvent, type KeyboardEvent, type PointerEvent } from "react";
import { layout } from "../Canvas";
import type { CanvasOut } from "../api";
import type { Action, Definition, DefType } from "./api";
import { diagram, labelOf } from "./model";
import shared from "../Infra.module.css";
import styles from "./Build.module.css";

export const DRAG_TYPE = "application/x-okx-type";
const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
// [before the apply, after it]: nothing is said to have happened before it did.
const SAYS: Record<Action, [string, string]> = { create: ["to add", "added"], update: ["to change", "changed"], replace: ["to be replaced", "replaced"], delete: ["to be destroyed", "destroyed"], import: ["to import", "imported"], none: ["unchanged", "unchanged"] };

/** The environment as a diagram. Without `plan` it can be edited; with it, blocks wear the plan's colours. */
export default function BuildCanvas({ defs, selected, plan, applied, bad, missing, onSelect, onDrop, onConnect, onDelete }: {
  defs: Definition[]; selected?: string | null; plan?: Record<string, Action>; applied?: boolean; bad?: string[]; missing?: string[];
  onSelect?(key: string | null): void; onDrop?(type: DefType, onKey: string | null): void; onConnect?(a: string, b: string): void; onDelete?(key: string): void;
}) {
  const edit = !plan;
  const { blocks, lines } = useMemo(() => {
    const d = diagram(defs);
    // A destroyed resource is no longer a definition, but the plan still has to show it.
    for (const [key, action] of Object.entries(plan ?? {})) if (action === "delete" && !d.blocks.some(b => b.id === key)) d.blocks.push({ id: key, name: key, kind: "", parent: null, resource_id: null });
    return d;
  }, [defs, plan]);
  const lay = useMemo(() => layout(blocks as unknown as CanvasOut["blocks"]), [blocks]);
  const from = useRef<string | null>(null);
  const frame = useRef<HTMLDivElement>(null);
  const refocus = useRef<number | null>(null);
  // Deleting the focused block would drop the focus on the page: it moves to the block that took its place.
  useEffect(() => {
    const at = refocus.current;
    if (at === null) return;
    refocus.current = null;
    const left = frame.current?.querySelectorAll<SVGElement>("[data-key]") ?? [];
    (left[Math.min(at, left.length - 1)] ?? frame.current)?.focus();
  }, [blocks]);
  const keyAt = (t: EventTarget | null) => (t instanceof Element ? t.closest("[data-key]")?.getAttribute("data-key") ?? null : null);
  const up = (e: PointerEvent) => {
    const a = from.current, b = keyAt(e.target);
    from.current = null;
    if (a && b && a !== b) onConnect?.(a, b);
  };
  const drop = (e: DragEvent) => {
    const type = e.dataTransfer.getData(DRAG_TYPE);
    if (!type) return;
    e.preventDefault();
    onDrop?.(type as DefType, keyAt(e.target));
  };
  const blockKey = (key: string) => (e: KeyboardEvent) => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); onSelect?.(key); }
    else if (edit && (e.key === "Delete" || e.key === "Backspace")) {
      e.preventDefault();
      refocus.current = [...(frame.current?.querySelectorAll("[data-key]") ?? [])].indexOf(e.currentTarget);
      onDelete?.(key);
    }
  };

  const draw = (id: string, container: boolean) => {
    const box = lay.boxes.get(id)!, b = blocks.find(x => x.id === id)!;
    const action = plan?.[id];
    const words = [b.kind ? labelOf(b.kind) : "", action && action !== "none" ? SAYS[action][applied ? 1 : 0] : "", bad?.includes(id) ? "needs attention" : "", missing?.includes(id) ? "Missing in the cloud" : ""].filter(Boolean).join(", ");
    return (
      <g key={id} data-key={id} className={`${shared.blk} ${styles.blk}`} data-container={container || undefined} data-kind={b.kind} data-plan={action}
        data-selected={selected === id || undefined} data-bad={bad?.includes(id) || missing?.includes(id) || undefined}
        role={edit ? "button" : "group"} tabIndex={0} aria-label={`${b.name}, ${words}`} aria-pressed={edit ? selected === id : undefined}
        onClick={e => { e.stopPropagation(); onSelect?.(id); }} onKeyDown={blockKey(id)}
        onPointerDown={e => { e.stopPropagation(); if (edit) from.current = id; }}>
        <title>{b.name}</title>
        <rect className={shared.b} x={box.x} y={box.y} width={box.w} height={box.h} rx={container ? 16 : 14} />
        {container
          ? <text className={shared.zl} x={box.x + 12} y={box.y + 19}>{clip(b.name, Math.floor((box.w - 24) / 8))} <tspan className={shared.zs}>{words}</tspan></text>
          : <><text className={shared.t} x={box.x + 14} y={box.y + 22}>{clip(b.name, 24)}</text><text className={shared.s} x={box.x + 14} y={box.y + 40}>{missing?.includes(id) ? "Missing in the cloud" : clip(words, 28)}</text></>}
      </g>
    );
  };

  const wires = lines.flatMap((l, i) => {
    const a = lay.boxes.get(l.a), b = lay.boxes.get(l.b);
    if (!a || !b) return [];
    const x1 = a.x + a.w / 2, y1 = a.y + a.h / 2, x2 = b.x + b.w / 2, y2 = b.y + b.h / 2;
    return [{ i, label: l.label, x: (x1 + x2) / 2, y: (y1 + y2) / 2, d: `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}` }];
  });

  return (
    <div ref={frame} tabIndex={-1} className={styles.cvScroll} onDragOver={edit ? e => { if (e.dataTransfer.types.includes(DRAG_TYPE)) e.preventDefault(); } : undefined} onDrop={edit ? drop : undefined}
      onClick={() => onSelect?.(null)} onPointerUp={edit ? up : undefined}>
      {blocks.length === 0
        ? <p className={styles.cvEmpty}>{edit ? "Drag a type here, or press one to add it." : "Nothing to draw."}</p>
        : (
          <svg width={lay.w} height={lay.h} role="group" aria-label="Diagram of the environment">
            {lay.containers.map(b => draw(b.id, true))}
            {wires.map(w => <g key={w.i} className={styles.line}><path className={shared.ln} d={w.d} /></g>)}
            {lay.leaves.map(b => draw(b.id, false))}
            {wires.map(w => <g key={w.i} className={`${shared.pl} ${styles.line}`}><rect x={w.x - w.label.length * 3.4 - 8} y={w.y - 9} width={w.label.length * 6.8 + 16} height={18} rx={9} /><text x={w.x} y={w.y + 4} textAnchor="middle">{w.label}</text></g>)}
          </svg>
        )}
    </div>
  );
}
