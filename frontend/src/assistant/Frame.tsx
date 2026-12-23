// The assistant's window (D26): moved, resized, fullscreen, back to its pill. The shell loads this lazily.
// What is inside the window is Body (phase 4); the frame only holds it.
import { lazy, Suspense, useEffect, useRef, useState, type KeyboardEvent, type PointerEvent } from "react";
import { appName } from "../features/shell/apps";
import { get, setWin, useAssistant } from "../features/shell/assistant";
import { chip } from "./chip";
import { Icon } from "./Icon";
import { useContext_ } from "./ctx";
import s from "./Frame.module.css";

const Body = lazy(() => import("./Body"));
export const MIN_W = 340, MIN_H = 360, KEEP = 96, HEADER = 72; // HEADER: a new window starts below the page's top buttons
interface Geo { x: number; y: number; w: number; h: number }
const clamp = (v: number, lo: number, hi: number) => Math.min(Math.max(v, lo), Math.max(lo, hi));

/** Inside the browser window, never fully off screen: at least the title bar stays visible. */
export function fit(g: Partial<Geo>, vw = innerWidth, vh = innerHeight): Geo {
  const w = clamp(g.w ?? 420, MIN_W, vw), h = clamp(g.h ?? 620, MIN_H, g.y === undefined ? vh - HEADER - 20 : vh);
  return { w, h, x: clamp(g.x ?? vw - w - 20, KEEP - w, vw - KEEP), y: clamp(g.y ?? vh - h - 20, g.y === undefined ? HEADER : 0, vh - 40) };
}
type Dir = "n" | "s" | "e" | "w" | "ne" | "nw" | "se" | "sw";
const DIRS: Dir[] = ["n", "s", "e", "w", "ne", "nw", "se", "sw"];
/** One edge or corner dragged by (dx, dy): the opposite edge stays put, the minimum size holds. */
export function resized(dir: Dir, g: Geo, dx: number, dy: number): Geo {
  let { x, y, w, h } = g;
  if (dir.includes("e")) w = Math.max(MIN_W, g.w + dx);
  if (dir.includes("s")) h = Math.max(MIN_H, g.h + dy);
  if (dir.includes("w")) { w = Math.max(MIN_W, g.w - dx); x = g.x + g.w - w; }
  if (dir.includes("n")) { h = Math.max(MIN_H, g.h - dy); y = g.y + g.h - h; }
  return { x, y, w, h };
}

export default function Frame({ phone }: { phone: boolean }) {
  const win = useAssistant("win"), ctx = useContext_();
  const [live, setLive] = useState<Geo | null>(null);
  const [, tick] = useState(0);
  // Focus goes back to what opened the window (the pill, the palette) when it closes.
  useEffect(() => { const from = document.activeElement as HTMLElement | null; return () => { if (from?.isConnected && from !== document.body) from.focus({ preventScroll: true }); }; }, []);
  const box = useRef<HTMLElement>(null);
  const full = win.mode === "full";
  // The browser got smaller: pull the window back in.
  useEffect(() => {
    const on = () => { tick(n => n + 1); const w = get("win"); if (w.x !== undefined) setWin(fit(w)); };
    addEventListener("resize", on);
    return () => removeEventListener("resize", on);
  }, []);
  const geo = live ?? fit(win);
  // Fullscreen fills the content area below the top bar; the rail stays.
  const bounds = full || phone ? document.querySelector("[data-assistant-bounds]")?.getBoundingClientRect() : undefined;
  const style = bounds ? { left: bounds.left, top: bounds.top, width: bounds.width, height: bounds.height } : { left: geo.x, top: geo.y, width: geo.w, height: geo.h };

  const gesture = (e: PointerEvent, dir: Dir | "move") => {
    if (full || phone || e.button !== 0 || (e.target as HTMLElement).closest("button")) return;
    const from = geo, sx = e.clientX, sy = e.clientY;
    const el = e.currentTarget as HTMLElement;
    el.setPointerCapture(e.pointerId);
    let last = from, moved = false;
    const move = (m: globalThis.PointerEvent) => {
      const dx = m.clientX - sx, dy = m.clientY - sy;
      moved = true;
      last = fit(dir === "move" ? { ...from, x: from.x + dx, y: from.y + dy } : resized(dir, from, dx, dy));
      setLive(last);
    };
    const up = () => { el.removeEventListener("pointermove", move); el.removeEventListener("pointerup", up); el.removeEventListener("pointercancel", up); if (moved) setWin(last); setLive(null); };
    el.addEventListener("pointermove", move); el.addEventListener("pointerup", up); el.addEventListener("pointercancel", up);
  };
  const step = (e: KeyboardEvent) => {
    const d = { ArrowLeft: [-16, 0], ArrowRight: [16, 0], ArrowUp: [0, -16], ArrowDown: [0, 16] }[e.key];
    if (!d || e.target !== e.currentTarget || full || phone) return;
    e.preventDefault();
    setWin(fit({ ...geo, x: geo.x + d[0], y: geo.y + d[1] }));
  };
  const leave = (e: KeyboardEvent) => { if (e.key === "Escape") { e.stopPropagation(); document.querySelector<HTMLElement>("main[data-page-keys]")?.focus({ preventScroll: true }); } };
  const toggleFull = () => setWin({ mode: full ? "normal" : "full" });
  const title = ctx ? chip(ctx, appName(ctx.app)) : "";
  return (
    <section ref={box} className={s.win} style={style} data-mode={win.mode} data-phone={phone || undefined} role="dialog" aria-modal="false" aria-label="OmniKrux assistant" onKeyDown={leave}>
      <header className={s.bar} tabIndex={0} aria-label="OmniKrux assistant window. Arrow keys move it." onPointerDown={e => gesture(e, "move")} onDoubleClick={e => { if (!phone && !(e.target as HTMLElement).closest("button")) toggleFull(); }} onKeyDown={step}>
        <strong className={s.name}><Icon name="assistant" />OmniKrux assistant</strong>
        <span className={s.grow} />
        <button type="button" onClick={() => setWin({ mode: "min" })} aria-label="Minimize to the pill"><Icon name="min" size={15} /></button>
        {!phone && <button type="button" onClick={toggleFull} aria-label={full ? "Restore the window" : "Fullscreen"}><Icon name={full ? "restore" : "full"} size={15} /></button>}
        <button type="button" onClick={() => setWin({ mode: "min", x: undefined, y: undefined, w: undefined, h: undefined })} aria-label="Close the window and put the pill back in the corner"><Icon name="close" size={15} /></button>
      </header>
      {title && <p className={s.chip} title={title}><b>{title}</b></p>}
      <div className={s.body}><Suspense fallback={<p className={s.quiet} role="status">Loading the assistant…</p>}><Body /></Suspense></div>
      {!full && !phone && DIRS.map(d => <span key={d} className={s.edge} data-dir={d} onPointerDown={e => gesture(e, d)} />)}
    </section>
  );
}
