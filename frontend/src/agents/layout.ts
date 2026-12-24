// The panes of the agent terminal: a tree of splits, at most four panes, one session in one pane at most.
export interface Pane { k: "pane"; id: string; s: string | null }
export interface Split { k: "split"; id: string; dir: "row" | "col"; r: number; a: Node; b: Node }
export type Node = Pane | Split;
export type Side = "left" | "right" | "up" | "down";
/** `zoom` is the pane that fills the whole area, while the others wait. */
export interface Layout { root: Node; cur: string; zoom?: string }

export const MAX_PANES = 4;
const LOW = 0.15;
let n = 0;
const uid = () => `n${Date.now().toString(36)}${(n++).toString(36)}`;
const pane = (s: string | null = null): Pane => ({ k: "pane", id: uid(), s });

export function fresh(): Layout {
  const p = pane();
  return { root: p, cur: p.id };
}
export const panesOf = (node: Node): Pane[] => (node.k === "pane" ? [node] : [...panesOf(node.a), ...panesOf(node.b)]);
/** Zoom only holds while the zoomed pane is the current one. */
const fit = (l: Layout): Layout => (l.zoom && l.zoom !== l.cur ? { root: l.root, cur: l.cur } : l);
const map = (node: Node, f: (n: Node) => Node | undefined): Node => {
  const out = f(node);
  if (out) return out;
  return node.k === "pane" ? node : { ...node, a: map(node.a, f), b: map(node.b, f) };
};

/** A new empty pane on this side of the pane, which stays as it is. */
export function split(l: Layout, id: string, side: Side): Layout {
  if (panesOf(l.root).length >= MAX_PANES) return l;
  const added = pane(), first = side === "left" || side === "up";
  const root = map(l.root, (x) => (x.k === "pane" && x.id === id ? { k: "split", id: uid(), dir: side === "left" || side === "right" ? "row" : "col", r: 0.5, a: first ? added : x, b: first ? x : added } : undefined));
  return root === l.root ? l : fit({ ...l, root, cur: added.id });
}
/** The pane goes, its sibling takes the room (and the focus, when the pane had it). The last pane stays. */
export function close(l: Layout, id: string): Layout {
  if (panesOf(l.root).length < 2) return l;
  let took: Node | undefined;
  const root = map(l.root, (x) => {
    if (x.k !== "split") return undefined;
    const mine = x.a.k === "pane" && x.a.id === id ? x.b : x.b.k === "pane" && x.b.id === id ? x.a : undefined;
    if (mine) took = mine;
    return mine;
  });
  return fit({ ...l, root, cur: l.cur === id && took ? panesOf(took)[0].id : l.cur });
}
/** A tab was clicked: in front in the pane that holds it, else in the current pane. */
export function show(l: Layout, session: string): Layout {
  const held = panesOf(l.root).find((p) => p.s === session);
  if (held) return fit({ ...l, cur: held.id });
  return { ...l, root: map(l.root, (x) => (x.k === "pane" && x.id === l.cur ? { ...x, s: session } : undefined)) };
}
/** A session is shown in this pane (dragged there): the pane that held it takes what this one showed. */
export function put(l: Layout, id: string, session: string): Layout {
  const all = panesOf(l.root), to = all.find((p) => p.id === id), from = all.find((p) => p.s === session);
  if (!to || to === from) return fit({ ...l, cur: id });
  const root = map(l.root, (x) => (x.k !== "pane" ? undefined : x.id === id ? { ...x, s: session } : from && x.id === from.id ? { ...x, s: to.s } : undefined));
  return fit({ ...l, root, cur: id });
}
/** A session ended: its pane goes when there is another pane, else it shows nothing. */
export function drop(l: Layout, session: string): Layout {
  const held = panesOf(l.root).find((p) => p.s === session);
  if (!held) return l;
  return panesOf(l.root).length > 1 ? close(l, held.id) : empty(l, session);
}
/** The current pane shows nothing (its session was left). */
export const empty = (l: Layout, session: string): Layout => ({ ...l, root: map(l.root, (x) => (x.k === "pane" && x.s === session ? { ...x, s: null } : undefined)) });
export const focus = (l: Layout, id: string): Layout => (l.cur === id ? l : fit({ ...l, cur: id }));
export function setRatio(l: Layout, id: string, r: number): Layout {
  const v = Math.min(1 - LOW, Math.max(LOW, r));
  return { ...l, root: map(l.root, (x) => (x.k === "split" && x.id === id ? { ...x, r: v } : undefined)) };
}
/** The pane fills the whole area, or goes back. One pane has nothing to fill. */
export const toggleZoom = (l: Layout): Layout => (l.zoom ? { root: l.root, cur: l.cur } : panesOf(l.root).length > 1 ? { ...l, zoom: l.cur } : l);

interface Box { x: number; y: number; w: number; h: number }
const boxes = (node: Node, b: Box, out = new Map<string, Box>()): Map<string, Box> => {
  if (node.k === "pane") return out.set(node.id, b);
  const row = node.dir === "row";
  boxes(node.a, row ? { ...b, w: b.w * node.r } : { ...b, h: b.h * node.r }, out);
  boxes(node.b, row ? { ...b, x: b.x + b.w * node.r, w: b.w * (1 - node.r) } : { ...b, y: b.y + b.h * node.r, h: b.h * (1 - node.r) }, out);
  return out;
};
/** The current pane becomes the one next to it on this side (the nearest, then the most alongside); null when there is none. */
export function go(l: Layout, side: Side): Layout | null {
  if (l.zoom) return null;
  const all = boxes(l.root, { x: 0, y: 0, w: 1, h: 1 }), me = all.get(l.cur);
  if (!me) return null;
  const E = 1e-6, horizontal = side === "left" || side === "right";
  let best: { id: string; gap: number; along: number } | undefined;
  for (const [id, b] of all) {
    if (id === l.cur) continue;
    const gap = side === "right" ? b.x - (me.x + me.w) : side === "left" ? me.x - (b.x + b.w) : side === "down" ? b.y - (me.y + me.h) : me.y - (b.y + b.h);
    const along = horizontal ? Math.min(me.y + me.h, b.y + b.h) - Math.max(me.y, b.y) : Math.min(me.x + me.w, b.x + b.w) - Math.max(me.x, b.x);
    if (gap < -E || along <= E) continue;
    if (!best || gap < best.gap - E || (Math.abs(gap - best.gap) <= E && along > best.along)) best = { id, gap, along };
  }
  return best ? { ...l, cur: best.id } : null;
}
/** The divider next to the current pane moves this way, so the pane grows or shrinks. The nearest split along that line moves. */
export function resize(l: Layout, side: Side, step = 0.05): Layout {
  const row = side === "left" || side === "right", d = side === "right" || side === "down" ? step : -step;
  const path = (node: Node): Split[] | null => {
    if (node.k === "pane") return node.id === l.cur ? [] : null;
    const a = path(node.a) ?? path(node.b);
    return a && [...a, node];
  };
  const hit = path(l.root)?.find((x) => x.dir === (row ? "row" : "col"));
  return hit ? setRatio(l, hit.id, hit.r + d) : l;
}
