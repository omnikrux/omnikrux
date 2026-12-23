// The panes of the agent terminal: a tree of splits, at most four panes, one session in one pane at most.
export interface Pane { k: "pane"; id: string; s: string | null }
export interface Split { k: "split"; id: string; dir: "row" | "col"; r: number; a: Node; b: Node }
export type Node = Pane | Split;
export interface Layout { root: Node; cur: string }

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
const map = (node: Node, f: (n: Node) => Node | undefined): Node => {
  const out = f(node);
  if (out) return out;
  return node.k === "pane" ? node : { ...node, a: map(node.a, f), b: map(node.b, f) };
};

/** A new empty pane beside (row) or below (col) the pane, which stays as it is. */
export function split(l: Layout, id: string, dir: Split["dir"]): Layout {
  if (panesOf(l.root).length >= MAX_PANES) return l;
  const added = pane();
  const root = map(l.root, (x) => (x.k === "pane" && x.id === id ? { k: "split", id: uid(), dir, r: 0.5, a: x, b: added } : undefined));
  return root === l.root ? l : { root, cur: added.id };
}
/** The pane goes, its sibling takes the room. The last pane stays. */
export function close(l: Layout, id: string): Layout {
  const all = panesOf(l.root);
  if (all.length < 2) return l;
  const root = map(l.root, (x) => (x.k === "split" && ((x.a.k === "pane" && x.a.id === id) || (x.b.k === "pane" && x.b.id === id)) ? (x.a.k === "pane" && x.a.id === id ? x.b : x.a) : undefined));
  const left = panesOf(root);
  return { root, cur: left.some((p) => p.id === l.cur) ? l.cur : left[0].id };
}
/** A tab was clicked: in front in the pane that holds it, else in the current pane. */
export function show(l: Layout, session: string): Layout {
  const held = panesOf(l.root).find((p) => p.s === session);
  if (held) return { ...l, cur: held.id };
  return { ...l, root: map(l.root, (x) => (x.k === "pane" && x.id === l.cur ? { ...x, s: session } : undefined)) };
}
/** A session is shown in this pane (dragged there): the pane that held it takes what this one showed. */
export function put(l: Layout, id: string, session: string): Layout {
  const all = panesOf(l.root), to = all.find((p) => p.id === id), from = all.find((p) => p.s === session);
  if (!to || to === from) return { ...l, cur: id };
  const root = map(l.root, (x) => (x.k !== "pane" ? undefined : x.id === id ? { ...x, s: session } : from && x.id === from.id ? { ...x, s: to.s } : undefined));
  return { root, cur: id };
}
/** A session ended: its pane goes when there is another pane, else it shows nothing. */
export function drop(l: Layout, session: string): Layout {
  const held = panesOf(l.root).find((p) => p.s === session);
  if (!held) return l;
  return panesOf(l.root).length > 1 ? close(l, held.id) : empty(l, session);
}
/** The current pane shows nothing (its session was left). */
export const empty = (l: Layout, session: string): Layout => ({ ...l, root: map(l.root, (x) => (x.k === "pane" && x.s === session ? { ...x, s: null } : undefined)) });
export const focus = (l: Layout, id: string): Layout => (l.cur === id ? l : { ...l, cur: id });
export function setRatio(l: Layout, id: string, r: number): Layout {
  const v = Math.min(1 - LOW, Math.max(LOW, r));
  return { ...l, root: map(l.root, (x) => (x.k === "split" && x.id === id ? { ...x, r: v } : undefined)) };
}
export function next(l: Layout): Layout {
  const all = panesOf(l.root);
  return { ...l, cur: all[(all.findIndex((p) => p.id === l.cur) + 1) % all.length].id };
}
