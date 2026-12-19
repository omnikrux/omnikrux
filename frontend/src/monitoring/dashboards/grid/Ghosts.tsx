// What the assistant prepared for this dashboard, drawn where it would land and never saved: a new panel as a
// dashed ghost in its place, a changed field next to the old one. The plan answer carries the whole before and
// after documents, so nothing is computed from the server again. Lives in the Monitoring chunk.
import type { CSSProperties } from "react";
import type { Proposal } from "../../../features/shell/assistant";
import s from "./Ghosts.module.css";

interface Box { id: string; title?: string; layout?: { x: number; y: number; w: number; h: number } }
type Doc = { panels?: Box[] } | null | undefined;

const area = (l: NonNullable<Box["layout"]>) => ({ "--col": `${l.x + 1} / span ${l.w}`, "--row": `${l.y + 1} / span ${l.h}` }) as CSSProperties;
const show = (v: unknown) => (v === undefined ? "none" : typeof v === "string" ? v : JSON.stringify(v));

/** Leaf by leaf differences of one panel: path, old, new. */
export function fieldChanges(a: unknown, b: unknown, path = ""): { path: string; old: unknown; now: unknown }[] {
  const obj = (v: unknown): v is Record<string, unknown> => typeof v === "object" && v !== null && !Array.isArray(v);
  if (obj(a) && obj(b)) {
    return [...new Set([...Object.keys(a), ...Object.keys(b)])].flatMap((k) => fieldChanges(a[k], b[k], path ? `${path}.${k}` : k));
  }
  return JSON.stringify(a) === JSON.stringify(b) ? [] : [{ path, old: a, now: b }];
}

export function Ghosts({ proposals }: { proposals: Proposal[] }) {
  return (
    <>
      {proposals.flatMap((p) => {
        const before = (p.before as Doc)?.panels ?? [];
        const after = (p.after as Doc)?.panels ?? [];
        const gone = before.filter((b) => b.layout && !after.some((a) => a.id === b.id));
        return [...gone.map((b) => (
          <div key={`${p.id}:${b.id}:gone`} className={`${s.add} ${s.gone}`} style={area(b.layout!)} data-ghost="removed" role="note" aria-label={`Proposed removal: ${b.title ?? b.id}`}>
            <span className={s.tag}>Removed</span>
            <span className={s.title}>{b.title ?? b.id}</span>
          </div>
        )), ...after.flatMap((panel) => {
          const was = before.find((b) => b.id === panel.id);
          if (!panel.layout) return [];
          if (!was) {
            return [(
              <div key={`${p.id}:${panel.id}`} className={s.add} style={area(panel.layout)} data-ghost="new" role="note" aria-label={`Proposed new panel: ${panel.title ?? panel.id}`}>
                <span className={s.tag}>Proposed</span>
                <span className={s.title}>{panel.title ?? panel.id}</span>
              </div>
            )];
          }
          const diffs = fieldChanges(was, panel);
          if (diffs.length === 0) return [];
          const moved = was.layout && JSON.stringify(was.layout) !== JSON.stringify(panel.layout);
          return [...(moved ? [(
            <div key={`${p.id}:${panel.id}:to`} className={s.add} style={area(panel.layout)} data-ghost="moved" role="note" aria-label={`Proposed place for ${panel.title ?? panel.id}`}>
              <span className={s.tag}>Moves here</span>
            </div>
          )] : []), (
            <ul key={`${p.id}:${panel.id}`} className={s.change} style={area(was.layout ?? panel.layout)} data-ghost="changed" aria-label={`Proposed changes to ${was.title ?? panel.id}`}>
              {diffs.slice(0, 4).map((d) => (
                <li key={d.path}><span className={s.path}>{d.path}</span> <span className={s.old}>{show(d.old)}</span> <span className={s.now}>{show(d.now)}</span></li>
              ))}
              {diffs.length > 4 && <li className={s.path}>+{diffs.length - 4} more</li>}
            </ul>
          )];
        })];
      })}
    </>
  );
}
