import { useEffect } from "react";
import type { ScopeCluster } from "./TopBar";
import s from "./TopBar.module.css";

/** The clusters that did not fit the top bar: Escape or a click outside closes it, and Escape returns focus to its button. */
export default function MoreClusters({ at, clusters, except, onClose }: { at: { top: number; left: number }; clusters: ScopeCluster[]; except: HTMLElement | null; onClose: (back: boolean) => void }) {
  useEffect(() => {
    const esc = (e: KeyboardEvent) => { if (e.key === "Escape") onClose(true); };
    const away = (e: Event) => { if (!(e.target as Element).closest?.("[data-more-list]") && e.target !== except) onClose(false); };
    document.addEventListener("keydown", esc);
    document.addEventListener("pointerdown", away);
    return () => { document.removeEventListener("keydown", esc); document.removeEventListener("pointerdown", away); };
  });
  return <ul className={s.list} data-more-list aria-label="More clusters in view" style={at}>
    {clusters.map((c) => <li key={c.cluster.id}><span>{c.cluster.name}</span>{c.failing > 0 && <span className={s.cnt}>{c.failing}<span className={s.sr}> failing{c.noun ? ` ${c.noun}` : ""}</span></span>}</li>)}
  </ul>;
}
