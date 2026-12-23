import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { failure } from "../api/http";
import { useCanvas, type CanvasOut, type CanvasTarget, type PathOut } from "./api";
import { Meta, useReturnFocus } from "./DebugTabs";
import styles from "./Infra.module.css";

type Block = CanvasOut["blocks"][number];
interface Box { x: number; y: number; w: number; h: number }
const LW = 190, LH = 52, PAD = 14, HEAD = 30, GAP = 12, EDGE = 24;

/**
 * Nested columns: a container holds one column of its plain children (gateways, VMs) at the left,
 * then one column per container child (subnets). Top level works the same, so gateways and peers sit at the side.
 */
export function layout(blocks: Block[]) {
  const ids = new Set(blocks.map(b => b.id));
  const kids = new Map<string | null, Block[]>();
  for (const b of blocks) {
    const key = b.parent && b.parent !== b.id && ids.has(b.parent) ? b.parent : null;
    kids.set(key, [...(kids.get(key) ?? []), b]);
  }
  const boxes = new Map<string, Box>();
  const placed = new Set<string>();
  const hasKids = (b: Block) => (kids.get(b.id)?.length ?? 0) > 0;
  const stack = (list: Block[], x: number, y: number) => {
    const live = list.filter(b => !placed.has(b.id));
    const leaves = live.filter(b => !hasKids(b));
    let cx = x, tall = 0;
    if (leaves.length) {
      // Wrapped into columns: one tall column would be fitted down to unreadable names.
      const per = Math.max(8, Math.ceil(Math.sqrt(leaves.length * 2)));
      leaves.forEach((b, i) => place(b, x + Math.floor(i / per) * (LW + GAP), y + (i % per) * (LH + GAP)));
      cx += Math.ceil(leaves.length / per) * (LW + GAP);
      tall = Math.min(per, leaves.length) * (LH + GAP) - GAP;
    }
    for (const b of live.filter(hasKids)) {
      if (placed.has(b.id)) continue;
      const s = place(b, cx, y);
      cx += s.w + GAP;
      tall = Math.max(tall, s.h);
    }
    return { w: Math.max(0, cx - GAP - x), h: tall };
  };
  const place = (b: Block, x: number, y: number): { w: number; h: number } => {
    placed.add(b.id);
    const ch = (kids.get(b.id) ?? []).filter(c => !placed.has(c.id));
    if (!ch.length) { boxes.set(b.id, { x, y, w: LW, h: LH }); return { w: LW, h: LH }; }
    const inner = stack(ch, x + PAD, y + HEAD);
    const box = { x, y, w: Math.max(LW, inner.w + 2 * PAD), h: inner.h + HEAD + PAD };
    boxes.set(b.id, box);
    return box;
  };
  const top = stack(kids.get(null) ?? [], EDGE, EDGE);
  // A parent loop in the data would leave blocks unplaced; they still get drawn.
  let right = EDGE + top.w + GAP, tall = top.h;
  for (const b of blocks) if (!placed.has(b.id)) { const s = place(b, right, EDGE); right += s.w + GAP; tall = Math.max(tall, s.h); }
  const containers = blocks.filter(b => boxes.has(b.id) && hasKids(b));
  const depth = (b: Block) => { let n = 0; for (let p = b.parent; p && ids.has(p) && n < 50; p = blocks.find(x => x.id === p)?.parent ?? null) n++; return n; };
  return { boxes, w: right - GAP + EDGE, h: tall + 2 * EDGE, containers: containers.sort((a, b) => depth(a) - depth(b)), leaves: blocks.filter(b => boxes.has(b.id) && !hasKids(b)) };
}

/** Which blocks a path check touches, in order, and which part of it is blocked. */
export function pathOnCanvas(path: PathOut | null, blocks: Block[]) {
  if (!path) return null;
  const byNative = (n: string | null) => blocks.find(b => n && b.id === n)?.id;
  const byRes = (r: string | null) => blocks.find(b => r && b.resource_id === r)?.id;
  const nodes: { id: string; bad: boolean; redIn: boolean }[] = [];
  let pending = false;
  const push = (id: string | undefined, bad: boolean) => {
    if (!id || nodes[nodes.length - 1]?.id === id) { if (bad) pending = true; return; }
    nodes.push({ id, bad, redIn: pending || bad });
    pending = false;
  };
  push(byRes(path.a.id), false);
  for (const h of path.hops) push(byNative(h.native_id) ?? byRes(h.resource_id), h.verdict === "deny") ;
  push(byRes(path.b.id), false);
  if (path.verdict !== "blocked") nodes.forEach(n => { n.bad = false; n.redIn = false; });
  const why = path.hops.find(h => h.verdict === "deny")?.text;
  return { nodes, why, tone: path.verdict === "reachable" ? "ok" : path.verdict === "blocked" ? "bad" : "warn" };
}

const link = (a: Box, b: Box) => {
  if (a.x + a.w <= b.x) return { x1: a.x + a.w, y1: a.y + a.h / 2, x2: b.x, y2: b.y + b.h / 2, h: true };
  if (b.x + b.w <= a.x) return { x1: a.x, y1: a.y + a.h / 2, x2: b.x + b.w, y2: b.y + b.h / 2, h: true };
  return a.y <= b.y ? { x1: a.x + a.w / 2, y1: a.y + a.h, x2: b.x + b.w / 2, y2: b.y, h: false } : { x1: a.x + a.w / 2, y1: a.y, x2: b.x + b.w / 2, y2: b.y + b.h, h: false };
};
const curve = (a: Box, b: Box) => {
  const l = link(a, b);
  const mx = (l.x1 + l.x2) / 2, my = (l.y1 + l.y2) / 2;
  return { d: l.h ? `M${l.x1},${l.y1} C${mx},${l.y1} ${mx},${l.y2} ${l.x2},${l.y2}` : `M${l.x1},${l.y1} C${l.x1},${my} ${l.x2},${my} ${l.x2},${l.y2}`, mx, my };
};
/** The height for a line's label: the one nearest the middle of its line where it covers no box.
 *  Inside a container, below its title, covers nothing. */
export function labelY(x: number, y: number, chars: number, boxes: Iterable<[Box, boolean]>) {
  const half = chars * 3.4 + 8, all = [...boxes];
  const free = (at: number) => at >= 9 && all.every(([b, container]) =>
    x + half <= b.x || x - half >= b.x + b.w || at + 9 <= b.y || at - 9 >= b.y + b.h
    || (container && x - half >= b.x && x + half <= b.x + b.w && at - 9 >= b.y + HEAD && at + 9 <= b.y + b.h));
  // Never far from its line: a slight overlap reads better than a label that belongs to nothing.
  for (let step = 0; step <= 60; step += 4) {
    if (free(y + step)) return y + step;
    if (free(y - step)) return y - step;
  }
  return y;
}
/** Blocks that share a name and kind get the one fact that tells them apart: the subnet or network they sit in, else the end of their id. */
export function told(blocks: Block[]) {
  const groups = new Map<string, Block[]>();
  for (const b of blocks) groups.set(`${b.kind}\u0000${b.name}`, [...(groups.get(`${b.kind}\u0000${b.name}`) ?? []), b]);
  const name = new Map(blocks.map(b => [b.id, b.name]));
  const out = new Map<string, string>();
  for (const g of groups.values()) {
    if (g.length < 2) continue;
    const homes = g.map(b => (b.parent && name.get(b.parent)) || "");
    const apart = homes.every(h => h) && new Set(homes).size === g.length;
    g.forEach((b, i) => out.set(b.id, apart ? homes[i] : `…${b.id.slice(-6)}`));
  }
  return out;
}
const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);

type State = "bad" | "path" | undefined;
function BlockG({ b, box, container, state, extra, onKey, onClick }: { b: Block; box: Box; container: boolean; state: State; extra?: string; onKey(e: KeyboardEvent): void; onClick(): void }) {
  return (
    <g className={styles.blk} data-kind={b.kind} data-container={container || undefined} data-state={state}
      tabIndex={0} role={b.resource_id ? "button" : "group"} aria-label={`${b.name}, ${b.kind}${extra ? `, ${extra}` : ""}${state === "bad" ? ", blocks the path" : ""}${b.resource_id ? ", press Enter to open" : ""}`}
      onKeyDown={onKey} onClick={onClick}>
      <title>{extra ? `${b.name}, ${extra}` : b.name}</title>
      <rect className={styles.b} x={box.x} y={box.y} width={box.w} height={box.h} rx={container ? 16 : 14} />
      {container
        ? <text className={styles.zl} x={box.x + 12} y={box.y + 19}>{clip(b.name, Math.floor((box.w - 24) / 6.5))} <tspan className={styles.zs}>{b.kind}</tspan></text>
        : <><text className={styles.t} x={box.x + 14} y={box.y + 22}>{clip(b.name, 24)}</text><text className={styles.s} x={box.x + 14} y={box.y + 40}>{clip(`${b.kind}${extra ? ` · ${extra}` : ""}`, 28)}{state === "bad" ? ", blocks the path" : ""}</text></>}
    </g>
  );
}

/** A read-only diagram of one network or environment. Plain SVG; nothing on it can be edited. */
export default function Canvas({ target, title, now, path, onOpen, onClose }: {
  target: CanvasTarget; title: string; now: Date; path: PathOut | null; onOpen(id: string): void; onClose(): void;
}) {
  useReturnFocus();
  const q = useCanvas(target);
  const d = q.data;
  const root = useRef<HTMLElement>(null);
  const view = useRef<HTMLDivElement>(null);
  const [v, setV] = useState({ x: 0, y: 0, k: 1 });
  const drag = useRef<{ x: number; y: number; moved: number } | null>(null);
  const lay = useMemo(() => layout(d?.blocks ?? []), [d]);
  const extra = useMemo(() => told(d?.blocks ?? []), [d]);
  const on = useMemo(() => pathOnCanvas(path, d?.blocks ?? []), [path, d]);
  const drawn = on && on.nodes.length >= 2 ? on : null;
  const solid = useMemo(() => [...lay.containers.map(b => [lay.boxes.get(b.id)!, true] as [Box, boolean]), ...lay.leaves.map(b => [lay.boxes.get(b.id)!, false] as [Box, boolean])], [lay]);
  useEffect(() => { root.current?.focus(); }, []);

  const fit = useCallback(() => {
    const el = view.current;
    if (!el || !el.clientWidth) return;
    setV({ x: 0, y: 0, k: Math.max(0.2, Math.min(1, el.clientWidth / lay.w, el.clientHeight / lay.h)) });
  }, [lay]);
  useLayoutEffect(fit, [fit]);

  const zoom = useCallback((f: number, cx?: number, cy?: number) => setV(o => {
    const el = view.current;
    const px = cx ?? (el?.clientWidth ?? 0) / 2, py = cy ?? (el?.clientHeight ?? 0) / 2;
    const k = Math.min(3, Math.max(0.2, o.k * f));
    return { k, x: px - ((px - o.x) / o.k) * k, y: py - ((py - o.y) / o.k) * k };
  }), []);
  useEffect(() => {
    const el = view.current;
    if (!el) return;
    const wheel = (e: WheelEvent) => {
      if (!e.ctrlKey) return;
      e.preventDefault();
      const r = el.getBoundingClientRect();
      zoom(e.deltaY < 0 ? 1.15 : 1 / 1.15, e.clientX - r.left, e.clientY - r.top);
    };
    el.addEventListener("wheel", wheel, { passive: false });
    return () => el.removeEventListener("wheel", wheel);
  }, [zoom, d]);

  const onKey = (e: KeyboardEvent) => {
    if (e.target !== e.currentTarget) return;
    const step = 60;
    const m: Record<string, () => void> = {
      ArrowLeft: () => setV(o => ({ ...o, x: o.x + step })), ArrowRight: () => setV(o => ({ ...o, x: o.x - step })),
      ArrowUp: () => setV(o => ({ ...o, y: o.y + step })), ArrowDown: () => setV(o => ({ ...o, y: o.y - step })),
      "+": () => zoom(1.2), "=": () => zoom(1.2), "-": () => zoom(1 / 1.2), "0": fit,
    };
    if (m[e.key]) { e.preventDefault(); m[e.key](); }
  };
  const down = (e: PointerEvent) => { drag.current = { x: e.clientX, y: e.clientY, moved: 0 }; };
  const move = (e: PointerEvent) => {
    const s = drag.current;
    if (!s) return;
    const dx = e.clientX - s.x, dy = e.clientY - s.y;
    s.x = e.clientX; s.y = e.clientY; s.moved += Math.abs(dx) + Math.abs(dy);
    // Captured only once it is a drag: capturing on press would take the click from the block.
    if (s.moved >= 5) (e.currentTarget as Element).setPointerCapture?.(e.pointerId);
    setV(o => ({ ...o, x: o.x + dx, y: o.y + dy }));
  };
  const open = (b: Block) => { if (b.resource_id) onOpen(b.resource_id); };
  const blockKey = (b: Block) => (e: KeyboardEvent) => { if (e.key === "Enter") { e.preventDefault(); e.stopPropagation(); open(b); } };
  const click = (b: Block) => () => { if ((drag.current?.moved ?? 0) < 5) open(b); };
  const badIds = new Set(drawn?.nodes.filter(n => n.bad).map(n => n.id));
  const onIds = new Set(drawn?.nodes.map(n => n.id));
  const st = (b: Block): State => (badIds.has(b.id) ? "bad" : onIds.has(b.id) ? "path" : undefined);

  const taken = [...solid]; // each line label placed also keeps the next ones off itself
  const place = (x: number, y: number, chars: number) => {
    const at = labelY(x, y, chars, taken);
    taken.push([{ x: x - chars * 3.4 - 8, y: at - 9, w: chars * 6.8 + 16, h: 18 }, false]);
    return at;
  };
  return (
    <aside ref={root} className={styles.cvPanel} role="dialog" aria-label={`Canvas ${d?.title ?? title}`} tabIndex={-1} onKeyDown={e => { if (e.key === "Escape") { e.stopPropagation(); onClose(); } }}>
      <div className={styles.panelHead}>
        <h2>{d?.title ?? title}</h2>
        <span className={styles.zoomBar}>
          <button type="button" className={`${styles.btn} ${styles.btnSm}`} aria-label="Zoom out" onClick={() => zoom(1 / 1.2)}>-</button>
          <button type="button" className={`${styles.btn} ${styles.btnSm}`} aria-label="Zoom in" onClick={() => zoom(1.2)}>+</button>
          <button type="button" className={`${styles.btn} ${styles.btnSm}`} onClick={fit}>Fit</button>
        </span>
        <button type="button" className={`${styles.btn} ${styles.btnGhost}`} onClick={onClose}>Close</button>
      </div>
      <div className={styles.cvNotes}>
        {q.isPending && <p className={styles.hint} role="status"><span className={styles.spin} aria-hidden="true" /> Reading the network…</p>}
        {q.isError && <p className={styles.alert} data-tone="bad" role="alert"><span>{failure(q.error)}</span></p>}
        {d && <Meta d={d} now={now} />}
        {d?.syncing && <button type="button" className={`${styles.btn} ${styles.btnSm}`} disabled={q.isFetching} onClick={() => void q.refetch()}>Try again</button>}
        {d?.notes.map((n, i) => <p key={i} className={styles.hint}>{n}</p>)}
        {path && !drawn && d && <p className={styles.hint}>The last path check is not drawn here: its parts are not in this view.</p>}
        {d && d.blocks.length === 0 && !d.error && <p className={styles.hint}>Nothing to draw here yet.</p>}
        {d && d.blocks.length > 0 && (
          <p className={styles.legend}>
            {d.lines.length > 0 && <><span><i className={styles.swatch} />Rule, route or target</span><span><i className={`${styles.swatch} ${styles.swDash}`} />Peering or DNS</span></>}
            {drawn && <span><i className={styles.swatch} data-tone={drawn.tone === "bad" ? "ok" : drawn.tone} />Path checked{drawn.tone === "bad" ? <><i className={styles.swatch} data-tone="bad" />Where it is blocked</> : ""}</span>}
            <span className={styles.hint}>Drag to move, ctrl and wheel to zoom, Tab to a block and Enter to open it</span>
          </p>
        )}
      </div>
      {d && d.blocks.length > 0 && (
        <div ref={view} className={styles.cvView} tabIndex={0} role="group" aria-label="Canvas. Arrow keys move it, plus and minus zoom" onKeyDown={onKey}
          onPointerDown={down} onPointerMove={move} onPointerLeave={() => { drag.current = null; }} onPointerUp={() => { setTimeout(() => { drag.current = null; }, 0); }}>
          <svg className={styles.cvSvg} role="presentation">
            <g transform={`translate(${v.x} ${v.y}) scale(${v.k})`}>
              {lay.containers.map(b => <BlockG key={b.id} b={b} box={lay.boxes.get(b.id)!} container state={st(b)} extra={extra.get(b.id)} onKey={blockKey(b)} onClick={click(b)} />)}
              {d.lines.map((l, i) => {
                const a = lay.boxes.get(l.a), b = lay.boxes.get(l.b);
                if (!a || !b) return null;
                const c = curve(a, b);
                const ly = l.label ? place(c.mx, c.my, l.label.length) : c.my;
                return (
                  <g key={i} className={styles.lineG} data-faint={drawn ? true : undefined}>
                    <path d={c.d} className={`${styles.ln} ${l.kind === "peering" || l.kind === "dns" ? styles.dash : ""}`} data-kind={l.kind} />
                    {l.label && <g className={styles.pl}><rect x={c.mx - l.label.length * 3.4 - 8} y={ly - 9} width={l.label.length * 6.8 + 16} height={18} rx={9} /><text x={c.mx} y={ly + 4} textAnchor="middle">{l.label}</text></g>}
                  </g>
                );
              })}
              {drawn?.nodes.slice(1).map((n, i) => {
                const a = lay.boxes.get(drawn.nodes[i].id), b = lay.boxes.get(n.id);
                return a && b ? <path key={i} d={curve(a, b).d} className={styles.pth} data-tone={n.redIn ? "bad" : drawn.tone === "bad" ? "ok" : drawn.tone} /> : null;
              })}
              {lay.leaves.map(b => <BlockG key={b.id} b={b} box={lay.boxes.get(b.id)!} container={false} state={st(b)} extra={extra.get(b.id)} onKey={blockKey(b)} onClick={click(b)} />)}
              {(() => { // on top of the blocks: the rule that stops it, on the first red segment
                const i = drawn?.nodes.findIndex((n, at) => at > 0 && n.redIn) ?? -1;
                const a = i > 0 && lay.boxes.get(drawn!.nodes[i - 1].id), b = i > 0 && lay.boxes.get(drawn!.nodes[i].id);
                if (!a || !b || !drawn?.why) return null;
                const { mx, my } = curve(a, b), said = clip(drawn.why, 60);
                const ly = place(mx, my, said.length);
                return <g className={styles.pl}><title>{drawn.why}</title><rect x={mx - said.length * 3.4 - 8} y={ly - 9} width={said.length * 6.8 + 16} height={18} rx={9} /><text x={mx} y={ly + 4} textAnchor="middle">{said}</text></g>;
              })()}
            </g>
          </svg>
        </div>
      )}
    </aside>
  );
}
