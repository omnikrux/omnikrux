import { useMemo, useState, type KeyboardEvent } from "react";
import { failure, HttpError } from "../../api/http";
import { plural } from "../discovery/parts";
import { useGraph, type GraphNode, type GraphOut } from "./api";
import shared from "../Infra.module.css";
import styles from "./Build.module.css";

const COLUMNS: Record<GraphNode["column"], string> = {
  outside: "From other states", network: "Network and access", blocks: "Building blocks", running: "Running things", users: "What uses them",
};
const W = 240, H = 52, GAP_X = 60, GAP_Y = 14, EDGE = 24, HEAD = 34;
// Arrows between two boxes of one column bow out to the left by BOW, so the first column starts further in.
const BOW = 44;
interface Box { x: number; y: number }

/**
 * One column per kind of resource, left to right. Each node sits near the average height of what it
 * refers to in the columns before it, so lines stay short.
 */
function layout({ nodes, edges }: Pick<GraphOut, "nodes" | "edges">) {
  const boxes = new Map<string, Box>();
  const columns = (Object.keys(COLUMNS) as GraphNode["column"][]).map(id => ({ id, nodes: nodes.filter(n => n.column === id) })).filter(c => c.nodes.length);
  const heads = columns.map((c, i) => {
    const x = BOW + i * (W + GAP_X);
    const wanted = new Map(c.nodes.map(n => {
      const ys = edges.filter(e => e.from === n.id).flatMap(e => boxes.get(e.to)?.y ?? []);
      return [n.id, ys.length ? ys.reduce((a, b) => a + b, 0) / ys.length : Infinity] as const;
    }));
    // The server's order (type, name) decides ties and the first column.
    c.nodes.sort((a, b) => wanted.get(a.id)! - wanted.get(b.id)! || 0);
    c.nodes.forEach((n, row) => boxes.set(n.id, { x, y: EDGE + HEAD + row * (H + GAP_Y) }));
    return { id: c.id, x, text: COLUMNS[c.id] };
  });
  const tall = Math.max(0, ...columns.map(c => c.nodes.length));
  return {
    boxes, heads, order: columns.flatMap(c => c.nodes),
    w: BOW + EDGE + columns.length * W + Math.max(0, columns.length - 1) * GAP_X,
    h: EDGE * 2 + HEAD + tall * (H + GAP_Y) - GAP_Y,
  };
}

/**
 * From the resource to what it refers to; two in one column bow out to the left. Rows line up across
 * columns, so a line that passes a column runs in the gap above the resource's row, behind no box.
 */
function line(a: Box, b: Box) {
  const y1 = a.y + H / 2, y2 = b.y + H / 2;
  if (a.x === b.x) return `M${a.x},${y1} C${a.x - BOW},${y1} ${b.x - BOW},${y2} ${b.x},${y2}`;
  const x1 = a.x > b.x ? a.x : a.x + W, x2 = a.x > b.x ? b.x + W : b.x;
  const step = x1 > x2 ? -GAP_X : GAP_X;
  if (Math.abs(x2 - x1) > GAP_X) {
    const lane = a.y - GAP_Y / 2;
    return `M${x1},${y1} C${x1 + step / 2},${y1} ${x1 + step / 2},${lane} ${x1 + step},${lane} H${x2 - step} C${x2 - step / 2},${lane} ${x2 - step / 2},${y2} ${x2},${y2}`;
  }
  return `M${x1},${y1} C${(x1 + x2) / 2},${y1} ${(x1 + x2) / 2},${y2} ${x2},${y2}`;
}
const clip = (s: string, n: number) => (s.length > n ? `${s.slice(0, n - 1)}…` : s);
// Types of one kind differ at their end (…_bucket_policy), so that is the part to keep.
const tail = (s: string, n: number) => { const t = s.replace(/^(aws|azurerm|google|oci|hcloud|digitalocean|proxmox|vsphere|cloudflare)_/, ""); return t.length > n ? `…${t.slice(1 - n)}` : t; };
const subtitle = (n: GraphNode) => (n.count > 1 ? plural(n.count, "resource") : n.type);
const changes = (n: number) => `${plural(n, "change")} to decide`;

/** The resources inside one environment's state and what each refers to. Read only. */
export default function Graph({ envId, onOpen }: { envId: string; onOpen(id: string): void }) {
  const [fold, setFold] = useState<"auto" | "on" | "off">("auto");
  const [selected, setSelected] = useState<string | null>(null);
  const q = useGraph(envId, fold);
  const d = q.data;
  const lay = useMemo(() => layout(d ?? { nodes: [], edges: [] }), [d]);

  if (q.isError && q.error instanceof HttpError && q.error.status === 409) {
    return <section className={`${shared.island} ${styles.graph}`} aria-label="Graph"><p className={styles.cvEmpty}>This environment has no state yet. Apply its first plan, or write its code, to see its graph.</p></section>;
  }
  const chosen = lay.order.find(n => n.id === selected);
  const near = new Set(chosen ? [chosen.id, ...d!.edges.flatMap(e => (e.from === chosen.id ? [e.to] : e.to === chosen.id ? [e.from] : []))] : []);
  const pick = (n: GraphNode) => { setSelected(n.id); if (n.resource_id) onOpen(n.resource_id); };

  return (
    <section className={`${shared.island} ${styles.graph}`} aria-label="Graph"
      onKeyDown={e => { if (e.key === "Escape" && chosen) { e.stopPropagation(); setSelected(null); } }}>
      <div className={styles.graphHead}>
        <span>{d ? "An arrow goes from a resource to what it refers to. Dashed ones belong to other states." : ""}</span>
        <span className={shared.push} />
        {d && <label className={styles.protect}><input type="checkbox" checked={d.folded} onChange={e => { setSelected(null); setFold(e.target.checked ? "on" : "off"); }} /> Fold same types</label>}
      </div>
      {q.isError && <p className={shared.alert} data-tone="bad" role="alert"><span>{failure(q.error)}</span><button type="button" className={shared.btn} onClick={() => void q.refetch()}>Try again</button></p>}
      {d?.notes.map(n => <p key={n} className={`${shared.hint} ${styles.pad}`}>{n}</p>)}
      {chosen && chosen.drift > 0 && (
        <p className={shared.alert} data-tone="bad" role="status"><span><b>{chosen.name}</b>: {changes(chosen.drift)}. <a href={`#/infra/drift?environment=${encodeURIComponent(envId)}`}>Review the drift</a></span></p>
      )}
      {q.isPending && (
        <div className={styles.skeleton} role="status" aria-label="Loading the graph">
          {[3, 5, 2].map((rows, i) => <span key={i}>{Array.from({ length: rows }, (_, j) => <i key={j} />)}</span>)}
        </div>
      )}
      {d && (
        <div className={styles.graphView} tabIndex={0} role="group" aria-label="Resources and what they refer to. Tab to a resource and press Enter to open it, Escape clears the highlight">
          <svg width={lay.w} height={lay.h} onClick={e => { if (e.target === e.currentTarget) setSelected(null); }}>
            <defs>
              <marker id="okx-graph-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="7" markerHeight="7" orient="auto-start-reverse"><path d="M0,0 L8,4 L0,8 z" className={styles.arrow} /></marker>
            </defs>
            {lay.heads.map(h => <text key={h.id} className={styles.colHead} x={h.x} y={EDGE + 12}>{h.text}</text>)}
            {d.edges.map(e => {
              const a = lay.boxes.get(e.from), b = lay.boxes.get(e.to);
              const on = chosen && (e.from === chosen.id || e.to === chosen.id);
              return a && b ? <path key={`${e.from} ${e.to}`} d={line(a, b)} className={styles.edge} data-on={on || undefined} data-faint={(chosen && !on) || undefined} markerEnd="url(#okx-graph-arrow)" /> : null;
            })}
            {lay.order.map(n => {
              const box = lay.boxes.get(n.id)!;
              const key = (e: KeyboardEvent) => { if (e.key === "Enter" || e.key === " ") { e.preventDefault(); pick(n); } };
              return (
                <g key={n.id} className={`${shared.blk} ${styles.node}`} role="button" tabIndex={0} aria-pressed={n.id === selected}
                  aria-label={`${n.name}, ${subtitle(n)}, ${COLUMNS[n.column].toLowerCase()}${n.external ? ", from another state" : ""}${n.drift ? `, ${changes(n.drift)}` : ""}`}
                  data-external={n.external || undefined} data-drift={n.drift > 0 || undefined} data-on={n.id === selected || undefined} data-faint={(chosen && !near.has(n.id)) || undefined}
                  onClick={() => pick(n)} onKeyDown={key}>
                  <title>{n.id}</title>
                  {n.count > 1 && <rect className={shared.b} x={box.x + 5} y={box.y + 5} width={W} height={H} rx={14} />}
                  <rect className={shared.b} x={box.x} y={box.y} width={W} height={H} rx={14} />
                  <text className={shared.t} x={box.x + 14} y={box.y + 22}>{clip(n.name, 30)}</text>
                  <text className={shared.s} x={box.x + 14} y={box.y + 40}>{tail(subtitle(n), 32)}</text>
                  {n.drift > 0 && <g className={styles.badge}><circle cx={box.x + W - 4} cy={box.y + 4} r={10} /><text x={box.x + W - 4} y={box.y + 8} textAnchor="middle">{n.drift}</text></g>}
                </g>
              );
            })}
          </svg>
        </div>
      )}
    </section>
  );
}
